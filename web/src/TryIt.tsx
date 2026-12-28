import { DragEvent, useState } from "react";
import { errorText } from "./api";
import { tryFile, warmUpDemo } from "./demo";

/** Demo page: run the pipeline on a PDF of the visitor, in the browser. */
export default function TryIt() {
  const [step, setStep] = useState("");
  const [error, setError] = useState("");
  const [over, setOver] = useState(false);

  async function start(file: File | undefined) {
    if (!file || step) return;
    setError("");
    setStep("Opening the file…");
    try {
      const d = await tryFile(file, setStep);
      location.hash = `#/document/${d.id}`;
    } catch (e) {
      setError(errorText(e));
    } finally {
      setStep("");
    }
  }

  async function sample() {
    const name = "sample-invoice.pdf";
    const res = await fetch(name);
    await start(new File([await res.blob()], name, { type: "application/pdf" }));
  }

  // The engine is loaded as soon as somebody shows interest, so that it is there when the file is.
  const interest = () => void warmUpDemo().catch(() => undefined);
  const drag = (on: boolean) => (e: DragEvent) => {
    e.preventDefault();
    setOver(on);
  };
  return (
    <section
      className={over ? "tryit over" : "tryit"}
      onMouseEnter={interest}
      onDragOver={drag(true)}
      onDragLeave={drag(false)}
      onDrop={(e) => {
        drag(false)(e);
        void start(e.dataTransfer.files[0]);
      }}
    >
      <h2>Try it with your own PDF</h2>
      <p>An invoice, a receipt or a contract in English, with text in it. Up to 40 pages.</p>
      <p>
        <label className={step ? "button primary off" : "button primary"}>
          Choose a PDF
          <input
            type="file"
            accept="application/pdf,.pdf"
            disabled={!!step}
            onFocus={interest}
            onChange={(e) => {
              void start(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </label>{" "}
        <button disabled={!!step} onClick={() => sample().catch((e) => setError(errorText(e)))}>
          Use a sample invoice
        </button>{" "}
        <span className="hint">or drop a file here</span>
      </p>
      {step && <p role="status">{step}</p>}
      {error && (
        <p className="reason" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
