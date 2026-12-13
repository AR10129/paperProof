import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  DocumentDetail,
  DocumentSummary,
  Field,
  getDocument,
  getIR,
  getKey,
  getResult,
  listDocuments,
  setKey,
  SubDocument,
  uploadDocument,
} from "./api";

// Validate is the last stage until scoring and review exist (M7).
const TERMINAL = new Set(["validated", "finalized"]);
const isFailed = (s: string) => s.startsWith("failed");

function StatusBadge({ status }: { status: string }) {
  const cls = isFailed(status) ? "bad" : TERMINAL.has(status) ? "good" : "busy";
  return <span className={`badge ${cls}`}>{status}</span>;
}

/** Amounts are {amount, currency}; lists are contract parties. */
function show(v: unknown): string {
  if (v == null) return "—";
  if (Array.isArray(v)) return v.map(show).join("; ");
  if (typeof v === "object" && "amount" in v) {
    const m = v as { amount: string; currency: string | null };
    return m.currency ? `${m.amount} ${m.currency}` : m.amount;
  }
  return String(v);
}

/** "page 12, section 8.2, Amendment No. 1" */
function where(f: Field): string {
  const o = f.origin;
  if (!o) return "";
  return [o.page && `page ${o.page}`, o.section && `section ${o.section}`, o.kind !== "agreement" && (o.part ?? o.kind)]
    .filter(Boolean)
    .join(", ");
}

