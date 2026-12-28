import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  csvUrl,
  Decision,
  DEMO,
  DocumentDetail,
  errorText,
  Evidence,
  Field,
  getDocument,
  getResult,
  Result,
  reviewField,
  reviewQueue,
  signOff,
  SubDocument,
} from "./api";
import { save, toCsv } from "./export";
import { fromText, HINTS, kindOf, label, reason, show, toText, where } from "./format";
import { isUploaded } from "./demo";
import PageView from "./PageView";
import StatusBadge from "./StatusBadge";

const isOpen = (f: Field) => f.route === "needs_review" && !f.settled;

/** Fields to decide first, then what was found, then what was not. Stable while deciding. */
function order(d: SubDocument): string[] {
  const rank = (f: Field) => (f.route === "needs_review" ? 0 : f.status === "not_found" ? 2 : 1);
  return Object.keys(d.fields).sort((a, b) => rank(d.fields[a]) - rank(d.fields[b]) || a.localeCompare(b));
}

/** The few values somebody wants first, by kind of document. */
const FIRST: Record<string, string[]> = {
  invoice: ["vendor_name", "total_amount", "due_date"],
  receipt: ["merchant_name", "total_amount", "date"],
  contract: ["parties", "governing_law", "expiration_date"],
};

const STATE = { accepted: "accepted", corrected: "corrected", not_present: "marked as not present" };

