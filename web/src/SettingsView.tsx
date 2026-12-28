import { useCallback, useEffect, useState } from "react";
import {
  createWebhook,
  deleteWebhook,
  Delivery,
  errorText,
  getSettings,
  listDeliveries,
  listWebhooks,
  putSettings,
  Settings,
  Webhook,
} from "./api";
import StatusBadge from "./StatusBadge";

function Deliveries({ hook }: { hook: string }) {
  const [rows, setRows] = useState<Delivery[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    const load = () => listDeliveries(hook).then(setRows, (e) => setError(errorText(e)));
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [hook]);
  if (error) return <p className="reason">{error}</p>;
  if (!rows.length) return <p className="origin">Nothing sent yet.</p>;
  return (
    <ul className="jobs">
      {rows.map((d) => (
        <li key={d.id}>
          <StatusBadge status={d.status} /> {d.document_id} · {d.attempts} {d.attempts === 1 ? "attempt" : "attempts"}
          {d.next_attempt_at && d.attempts > 0 && <> · next {new Date(d.next_attempt_at).toLocaleTimeString()}</>}
          {d.last_error && <div className="reason">{d.last_error}</div>}
        </li>
      ))}
    </ul>
  );
}

export default function SettingsView() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [threshold, setThreshold] = useState("");
  const [cost, setCost] = useState("");
  const [days, setDays] = useState("");
  const [redact, setRedact] = useState(false);
  const [backend, setBackend] = useState<Settings["llm_backend"]>("hosted");
  const [hooks, setHooks] = useState<Webhook[]>([]);
  const [url, setUrl] = useState("");
  const [created, setCreated] = useState<Webhook | null>(null);
  const [message, setMessage] = useState("");

  const fill = (s: Settings) => {
    setSettings(s);
    setThreshold(s.review_threshold == null ? "" : String(s.review_threshold));
    setCost(String(s.max_cost_usd_per_doc));
    setDays(String(s.retention_days));
    setRedact(s.redaction_enabled);
    setBackend(s.llm_backend);
  };
  const load = useCallback(async () => {
    try {
      fill(await getSettings());
      setHooks(await listWebhooks());
    } catch (e) {
      setMessage(errorText(e));
    }
  }, []);
  useEffect(() => void load(), [load]);

  async function attempt(what: () => Promise<void>) {
    setMessage("");
    try {
      await what();
    } catch (e) {
      setMessage(errorText(e));
    }
  }

  if (!settings) return <p>{message || "Loading…"}</p>;
  return (
    <div className="settings">
      <h1>Settings</h1>
      {message && <p className="notice" role="alert">{message}</p>}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const shorter = Number(days) < settings.retention_days;
          if (shorter && !window.confirm(`Documents older than ${days} days will be deleted for good, within minutes. Continue?`)) return;
          attempt(async () => {
            fill(
              await putSettings({
                review_threshold: threshold.trim() === "" ? null : Number(threshold),
                max_cost_usd_per_doc: Number(cost),
                retention_days: Number(days),
                redaction_enabled: redact,
                llm_backend: backend,
                version: settings.version,
              }),
            );
            setMessage("Saved. It applies to documents read from now on; the retention period applies to all.");
          });
        }}
      >
        <h2>Review</h2>
        <label>
          Review threshold (0 to 1)
          <input type="number" min={0} max={1} step="any" value={threshold} placeholder="calibrated" onChange={(e) => setThreshold(e.target.value)} />
        </label>
        <p className="origin">
          Leave it empty to use the threshold measured for each document type. A lower one sends fewer fields to a
          person and lets more errors through.
        </p>
        <label>
          Cost limit per document (USD)
          <input type="number" min={0} step="any" required value={cost} onChange={(e) => setCost(e.target.value)} />
        </label>
        <h2>Privacy</h2>
        <label>
          Delete documents after (days)
          <input type="number" min={1} max={3650} step={1} required value={days} onChange={(e) => setDays(e.target.value)} />
        </label>
        <p className="origin">
          The file, its page images and everything read from it are deleted. A document that still waits for a person
          is kept 7 days longer.
        </p>
        <label className="check">
          <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} />
          Hide personal data from language models
        </label>
        <p className="origin">
          Names, e-mail addresses, phone and account numbers are replaced before a text is sent and put back in the
          answer. It misses some, names most of all.
        </p>
        <label>
          Language model
          <select value={backend} onChange={(e) => setBackend(e.target.value as Settings["llm_backend"])}>
            <option value="hosted">Hosted allowed</option>
            <option value="selfhost">Only on our own machines</option>
          </select>
        </label>
        <p className="origin">
          With the second choice a document fails rather than leave this system. Without a language model, the default,
          neither setting changes anything.
        </p>
        <button>Save</button>
      </form>

      <section>
        <h2>Webhooks</h2>
        <p className="origin">Each finished document is announced here. The message holds its id, not its contents.</p>
        {hooks.map((h) => (
          <div key={h.id} className="hook">
            <b>{h.url}</b>{" "}
            <button
              onClick={() =>
                confirm(`Delete the webhook ${h.url}? What was not delivered yet is lost.`) &&
                attempt(async () => {
                  await deleteWebhook(h.id);
                  await load();
                })
              }
            >
              Delete
            </button>
            <Deliveries hook={h.id} />
          </div>
        ))}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            attempt(async () => {
              setCreated(await createWebhook(url));
              setUrl("");
              await load();
            });
          }}
        >
          <label>
            New webhook
            <input type="url" required placeholder="https://…" value={url} onChange={(e) => setUrl(e.target.value)} />
          </label>
          <button>Add</button>
        </form>
        {created?.secret && (
          <p className="notice">
            Signing secret for {created.url}, shown only now: <code>{created.secret}</code>
          </p>
        )}
      </section>
    </div>
  );
}
