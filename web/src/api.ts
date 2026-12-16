// Thin client for the paperProof API. The browser signs in with a session cookie that scripts cannot
// read; programs use API keys.
import { answer, demoPage } from "./demo";

/** `vite build --mode demo`: a page without a server. Other builds leave demo.ts out. */
export const DEMO = import.meta.env.MODE === "demo";

export interface Me {
  actor_type: "user" | "api_key";
  id: string;
  email?: string;
  role?: "viewer" | "reviewer" | "admin";
  scopes: string[];
}

export interface DocumentSummary {
  id: string;
  status: string;
  status_reason?: string;
  original_filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  page_count?: number;
  language?: string;
  ir_version?: string;
  trace_id?: string;
  created_at: string;
  updated_at: string;
}

export interface Job {
  id: string;
  type: string;
  status: string;
  attempts: number;
  max_attempts: number;
  error?: { code: string; message: string; retryable: boolean };
  duration_ms?: number;
}

export interface Page {
  page_no: number;
  width: number;
  height: number;
  rotation: number;
  deskew_angle: number;
  page_kind: "native_text" | "scanned" | "mixed";
  blank: boolean;
}

export interface DocumentDetail {
  document: DocumentSummary;
  jobs: Job[];
  pages: Page[];
}

export interface Evidence {
  page: number | null;
  /** x0, y0, x1, y1 in the units of the page size. */
  bbox: [number, number, number, number] | null;
  quote: string;
}

export interface Review {
  state: "accepted" | "corrected" | "not_present";
  by: string;
  by_name: string;
  at: string;
  original: unknown;
}

export interface Field {
  id: string;
  version: number;
  value: unknown;
  raw_value: unknown;
  status: "found" | "not_found" | "ambiguous";
  confidence: number | null;
  route: "auto_accepted" | "needs_review" | null;
  review_reasons: string[];
  settled: boolean;
  review: Review | null;
  problems: string[];
  evidence: Evidence[];
  /** Contracts: where the value is from, and the earlier text an amendment replaced. */
  origin: (Origin & { replaces?: Origin & { value: unknown } }) | null;
}

export interface Origin {
  kind?: "agreement" | "exhibit" | "amendment";
  part?: string;
  section?: string;
  page?: number;
}

export interface Part {
  kind: "agreement" | "exhibit" | "amendment";
  title: string;
  page_start: number;
  page_end: number;
}

export interface LineItem {
  description: string | null;
  quantity: string | null;
  unit_price: unknown;
  amount: unknown;
}

export interface Flag {
  code: string;
  severity: "low" | "medium" | "high";
  message: string;
  fields: string[];
  evidence: Evidence[];
}

export interface SubDocument {
  id: string;
  page_start: number;
  page_end: number;
  doc_type: string;
  doc_type_confidence: number;
  status: string;
  version: number;
  sign_off: { reasons: string[]; by: string | null; at: string | null };
  fields: Record<string, Field>;
  line_items: LineItem[];
  structure: Part[];
  flags: Flag[];
}

export interface Result {
  document_id: string;
  status: string;
  documents: SubDocument[];
}

export interface QueueItem {
  id: string;
  document_id: string;
  original_filename: string;
  doc_type: string;
  page_start: number;
  page_end: number;
  open_fields: number;
  needs_sign_off: boolean;
  created_at: string;
}

export interface Settings {
  review_threshold: number | null;
  max_cost_usd_per_doc: number;
  max_file_mb: number;
  max_pages: number;
  version: number;
  retention_days: number;
  redaction_enabled: boolean;
  llm_backend: "hosted" | "selfhost";
}

export interface Webhook {
  id: string;
  url: string;
  active: boolean;
  created_at: string;
  secret?: string;
}

export interface Delivery {
  id: string;
  document_id: string | null;
  status: "pending" | "delivered" | "dead";
  attempts: number;
  next_attempt_at: string | null;
  last_status: number | null;
  last_error: string | null;
  created_at: string;
}