export default function DocumentView({ docId, subId, canReview }: { docId: string; subId?: string; canReview: boolean }) {
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const list = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    const [d, r] = await Promise.all([getDocument(docId), getResult(docId)]);
    setDetail(d);
    setResult(r);
    return r;
  }, [docId]);

  const sub = result?.documents.find((d) => d.id === subId) ?? result?.documents[0];
  const names = useMemo(() => (sub ? order(sub) : []), [sub]);
  const reviewing = canReview && result?.status === "needs_review" && sub?.status === "needs_review";
  const field = active && sub ? sub.fields[active] : undefined;

  const focus = useCallback((d: SubDocument, name: string | null) => {
    setActive(name);
    setEditing(false);
    const e = name ? d.fields[name].evidence[0] : undefined;
    if (e?.page) setPage(e.page);
  }, []);

  const nextOpen = (d: SubDocument, after: string | null) => {
    const all = order(d);
    const from = after ? all.indexOf(after) + 1 : 0;
    return [...all.slice(from), ...all.slice(0, from)].find((n) => isOpen(d.fields[n])) ?? null;
  };

  useEffect(() => {
    let current = true;
    setError("");
    setNotice("");
    load()
      .then((r) => {
        const d = r.documents.find((x) => x.id === subId) ?? r.documents[0];
        if (!current || !d) return;
        setPage(d.page_start);
        focus(d, r.status === "needs_review" ? nextOpen(d, null) : null);
      })
      .catch((e) => current && setError(errorText(e)));
    return () => {
      current = false;
    };
  }, [load, focus, subId]);

  useEffect(() => {
    list.current?.querySelector(".field.active")?.scrollIntoView({ block: "nearest" });
  }, [active]);

  async function toNextDocument() {
    const q = await reviewQueue();
    location.hash = q.items[0] ? `#/document/${q.items[0].document_id}/${q.items[0].id}` : "#/review";
  }

  /** One decision. A 409 brings the stored field: show both values and let the person choose again. */
  async function decide(d: Decision) {
    if (!sub || !active || !field || !reviewing || busy) return;
    setBusy(true);
    setNotice("");
    try {
      const r = await reviewField(field, d);
      const updated = { ...sub, fields: { ...sub.fields, [active]: r.field } };
      setResult((old) => old && { ...old, documents: old.documents.map((x) => (x.id === sub.id ? updated : x)) });
      setEditing(false);
      if (r.finished) await toNextDocument();
      else {
        const next = nextOpen(updated, active);
        if (next) focus(updated, next);
        else await load().then(() => setActive(null));
      }
    } catch (e) {
      if (e instanceof ApiError && e.current) {
        const now = e.current;
        const mine = d.action === "edit" ? show(d.value) : d.action === "accept" ? show(field.value) : "not present";
        const who = now.review ? `${now.review.by_name} ${STATE[now.review.state]}` : "somebody changed";
        setNotice(`In the meantime ${who} this field: “${show(now.value)}”. You chose “${mine}”. Decide again if it is wrong.`);
        setResult((old) => old && {
          ...old,
          documents: old.documents.map((x) => (x.id === sub.id ? { ...x, fields: { ...x.fields, [active]: now } } : x)),
        });
        setEditing(false);
      } else setNotice(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const open = sub ? names.filter((n) => isOpen(sub.fields[n])).length : 0;
  const needsSignOff = !!sub && sub.sign_off.reasons.length > 0 && !sub.sign_off.at;
  const canSign = reviewing && needsSignOff && open === 0;

  async function sign() {
    if (!sub || !canSign || busy) return;
    setBusy(true);
    try {
      if ((await signOff(sub)).finished) await toNextDocument();
      else await load();
    } catch (e) {
      setNotice(errorText(e));
      if (e instanceof ApiError && e.status === 409) await load();
    } finally {
      setBusy(false);
    }
  }

  /** "Accept" means the value on the screen. A field that a person decided already just stays. */
  function agree() {
    if (!sub || !field) return;
    if (field.review) focus(sub, nextOpen(sub, active) ?? active);
    else decide({ action: "accept" });
  }

  function startEdit() {
    if (!field || !active || !reviewing) return;
    setText(toText(active, field));
    setEditing(true);
  }

  // Keys work without a click anywhere; inside the edit box only Enter and Escape mean something.
  const onKey = useRef<(e: KeyboardEvent) => void>(() => {});
  onKey.current = (e) => {
    if (!sub || e.ctrlKey || e.metaKey || e.altKey) return;
    const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement;
    if (typing) {
      if (e.key === "Escape") setEditing(false);
      return;
    }
    const step = (by: number) => {
      const i = active ? names.indexOf(active) : by > 0 ? -1 : names.length;
      const n = names[Math.min(names.length - 1, Math.max(0, i + by))];
      if (n) focus(sub, n);
    };
    const keys: Record<string, () => void> = {
      ArrowDown: () => step(1),
      j: () => step(1),
      ArrowUp: () => step(-1),
      k: () => step(-1),
      a: agree,
      e: startEdit,
      n: () => decide({ action: "not_present" }),
      s: sign,
      "[": () => setPage((p) => Math.max(sub.page_start, p - 1)),
      "]": () => setPage((p) => Math.min(sub.page_end, p + 1)),
    };
    const run = keys[e.key];
    if (run) {
      e.preventDefault();
      run();
    }
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => onKey.current(e);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  if (error) return <p className="reason">{error}</p>;
  if (!detail || !result || !sub) return <p>Loading…</p>;

  const info = detail.pages.find((p) => p.page_no === page);
  const fileName = detail.document.original_filename.replace(/\.[^.]+$/, "");
  const boxes: Evidence[] = field?.evidence ?? [];

  return (
    <>
      <div className="title">
        <h1>{detail.document.original_filename}</h1>
        <StatusBadge status={result.status} />
        <span className="tools">
          {!(DEMO && isUploaded(docId)) && <a className="button" href={`#/ask/${docId}`}>Ask</a>}
          {DEMO ? (
            <button onClick={() => save(`${fileName}.csv`, "text/csv;charset=utf-8", toCsv(result))}>CSV</button>
          ) : (
            <a className="button" href={csvUrl(docId)}>CSV</a>
          )}
          <button onClick={() => save(`${fileName}.json`, "application/json", JSON.stringify(result, null, 2))}>JSON</button>
        </span>
      </div>
      <dl className="summary">
        {(FIRST[sub.doc_type] ?? []).map((n) => (
          <div key={n}>
            <dt>{label(n)}</dt>
            <dd>{show(sub.fields[n]?.value)}</dd>
          </div>
        ))}
        <div className={sub.flags.length ? "warn" : ""}>
          <dt>checks</dt>
          <dd>{sub.flags.length ? `${sub.flags.length} to look at` : "No problems found"}</dd>
        </div>
      </dl>
      <div className="parts">
        {result.documents.length > 1 &&
          result.documents.map((d) => (
            <a key={d.id} className={d.id === sub.id ? "tab on" : "tab"} href={`#/document/${docId}/${d.id}`}>
              {d.doc_type} {d.page_start === d.page_end ? `p. ${d.page_start}` : `p. ${d.page_start}–${d.page_end}`}
            </a>
          ))}
      </div>
      <div className="review">
        <PageView docId={docId} page={page} info={info} boxes={boxes} first={sub.page_start} last={sub.page_end} onPage={setPage} />

        <div className="decide" ref={list}>
          {reviewing && (
            <p className="progress" role="status">
              {open > 0 ? `${open} to decide` : needsSignOff ? "Waiting for your sign-off" : "All decided"}
              <span className="keys">
                <kbd>↑</kbd>
                <kbd>↓</kbd> field <kbd>a</kbd> accept <kbd>e</kbd> edit <kbd>n</kbd> not present <kbd>s</kbd> sign off{" "}
                <kbd>[</kbd>
                <kbd>]</kbd> page
              </span>
            </p>
          )}
          {notice && (
            <p className="notice" role="alert">
              {notice}
            </p>
          )}
          {sub.flags.map((f, i) => (
            <div key={i} className={`flag ${f.severity}`}>
              {f.message} <small>{label(f.code.toLowerCase())}</small>
            </div>
          ))}
          {sub.sign_off.reasons.length > 0 && (
            <div className="signoff">
              {sub.sign_off.at ? (
                <>Signed off on {new Date(sub.sign_off.at).toLocaleString()}.</>
              ) : (
                <>
                  A person must confirm this document:
                  <ul>
                    {sub.sign_off.reasons.map((r) => (
                      <li key={r}>{reason(r)}</li>
                    ))}
                  </ul>
                  {reviewing && (
                    <button className="dark" disabled={!canSign || busy} onClick={sign}>
                      {open > 0 ? "Decide the fields first" : "Sign off"}
                    </button>
                  )}
                </>
              )}
            </div>
          )}

          {names.map((name) => {
            const f = sub.fields[name];
            const on = name === active;
            return (
              <div
                key={name}
                className={`field ${on ? "active" : ""} ${isOpen(f) ? "open" : ""}`}
                data-field={name}
                aria-current={on}
                onClick={() => !on && focus(sub, name)}
              >
                <div className="head">
                  <span className="name">{label(name)}</span>
                  <span className="value">{show(f.value)}</span>
                  <span className="conf" title="confidence">
                    {f.review ? "✓" : f.confidence == null ? "" : `${Math.floor(f.confidence * 100)}%`}
                  </span>
                </div>
                {on && (
                  <div className="body">
                    {isOpen(f) && f.review_reasons.map((r) => <div key={r} className={r === "NO_THRESHOLD" ? "origin" : "why"}>Check this: {reason(r)}.</div>)}
                    {f.review && (
                      <div className="origin">
                        {f.review.by_name} {STATE[f.review.state]} this
                        {f.review.state !== "accepted" && <>; the pipeline said “{show(f.review.original)}”</>}
                      </div>
                    )}
                    {f.evidence.map((e, i) => (
                      <blockquote key={i} onClick={() => e.page && setPage(e.page)}>
                        {e.quote} {e.page && <span className="origin">page {e.page}</span>}
                      </blockquote>
                    ))}
                    {f.origin && <div className="origin">{where(f)}</div>}
                    {f.origin?.replaces && <div className="origin">replaces: {show(f.origin.replaces.value)}</div>}
                    {reviewing && !editing && (
                      <div className="actions">
                        <button className="dark" disabled={busy} onClick={agree}>
                          {f.review ? "Keep" : f.status === "not_found" ? "Right, it is not there" : "Accept"}
                        </button>
                        <button disabled={busy} onClick={startEdit}>Edit</button>
                        {f.status !== "not_found" && (
                          <button disabled={busy} onClick={() => decide({ action: "not_present" })}>Not present</button>
                        )}
                      </div>
                    )}
                    {reviewing && editing && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          decide({ action: "edit", value: fromText(name, text) });
                        }}
                      >
                        {kindOf(name) === "list" || text.length > 80 ? (
                          <textarea
                            autoFocus
                            rows={5}
                            aria-label={label(name)}
                            placeholder={HINTS[kindOf(name)]}
                            value={text}
                            onChange={(e) => setText(e.target.value)}
                          />
                        ) : (
                          <input
                            autoFocus
                            aria-label={label(name)}
                            placeholder={HINTS[kindOf(name)]}
                            value={text}
                            onChange={(e) => setText(e.target.value)}
                          />
                        )}
                        <div className="actions">
                          <button className="dark" disabled={busy}>Save</button>
                          <button type="button" onClick={() => setEditing(false)}>Cancel</button>
                        </div>
                      </form>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {sub.structure.length > 1 && (
            <ul className="origin">
              {sub.structure.map((p, i) => (
                <li key={i}>
                  {p.title || p.kind} ({p.kind}, page {p.page_start})
                </li>
              ))}
            </ul>
          )}
          {sub.line_items.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>Item</th>
                  <th>Qty</th>
                  <th>Price</th>
                  <th>Amount</th>
                </tr>
              </thead>
              <tbody>
                {sub.line_items.map((l, i) => (
                  <tr key={i}>
                    <td>{show(l.description)}</td>
                    <td>{show(l.quantity)}</td>
                    <td>{show(l.unit_price)}</td>
                    <td>{show(l.amount)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