function Fields({ doc }: { doc: SubDocument }) {
  // A contract has two dozen clause fields; the absent ones are one line, not two dozen rows.
  const all = Object.entries(doc.fields);
  const rows = doc.doc_type === "contract" ? all.filter(([, f]) => f.status !== "not_found") : all;
  const absent = all.filter((x) => !rows.includes(x)).map(([name]) => name.replace(/_/g, " "));
  return (
    <>
      <table>
        <tbody>
          {rows.map(([name, f]) => (
            <tr key={name} title={f.evidence.map((e) => `p${e.page}: ${e.quote}`).join("\n")}>
              <td>{name.replace(/_/g, " ")}</td>
              <td>
                {show(f.value)}
                {f.status === "ambiguous" && <span className="badge busy">check</span>}
                {f.origin && <div className="origin">{where(f)}</div>}
                {f.origin?.replaces && <div className="origin">replaces: {show(f.origin.replaces.value)}</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {absent.length > 0 && <div className="origin">Not found: {absent.join(", ")}</div>}
    </>
  );
}

function Result({ id }: { id: string }) {
  const [docs, setDocs] = useState<SubDocument[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    getResult(id)
      .then((d) => current && setDocs(d))
      .catch((e) => current && setError(e instanceof ApiError ? `${e.code}: ${e.message}` : String(e)));
    return () => {
      current = false;
    };
  }, [id]);
  if (error) return <div className="reason">{error}</div>;
  return (
    <>
      {docs.map((d) => (
        <section key={d.id} className="result">
          <h3>
            {d.doc_type} · page {d.page_start}
            {d.page_end !== d.page_start && `–${d.page_end}`}
          </h3>
          {d.flags.map((f, i) => (
            <div key={i} className={`flag ${f.severity}`}>
              <b>{f.code}</b> {f.message}
            </div>
          ))}
          {d.structure.length > 1 && (
            <ul className="origin">
              {d.structure.map((p, i) => (
                <li key={i}>
                  {p.title || p.kind} ({p.kind}, page {p.page_start})
                </li>
              ))}
            </ul>
          )}
          <Fields doc={d} />
          {d.line_items.length > 0 && (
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
                {d.line_items.map((l, i) => (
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
        </section>
      ))}
    </>
  );
}

async function openIR(id: string) {
  const url = URL.createObjectURL(await getIR(id));
  window.open(url, "_blank", "noopener");
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export default function App() {
  const [apiKey, setApiKey] = useState(getKey());
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [selected, setSelected] = useState<DocumentDetail | null>(null);
  const [message, setMessage] = useState<string>("");
  const [busy, setBusy] = useState(false);

  // The selected id lives in a ref so `refresh` is stable: it must not depend on
  // `selected`, or every refresh (which replaces `selected`) would re-run the
  // polling effect immediately and loop without pause.
  const selectedId = useRef<string | null>(null);
  const inFlight = useRef(false);

  const refresh = useCallback(async () => {
    if (!getKey() || inFlight.current) return;
    inFlight.current = true;
    try {
      setDocs(await listDocuments());
      const id = selectedId.current;
      if (id) {
        const d = await getDocument(id);
        if (selectedId.current === id) setSelected(d);
      }
    } catch (e) {
      if (e instanceof ApiError) setMessage(`${e.code}: ${e.message}`);
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 2000);
    return () => clearInterval(t);
  }, [refresh]);

  async function select(id: string) {
    selectedId.current = id;
    try {
      setSelected(await getDocument(id));
    } catch (e) {
      if (e instanceof ApiError) setMessage(`${e.code}: ${e.message}`);
    }
  }

  async function onUpload(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    setMessage("");
    try {
      for (const f of Array.from(files)) {
        const r = await uploadDocument(f);
        setMessage(r.deduplicated ? `${f.name}: already uploaded (deduplicated)` : `${f.name}: uploaded`);
      }
      await refresh();
    } catch (e) {
      setMessage(e instanceof ApiError ? `${e.code}: ${e.message}` : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <header>
        <h1>paperProof</h1>
        <label>
          API key{" "}
          <input
            type="password"
            value={apiKey}
            placeholder="pp_…"
            onChange={(e) => setApiKey(e.target.value)}
            onBlur={() => {
              setKey(apiKey);
              refresh();
            }}
          />
        </label>
      </header>

      <section className="upload">
        <input
          type="file"
          multiple
          disabled={busy || !apiKey}
          accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.docx"
          onChange={(e) => onUpload(e.target.files)}
        />
        {message && <p className="msg">{message}</p>}
      </section>

      <section className="grid">
        <table>
          <thead>
            <tr>
              <th>File</th>
              <th>Status</th>
              <th>Uploaded</th>
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr
                key={d.id}
                className={selected?.document.id === d.id ? "sel" : ""}
                onClick={() => select(d.id)}
              >
                <td>{d.original_filename}</td>
                <td>
                  <StatusBadge status={d.status} />
                </td>
                <td>{new Date(d.created_at).toLocaleString()}</td>
              </tr>
            ))}
            {docs.length === 0 && (
              <tr>
                <td colSpan={3} className="empty">
                  No documents yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>

        {selected && (
          <aside>
            <h2>{selected.document.original_filename}</h2>
            <dl>
              <dt>ID</dt>
              <dd>{selected.document.id}</dd>
              <dt>Status</dt>
              <dd>
                <StatusBadge status={selected.document.status} />
                {selected.document.status_reason && <div className="reason">{selected.document.status_reason}</div>}
              </dd>
              <dt>Type</dt>
              <dd>{selected.document.mime}</dd>
              <dt>SHA-256</dt>
              <dd className="mono">{selected.document.sha256}</dd>
              <dt>Pages</dt>
              <dd>{selected.document.page_count ?? "—"}</dd>
              <dt>Language</dt>
              <dd>{selected.document.language ?? "—"}</dd>
              <dt>Trace</dt>
              <dd className="mono">{selected.document.trace_id ?? "—"}</dd>
            </dl>
            {selected.document.ir_version && (
              <button onClick={() => openIR(selected.document.id)}>Open IR v{selected.document.ir_version}</button>
            )}
            {TERMINAL.has(selected.document.status) && (
              <Result key={selected.document.id} id={selected.document.id} />
            )}
            {selected.pages.length > 0 && (
              <>
                <h3>Pages</h3>
                <ul className="jobs">
                  {selected.pages.map((p) => (
                    <li key={p.page_no}>
                      <b>{p.page_no}</b> {p.page_kind.replace("_", " ")}
                      {p.blank && " · blank"}
                      {p.rotation !== 0 && <> · rotated {p.rotation}°</>}
                      {p.deskew_angle !== 0 && <> · deskewed {p.deskew_angle.toFixed(1)}°</>}
                    </li>
                  ))}
                </ul>
              </>
            )}
            <h3>Jobs</h3>
            <ul className="jobs">
              {selected.jobs.map((j) => (
                <li key={j.id}>
                  <b>{j.type}</b> <StatusBadge status={j.status} /> attempt {j.attempts}/{j.max_attempts}
                  {j.duration_ms != null && <> · {j.duration_ms} ms</>}
                  {j.error && <div className="reason">{j.error.code}: {j.error.message}</div>}
                </li>
              ))}
            </ul>
          </aside>
        )}
      </section>
    </main>
  );
}
