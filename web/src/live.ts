// The upload of the public site: the file is read and understood in the browser and never sent anywhere.
import { getDocument, GlobalWorkerOptions, PasswordResponses } from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import type { DocumentDetail, Result, SubDocument } from "./api";
import { documentWords } from "./words";

GlobalWorkerOptions.workerSrc = pdfWorker;

const MAX_MB = 20;
const MAX_PAGES = 40;
const TIME_LIMIT_S = 90;
const IMAGE_WIDTH = 1100;

export class LiveError extends Error {}

let worker: Worker | undefined;
let ready: Promise<void> | undefined;

/** Starts loading the engine, about 7 MB to download. Safe to call again. */
export function warmUp(): Promise<void> {
  return (ready ??= new Promise<void>((resolve, reject) => {
    const page = new URL(".", location.href).href;
    const w = (worker = new Worker(new URL("./live.worker.ts", import.meta.url), { type: "module", name: page }));
    w.onmessage = (e) => (e.data.ready ? resolve() : reject(new LiveError(`The engine did not start: ${e.data.error}`)));
    w.onerror = () => reject(new LiveError("The engine did not start. This browser may be too old for it."));
  }).catch((e) => {
    stop();
    throw e;
  }));
}

function stop() {
  worker?.terminate();
  worker = ready = undefined;
}

function understand(pages: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const w = worker!;
    const timer = setTimeout(() => {
      stop();
      reject(new LiveError(`This took longer than ${TIME_LIMIT_S} seconds, so it was stopped.`));
    }, TIME_LIMIT_S * 1000);
    w.onmessage = (e) => {
      clearTimeout(timer);
      if (e.data.error) reject(new LiveError(`The document could not be processed: ${e.data.error.trim().split("\n").at(-1)}`));
      else resolve(e.data.result);
    };
    w.postMessage(pages);
  });
}

const hex = (b: ArrayBuffer) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join("");

/** Which of the three steps has begun (they are named in TryIt.tsx), and what to tell the visitor. */
export type Say = (step: 0 | 1 | 2, note: string) => void;

export interface Live {
  detail: DocumentDetail;
  result: Result;
  images: string[]; // of the pages, in order
}

export async function processFile(file: File, id: string, say: Say): Promise<Live> {
  if (file.size > MAX_MB * 1e6) throw new LiveError(`This page takes files up to ${MAX_MB} MB.`);
  const data = await file.arrayBuffer();
  const sha256 = hex(await crypto.subtle.digest("SHA-256", data));
  const started = performance.now();
  const task = getDocument({ data: new Uint8Array(data) });
  try {
    const pdf = await task.promise.catch((e) => {
      if (e?.name === "PasswordException" || e?.code === PasswordResponses.NEED_PASSWORD)
        throw new LiveError("This PDF has a password. Save a copy without one and try again.");
      throw new LiveError("This file cannot be read as a PDF.");
    });
    if (pdf.numPages > MAX_PAGES) throw new LiveError(`This page takes up to ${MAX_PAGES} pages; this file has ${pdf.numPages}.`);
    say(0, `Reading ${pdf.numPages === 1 ? "one page" : `${pdf.numPages} pages`}…`);
    const pages = await documentWords(pdf);
    const read = performance.now();

    const images: string[] = [];
    for (let n = 1; n <= pdf.numPages; n++) {
      const page = await pdf.getPage(n);
      const viewport = page.getViewport({ scale: IMAGE_WIDTH / pages[n - 1].width });
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      await page.render({ canvas, viewport }).promise;
      const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/webp", 0.85));
      images.push(blob ? URL.createObjectURL(blob) : "");
      canvas.width = canvas.height = 0; // gives the memory back at once
    }

    say(1, "The first time, the engine has to be downloaded (about 7 MB)…");
    await warmUp();
    say(2, "Finding the fields, checking them and scoring each one…");
    const begin = performance.now();
    const out = JSON.parse(await understand(JSON.stringify(pages))) as { documents: SubDocument[]; error?: string };
    if (out.error === "no_text")
      throw new LiveError("This PDF has no upright text in it: it is probably a scan or lies on its side. Only the full version can read those.");
    const now = new Date().toISOString();
    for (const d of out.documents) {
      d.id = `${id}-${d.id}`;
      for (const f of Object.values(d.fields)) f.id = `${id}-${f.id}`;
    }
    const job = (type: string, ms: number) => ({
      id: `${id}-${type}`, type, status: "succeeded", attempts: 1, max_attempts: 1, duration_ms: Math.max(1, Math.round(ms)),
    });
    return {
      images,
      result: { document_id: id, status: "needs_review", documents: out.documents },
      detail: {
        document: {
          id, status: "needs_review", original_filename: file.name, mime: "application/pdf", size_bytes: file.size,
          sha256, page_count: pages.length, created_at: now, updated_at: now,
        },
        jobs: [job("parse", read - started), job("classify, extract, validate, score", performance.now() - begin)],
        pages: pages.map((p) => ({
          page_no: p.page_no, width: p.width, height: p.height, rotation: 0, deskew_angle: 0,
          page_kind: "native_text" as const, blank: p.words.length === 0,
        })),
      },
    };
  } finally {
    await task.destroy();
  }
}
