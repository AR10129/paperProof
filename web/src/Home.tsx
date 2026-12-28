import { useEffect } from "react";
import { warmUpDemo } from "./demo";
import Flow from "./Flow";
import { Bars, UNSEEN } from "./Results";
import TryIt from "./TryIt";

const REPO = "https://github.com/AR10129/paperProof";
const VIDEO = "https://youtu.be/di9D2ulXoPE";

/** Header of the public site, on the pages that are not the app. */
export function SiteHeader({ view }: { view: string }) {
  const link = (name: string, title: string) => (
    <a href={`#/${name}`} aria-current={view === name ? "page" : undefined}>
      {title}
    </a>
  );
  return (
    <header className="bar">
      <a className="logo" href="#/">paperProof</a>
      <nav className="links">
        {link("how", "How it works")}
        {link("results", "Results")}
        {link("samples", "Samples")}
        <a href={REPO}>GitHub</a>
      </nav>
      <a className="button dark" href="#/documents">Open app</a>
    </header>
  );
}

export const SiteFooter = () => (
  <footer className="foot">
    <span>paperProof</span>
    <nav>
      <a href="#/how">How it works</a>
      <a href="#/results">Results</a>
      <a href="#/samples">Samples</a>
      <a href="#/documents">App</a>
      <a href={REPO}>GitHub</a>
    </nav>
  </footer>
);

export default function Home({ section }: { section?: string }) {
  useEffect(() => {
    if (section) document.getElementById(section)?.scrollIntoView();
  }, [section]);
  // The engine is about 7 MB: most of the wait is over by the time somebody has a file ready.
  useEffect(() => {
    const { connection } = navigator as Navigator & { connection?: { saveData?: boolean } };
    if (connection?.saveData) return; // then it is loaded when it is needed
    const t = setTimeout(() => void warmUpDemo().catch(() => undefined), 500);
    return () => clearTimeout(t);
  }, []);
  return (
    <>
      <section className="hero">
        <Flow />
        <div className="pitch">
          <h1>
            Paperwork in.
            <br />
            <mark>Checked data</mark> out.
          </h1>
          <p className="lead">
            paperProof reads invoices, receipts and contracts, checks them, and shows the exact line behind every value.
          </p>
          <TryIt />
        </div>
      </section>

      <section className="wide split">
        <div>
          <h2>See it in one minute</h2>
          <p>A quick tour with sound: drop in an invoice, check its values, and catch the one that does not add up.</p>
          <p>
            <a className="more" href={VIDEO} target="_blank" rel="noopener noreferrer">Watch on YouTube</a>
          </p>
        </div>
        {/* A link and not a player: the page itself contacts no other service. */}
        <a className="film" href={VIDEO} target="_blank" rel="noopener noreferrer">
          <img src="video-card.webp" width={1280} height={720} loading="lazy" alt="Watch the one-minute video on YouTube" />
        </a>
      </section>

      <section className="wide" id="how">
        <h2>From a page to data you can defend</h2>
        <div className="three">
          <div>
            <h3>Read</h3>
            <p>Finds what kind of document it is, then its fields, line items and clauses.</p>
          </div>
          <div>
            <h3>Check</h3>
            <p>Totals must add up and dates must make sense. Anything odd is flagged for a person.</p>
          </div>
          <div>
            <h3>Show</h3>
            <p>Every value links to the words it came from, marked on the page.</p>
          </div>
        </div>
      </section>

      <section className="wide shot">
        <div>
          <h2>Nothing to take on trust</h2>
          <p>
            Pick a value and see where it was read. This freight invoice prints a total that its own subtotal and tax do
            not support, so it is stopped before anybody pays it.
          </p>
          <p>
            <a className="more" href="#/document/d6">Open this invoice</a>
          </p>
        </div>
        <a href="#/document/d6" className="exhibit" aria-label="Open the freight invoice">
          <img src="pages/d6-1.webp" alt="A sample freight invoice" loading="lazy" />
          <span className="verdict">
            <b>Does not add up</b>
            948.00 + 78.21 is 1,026.21, not 1,926.21
          </span>
        </a>
      </section>

      <section className="wide split">
        <div>
          <h2>Tested on layouts it had never seen</h2>
          <p>Accuracy (field F1) on 20 invoices whose templates were kept aside for the test.</p>
          <p>
            <a className="more" href="#/results">All results, and what it still gets wrong</a>
          </p>
        </div>
        <Bars first={UNSEEN.first} now={UNSEEN.now} />
      </section>

      <section className="wide full">
        <h2>The rest of the system</h2>
        <p>
          This site runs the reading, checking and scoring inside your browser. The full version is a server that also takes
          scans, photos and Word files, answers questions about any document, and sends results to other programs.
        </p>
        <p>
          <a className="more" href={REPO}>See the code and how to run it</a>
        </p>
      </section>
    </>
  );
}
