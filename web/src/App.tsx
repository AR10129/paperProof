import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  DocumentDetail,
  DocumentSummary,
  getDocument,
  getIR,
  getKey,
  listDocuments,
  setKey,
  uploadDocument,
} from "./api";

// Parse is the last stage until classify lands (M5).
const TERMINAL = new Set(["parsed", "finalized"]);
const isFailed = (s: string) => s.startsWith("failed");

function StatusBadge({ status }: { status: string }) {
  const cls = isFailed(status) ? "bad" : TERMINAL.has(status) ? "good" : "busy";
  return <span className={`badge ${cls}`}>{status}</span>;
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
