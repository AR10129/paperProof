import { FormEvent, useEffect, useState } from "react";
import { Answer, ask, Citation, DEMO, DocumentDetail, errorText, getDocument, getQuestion, Place } from "./api";
import { demoQuestions } from "./demo";
import PageView from "./PageView";

/** Places of a citation on the page that is shown. Without them the quote would have to be believed. */
const boxesOn = (c: Citation) => c.places.map((p: Place) => ({ page: p.page, bbox: p.bbox, quote: c.quote }));

function Quote({ c }: { c: Citation }) {
  const at = c.highlight ? c.quote.indexOf(c.highlight) : -1;
  if (!c.highlight || at < 0) return <>{c.quote}</>;
  return (
    <>
      {c.quote.slice(0, at)}
      <mark>{c.highlight}</mark>
      {c.quote.slice(at + c.highlight.length)}
    </>
  );
}

/** Ask all documents, or one when docId is given. */
export default function Ask({ docId }: { docId?: string }) {
  const [text, setText] = useState("");
  const [type, setType] = useState("");
  const [party, setParty] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [chosen, setChosen] = useState(0);
  const [page, setPage] = useState(1);
  const [docs, setDocs] = useState<Record<string, DocumentDetail>>({});
  const [examples, setExamples] = useState<string[]>([]);
  useEffect(() => {
    if (DEMO && !docId) demoQuestions().then(setExamples);
  }, [docId]);

  const cited = answer?.citations[chosen];
  const shown = cited?.document_id ?? docId;
  useEffect(() => {
    if (!shown || docs[shown]) return;
    let current = true;
    getDocument(shown).then(
      (d) => current && setDocs((old) => ({ ...old, [shown]: d })),
      (e) => current && setError(errorText(e)),
    );
    return () => {
      current = false;
    };
  }, [shown, docs]);

  function open(a: Answer, i: number) {
    setChosen(i);
    const first = a.citations[i]?.places[0];
    if (first) setPage(first.page);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!busy && text.trim()) send(text);
  }

  async function send(question: string) {
    setBusy(true);
    setError("");
    setAnswer(null);
    try {
      let a = await ask({
        question,
        ...(docId ? { document_ids: [docId] } : { doc_type: type || undefined, counterparty: party.trim() || undefined }),
      });
      for (let i = 0; a.status === "pending" && i < 60; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        a = await getQuestion(a.id);
      }
      setAnswer(a);
      open(a, 0);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const detail = shown ? docs[shown] : undefined;
  return (
    <>
      <h1>Ask</h1>
      <p className="lead">
        {DEMO ? "Pick a question about the sample documents. " : ""}Answers are quotes, shown on the page they come from.
      </p>
      <form className="ask" onSubmit={submit}>
        <input
          autoFocus
          aria-label="Question"
          placeholder={docId ? "Ask this document, e.g. When does the agreement expire?" : "Ask your documents"}
          maxLength={500}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button className="dark" disabled={busy || !text.trim()}>{busy ? "Searching…" : "Ask"}</button>
        {!docId && !DEMO && (
          <div className="scope">
            <label>
              in{" "}
              <select value={type} onChange={(e) => setType(e.target.value)}>
                <option value="">all documents</option>
                <option value="contract">contracts</option>
                <option value="invoice">invoices</option>
                <option value="receipt">receipts</option>
              </select>
            </label>
            <label>
              with <input placeholder="any company" value={party} onChange={(e) => setParty(e.target.value)} />
            </label>
          </div>
        )}
      </form>
      {examples.length > 0 && (
        <div className="examples">
          {examples.map((q) => (
            <button
              key={q}
              disabled={busy}
              onClick={() => {
                setText(q);
                send(q);
              }}
            >
              {q}
            </button>
          ))}
        </div>
      )}
      {docId && (
        <p className="origin">
          Only in {detail?.document.original_filename ?? "this document"}. <a href="#/ask">Ask all documents</a>
        </p>
      )}
      {error && (
        <p className="reason" role="alert">
          {error}
        </p>
      )}
      <div role="status">
        {answer?.status === "pending" && <p>This takes longer than usual. Try again in a minute.</p>}
        {answer?.status === "failed" && <p className="reason">The question could not be answered. Try again.</p>}
        {answer?.status === "not_found" && <p className="answer">{answer.answer}</p>}
        {answer && answer.unsearched_documents > 0 && (
          <p className="origin">{answer.unsearched_documents} document(s) are not searchable and were not looked at.</p>
        )}
      </div>
      {answer?.status === "answered" && (
        <div className="review">
          {cited && detail ? (
            <PageView
              docId={cited.document_id}
              page={page}
              info={detail.pages.find((p) => p.page_no === page)}
              boxes={boxesOn(cited)}
              first={1}
              last={detail.pages.length}
              onPage={setPage}
            />
          ) : (
            <p>Loading…</p>
          )}
          <div className="decide">
            <p className="origin">Quoted from the documents, best match first. Nothing here is rewritten.</p>
            {answer.citations.map((c, i) => (
              <div
                key={i}
                className={`field ${i === chosen ? "active" : ""}`}
                role="button"
                tabIndex={0}
                aria-pressed={i === chosen}
                onClick={() => open(answer, i)}
                onKeyDown={(e) => {
                  if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
                  e.preventDefault();
                  open(answer, i);
                }}
              >
                <div className="body cite">
                  <blockquote>
                    <Quote c={c} />
                  </blockquote>
                  <div className="origin">
                    <a href={`#/document/${c.document_id}/${c.sub_document_id}`}>{c.filename}</a>, page {c.places[0]?.page}
                    {c.part && <>, {c.part}</>}
                    {c.section_path.length > 0 && <>, {c.section_path.join(" › ")}</>}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
