// The demo page has no server: it plays back what the api answered about the made-up documents
// (web/record_demo.py). Decisions are kept in memory, and are gone when the page is reloaded.
import type { Answer, Decision, DocumentDetail, Field, Me, QueueItem, Result } from "./api";

interface Recording {
  documents: DocumentDetail[];
  results: Record<string, Result>;
  queue: { items: QueueItem[]; total: number };
  answers: Answer[];
}

export class DemoError extends Error {}

let recording: Promise<Recording> | undefined;
const load = () => (recording ??= fetch("data.json").then((r) => r.json() as Promise<Recording>));

export const demoPage = (doc: string, page: number) => `pages/${doc}-${page}.webp`;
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
    throw new DemoError("This demo only plays back the questions listed above. Run your own copy to ask anything.");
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
  throw new DemoError("This is not part of the demo.");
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
