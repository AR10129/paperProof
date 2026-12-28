import { useEffect, useState } from "react";
import { errorText } from "./api";
import { tryFile, warmUpDemo } from "./demo";

const STEPS = ["Read the pages", "Start the engine", "Extract and check"];

/** Public site: run the pipeline on a PDF of the visitor, in the browser. */
export default function TryIt() {
  const [work, setWork] = useState<{ step: number; note: string } | null>(null);
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);

  async function start(file: File | undefined) {
    if (!file || work) return;
    setError("");
    setWork({ step: 0, note: file.name });
    try {
      const d = await tryFile(file, (step, note) => setWork({ step, note }));
      location.hash = `#/document/${d.id}`;
    } catch (e) {
      setError(errorText(e));
    } finally {
      setWork(null);
    }
  }

  async function sample() {
    const name = "sample-invoice.pdf";
    const res = await fetch(name);
    if (!res.ok) throw new Error("The sample could not be loaded.");
    await start(new File([await res.blob()], name, { type: "application/pdf" }));
  }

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
          <button className="more" onClick={() => sample().catch((e) => setError(errorText(e)))}>
            Try a sample
          </button>
        </p>
      )}
    </div>
  );
}
