import { useCallback, useEffect, useRef, useState } from "react";
import { DEMO, deleteDocument, DocumentDetail, DocumentSummary, errorText, getDocument, irUrl, listDocuments, uploadDocument } from "./api";
import StatusBadge from "./StatusBadge";
import { isUploaded } from "./demo";
import TryIt from "./TryIt";

const HAS_RESULT = new Set(["validated", "needs_review", "finalized"]);

export default function Documents({ canUpload, canDelete }: { canUpload: boolean; canDelete: boolean }) {
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [selected, setSelected] = useState<DocumentDetail | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  // The selected id lives in a ref so `refresh` is stable: it must not depend on
  // `selected`, or every refresh (which replaces `selected`) would re-run the
  // polling effect immediately and loop without pause.
  const selectedId = useRef<string | null>(null);
  const inFlight = useRef(false);

  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      setDocs(await listDocuments());
      const id = selectedId.current;
      if (id) {
        const d = await getDocument(id);
        if (selectedId.current === id) setSelected(d);
      }
    } catch (e) {
      setMessage(errorText(e));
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
      setMessage(errorText(e));
    }
  }

  async function remove(d: DocumentSummary) {
    const sure = `Delete “${d.original_filename}” for good? The file, its pages and everything read from it are removed. This cannot be undone.`;
    if (!window.confirm(sure)) return;
    try {
      await deleteDocument(d.id);
      selectedId.current = null;
      setSelected(null);
      setMessage(`${d.original_filename}: deleted`);
      await refresh();
    } catch (e) {
      setMessage(errorText(e));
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
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const doc = selected?.document;
  return (
    <>
      <h1>Documents</h1>
      {DEMO && <TryIt />}
      {canUpload && (
        <section className="upload">
          <input
            type="file"
            multiple
            aria-label="Upload documents"
            disabled={busy}
            accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.docx"
            onChange={(e) => onUpload(e.target.files)}
          />
        </section>
      )}
      {message && <p className="msg">{message}</p>}
      <section className={selected ? "grid" : ""}>
        <table>
          <thead>
            <tr>
              <th>File</th>
              <th>Status</th>
              <th className="when">Uploaded</th>
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id} className={doc?.id === d.id ? "sel" : ""} onClick={() => (DEMO ? (location.hash = `#/document/${d.id}`) : select(d.id))}>
                <td>
                  {DEMO ? <a href={`#/document/${d.id}`}>{d.original_filename}</a> : d.original_filename}
                  {DEMO && <span className="kind">{isUploaded(d.id) ? "Yours, until you close this tab" : "Sample"}</span>}
                </td>
                <td>
                  <StatusBadge status={d.status} />
                </td>
                <td className="when">{new Date(d.created_at).toLocaleString()}</td>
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

        {selected && doc && (
          <aside>
            <h2>{doc.original_filename}</h2>
            {HAS_RESULT.has(doc.status) && (
              <p>
                <a className="button dark" href={`#/document/${doc.id}`}>
                  {doc.status === "needs_review" ? "Review" : "Open result"}
                </a>
              </p>
            )}
            {canDelete && <button className="danger" onClick={() => remove(doc)}>Delete</button>}
            <dl>
              <dt>ID</dt>
              <dd>{doc.id}</dd>
              <dt>Status</dt>
              <dd>
                <StatusBadge status={doc.status} />
                {doc.status_reason && <div className="reason">{doc.status_reason}</div>}
              </dd>
              <dt>Type</dt>
              <dd>{doc.mime}</dd>
              <dt>SHA-256</dt>
              <dd className="mono">{doc.sha256}</dd>
              <dt>Pages</dt>
              <dd>{doc.page_count ?? "—"}</dd>
              <dt>Language</dt>
              <dd>{doc.language ?? "—"}</dd>
              <dt>Trace</dt>
              <dd className="mono">{doc.trace_id ?? "—"}</dd>
            </dl>
            {doc.ir_version && !DEMO && (
              <a href={irUrl(doc.id)} target="_blank" rel="noopener noreferrer">
                IR v{doc.ir_version}
              </a>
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
                  {j.error && (
                    <div className="reason">
                      {j.error.code}: {j.error.message}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </aside>
        )}
      </section>
    </>
  );
}
