import { useEffect, useState, useSyncExternalStore } from "react";
import { errorText } from "./api";
import { tryFile, warmUpDemo } from "./demo";

const STEPS = ["Read the pages", "Start the engine", "Extract and check"];

/** The upload in progress. It is kept here because it goes on when the visitor opens another page. */
interface Upload {
  work: { step: number; note: string } | null;
  error: string;
}
let upload: Upload = { work: null, error: "" };
const boxes = new Set<() => void>(); // the upload boxes on the screen
const set = (u: Upload) => {
  upload = u;
  boxes.forEach((changed) => changed());
};
const subscribe = (changed: () => void) => {
  boxes.add(changed);
  return () => void boxes.delete(changed);
};
const fail = (e: unknown) => set({ work: null, error: errorText(e) });

async function start(file: File | undefined) {
  if (!file || upload.work) return;
  set({ work: { step: 0, note: file.name }, error: "" });
  try {
    const d = await tryFile(file, (step, note) => set({ work: { step, note }, error: "" }));
    // Somebody who went on to another page stays there, and finds the file under Documents.
    if (boxes.size > 0) location.hash = `#/document/${d.id}`;
    set({ work: null, error: "" });
  } catch (e) {
    fail(e);
  }
}

async function sample() {
  const name = "sample-invoice.pdf";
  const res = await fetch(name);
  if (!res.ok) throw new Error("The sample could not be loaded.");
  await start(new File([await res.blob()], name, { type: "application/pdf" }));
}

/** Public site: run the pipeline on a PDF of the visitor, in the browser. */
export default function TryIt() {
  const { work, error } = useSyncExternalStore(subscribe, () => upload);
  const [over, setOver] = useState(false);

  // The engine is loaded as soon as somebody shows interest, so that it is there when the file is.
  const interest = () => void warmUpDemo().catch(() => undefined);

  // A file may be dropped anywhere: beside the box, the browser would leave this page and open it.
  useEffect(() => {
    const onDrag = (e: DragEvent) => {
      e.preventDefault();
      setOver(e.type === "dragover");
      if (e.type === "drop") void start(e.dataTransfer?.files[0]);
    };
    const events = ["dragover", "dragleave", "drop"] as const;
    events.forEach((n) => window.addEventListener(n, onDrag));
    return () => events.forEach((n) => window.removeEventListener(n, onDrag));
  });

  if (work)
    return (
      <div className="tryit">
        <div className="working" role="status">
          <ol>
            {STEPS.map((s, i) => (
              <li key={s} className={i < work.step ? "done" : i === work.step ? "on" : ""}>
                {s}
              </li>
            ))}
          </ol>
          <p>{work.note}</p>
        </div>
      </div>
    );
  return (
    <div className="tryit" onMouseEnter={interest}>
      <div className={over ? "drop over" : "drop"}>
        <span>{over ? "Let go to read it" : "Drop a PDF here"}</span>
        <label className="button dark">
          Choose file
          <input
            type="file"
            accept="application/pdf,.pdf"
            onFocus={interest}
            onChange={(e) => {
              void start(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>
      </div>
      {error ? (
        <p className="reason" role="alert">
          {error}
        </p>
      ) : (
        <p className="note">
          Your file stays in your browser.{" "}
          <button className="more" onClick={() => sample().catch(fail)}>
            Try a sample
          </button>
        </p>
      )}
    </div>
  );
}
