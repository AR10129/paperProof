// Thin client for the paperProof API. M1 uses an API key held in sessionStorage;
// M7 replaces this with username/password sessions (HttpOnly cookie).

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

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

const KEY = "pp_api_key";
export const getKey = () => sessionStorage.getItem(KEY) ?? "";
export const setKey = (k: string) => sessionStorage.setItem(KEY, k.trim());

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { ...(init.headers ?? {}), Authorization: `Bearer ${getKey()}` },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = body?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText);
  }
  return body as T;
}

export const listDocuments = () =>
  call<{ documents: DocumentSummary[] }>("/v1/documents?limit=100").then((r) => r.documents);

export const getDocument = (id: string) => call<DocumentDetail>(`/v1/documents/${encodeURIComponent(id)}`);

/** The parse output (Document IR v1) as a Blob, fetched with the API key. */
export async function getIR(id: string): Promise<Blob> {
  const res = await fetch(`/v1/documents/${encodeURIComponent(id)}/ir`, {
    headers: { Authorization: `Bearer ${getKey()}` },
  });
  if (!res.ok) {
    const e = (await res.json().catch(() => ({})))?.error ?? {};
    throw new ApiError(res.status, e.code ?? "error", e.message ?? res.statusText);
  }
  return res.blob();
}

export function uploadDocument(file: File) {
  const fd = new FormData();
  fd.append("file", file);
  return call<{ document: DocumentSummary; deduplicated: boolean }>("/v1/documents", {
    method: "POST",
    body: fd,
  });
}