export interface Place {
  block_id: string;
  page: number;
  bbox: [number, number, number, number];
}

export interface Citation {
  document_id: string;
  sub_document_id: string;
  filename: string;
  doc_type: string;
  quote: string;
  /** The short answer, a part of quote. */
  highlight: string | null;
  part: string;
  section_path: string[];
  places: Place[];
  score: number;
}

export interface Answer {
  id: string;
  question: string;
  status: "pending" | "answered" | "not_found" | "failed";
  answer: string | null;
  citations: Citation[];
  unsearched_documents: number;
}

export interface Ask {
  question: string;
  document_ids?: string[];
  doc_type?: string;
  counterparty?: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    /** 409 on a review: the field as it is stored now. */
    public current?: Field,
  ) {
    super(message);
  }
}

export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return (await answer(path, init)) as T;
  const res = await fetch(path, { credentials: "same-origin", ...init });
  const body = res.status === 204 ? {} : await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText, body?.current);
  }
  return body as T;
}

const send = <T,>(method: string, path: string, body?: unknown) =>
  call<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

const id = encodeURIComponent;

export const me = () => call<Me>("/v1/session");
export const login = (email: string, password: string) => send<Me>("POST", "/v1/session", { email, password });
export const logout = () => send<void>("DELETE", "/v1/session");

export const listDocuments = () =>
  call<{ documents: DocumentSummary[] }>("/v1/documents?limit=100").then((r) => r.documents);
export const getDocument = (doc: string) => call<DocumentDetail>(`/v1/documents/${id(doc)}`);
export const getResult = (doc: string) => call<Result>(`/v1/documents/${id(doc)}/result`);
export const pageImage = (doc: string, page: number) =>
  DEMO ? demoPage(doc, page) : `/v1/documents/${id(doc)}/pages/${page}.png`;
export const csvUrl = (doc: string) => `/v1/documents/${id(doc)}/result?format=csv`;
export const irUrl = (doc: string) => `/v1/documents/${id(doc)}/ir`;

export function uploadDocument(file: File) {
  const fd = new FormData();
  fd.append("file", file);
  return call<{ document: DocumentSummary; deduplicated: boolean }>("/v1/documents", { method: "POST", body: fd });
}

export const reviewQueue = () => call<{ items: QueueItem[]; total: number }>("/v1/review/queue");

export type Decision = { action: "accept" | "not_present" } | { action: "edit"; value: unknown };

export const reviewField = (f: Field, d: Decision) =>
  send<{ field: Field; finished: boolean }>("POST", `/v1/extractions/${id(f.id)}/review`, { ...d, version: f.version });
export const signOff = (d: SubDocument) =>
  send<{ finished: boolean }>("POST", `/v1/sub-documents/${id(d.id)}/sign-off`, { version: d.version });

export const ask = (a: Ask) => send<Answer>("POST", "/v1/questions", a);
export const getQuestion = (q: string) => call<Answer>(`/v1/questions/${id(q)}`);

export const getSettings = () => call<Settings>("/v1/settings");
export const deleteDocument = (id: string) => send<void>("DELETE", `/v1/documents/${id}`);
export const putSettings = (s: Omit<Settings, "max_file_mb" | "max_pages">) =>
  send<Settings>("PUT", "/v1/settings", s);
export const listWebhooks = () => call<{ webhooks: Webhook[] }>("/v1/webhooks").then((r) => r.webhooks);
export const createWebhook = (url: string) => send<Webhook>("POST", "/v1/webhooks", { url });
export const deleteWebhook = (hook: string) => send<void>("DELETE", `/v1/webhooks/${id(hook)}`);
export const listDeliveries = (hook: string) =>
  call<{ deliveries: Delivery[] }>(`/v1/webhooks/${id(hook)}/deliveries?limit=20`).then((r) => r.deliveries);
