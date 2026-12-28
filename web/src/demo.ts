// The public site has no server. It plays back what the api answered about the made-up documents
// (web/record_demo.py), and runs the pipeline in the browser for a PDF of the visitor (live.ts).
// Everything is kept in memory, and is gone when the page is reloaded.
import type { Say } from "./live";
import type { Answer, Decision, DocumentDetail, DocumentSummary, Field, Me, QueueItem, Result } from "./api";

interface Recording {
  documents: DocumentDetail[];
  results: Record<string, Result>;
  queue: { items: QueueItem[]; total: number };
  answers: Answer[];
}

export class DemoError extends Error {}

let recording: Promise<Recording> | undefined;
const load = () => (recording ??= fetch("data.json").then((r) => r.json() as Promise<Recording>));

const uploaded = new Map<string, string[]>(); // the page images of each file
export const demoPage = (doc: string, page: number) => uploaded.get(doc)?.[page - 1] ?? `pages/${doc}-${page}.webp`;

/** A file of the visitor: it can be reviewed, but not asked about, which takes the search index. */
export const isUploaded = (doc: string) => uploaded.has(doc);

/** Loaded only on the demo page, when somebody wants to use it. */
export const warmUpDemo = () => import("./live").then((m) => m.warmUp());

export async function tryFile(file: File, say: Say): Promise<DocumentSummary> {
  const d = await load();
  const { processFile } = await import("./live");
  const { detail, result, images } = await processFile(file, `u${uploaded.size + 1}`, say);
  uploaded.set(result.document_id, images);
  d.documents.unshift(detail);
  d.results[result.document_id] = result;
  d.queue.items.unshift(
    ...result.documents.map((s) => ({
      id: s.id,
      document_id: result.document_id,
      original_filename: file.name,
      doc_type: s.doc_type,
      page_start: s.page_start,
      page_end: s.page_end,
      open_fields: Object.values(s.fields).filter((f) => f.route === "needs_review").length,
      needs_sign_off: s.sign_off.reasons.length > 0,
      created_at: detail.document.created_at,
    })),
  );
  return detail.document;
}
export const demoQuestions = () => load().then((d) => d.answers.map((a) => a.question));

const USER: Me = { actor_type: "user", id: "demo", email: "demo visitor", role: "reviewer", scopes: ["documents:read", "review:write"] };

/** The rules of the server, as far as the demo shows them: no open field and no missing sign-off. */
function finish(d: Recording, r: Result, sub: Result["documents"][number]): boolean {
  const open = Object.values(sub.fields).some((f) => f.route === "needs_review" && !f.settled);
  if (open || (sub.sign_off.reasons.length > 0 && !sub.sign_off.at)) return false;
  sub.status = "finalized";
  d.queue.items = d.queue.items.filter((i) => i.id !== sub.id);
  if (r.documents.every((x) => x.status === "finalized")) {
    r.status = "finalized";
    d.documents.find((x) => x.document.id === r.document_id)!.document.status = "finalized";
  }
  return true;
}

export async function answer(path: string, init: RequestInit): Promise<unknown> {
  const d = await load();
  const body = init.body ? JSON.parse(String(init.body)) : {};
  const [, , kind, id, what] = path.split("?")[0].split("/");
  const copy = (x: unknown) => structuredClone(x); // the views must not change the recording

  if (kind === "session") return USER;
  if (kind === "documents" && !init.method) {
    if (!id) return copy({ documents: d.documents.map((x) => x.document) });
    const found = what === "result" ? d.results[id] : d.documents.find((x) => x.document.id === id);
    if (found) return copy(found);
  }
  if (kind === "review") return copy({ ...d.queue, total: d.queue.items.length });
  if (kind === "questions") {
    const plain = (s: string) => s.toLowerCase().replace(/\W+/g, " ").trim();
    const a = d.answers.find((x) => plain(x.question) === plain(body.question));
    const inScope = (c: { document_id: string }) => !body.document_ids || body.document_ids.includes(c.document_id);
    if (a && (a.status !== "answered" || a.citations.some(inScope)))
      return copy({ ...a, citations: a.citations.filter(inScope) });
    throw new DemoError(
      "This site can only answer the questions suggested here, about the sample documents. The full version answers any question.",
    );
  }
  for (const r of Object.values(d.results))
    for (const sub of r.documents) {
      if (kind === "sub-documents" && sub.id === id) {
        sub.sign_off = { ...sub.sign_off, by: USER.id, at: new Date().toISOString() };
        return { finished: finish(d, r, sub) };
      }
      const field = kind === "extractions" ? Object.values(sub.fields).find((f) => f.id === id) : undefined;
      if (field) {
        decide(field, body as Decision);
        return { field: copy(field), finished: finish(d, r, sub) };
      }
    }
  throw new DemoError("This is not available on this site.");
}

function decide(f: Field, d: Decision) {
  const original = f.review ? f.review.original : f.value;
  if (d.action === "edit") f.value = d.value;
  if (d.action === "not_present") f.value = null;
  f.status = f.value == null ? "not_found" : "found";
  f.settled = true;
  f.version += 1;
  const state = ({ accept: "accepted", edit: "corrected", not_present: "not_present" } as const)[d.action];
  f.review = { state, by: USER.id, by_name: "You", at: new Date().toISOString(), original };
}
