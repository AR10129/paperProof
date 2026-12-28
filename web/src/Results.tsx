const REPORT = "https://github.com/AR10129/paperProof/blob/main/evals/reports/m10-final/README.md";

/** From evals/reports/m10-final. */
export const UNSEEN = { first: 70.0, now: 93.0 };

const Bar = ({ name, value, now }: { name: string; value: number; now?: boolean }) => (
  <div className={now ? "meter now" : "meter"}>
    <div>
      <span>{name}</span>
      <b>{value.toFixed(1)}</b>
    </div>
    <i style={{ "--w": `${value}%` } as React.CSSProperties} />
  </div>
);

export const Bars = ({ first, now }: { first: number; now: number }) => (
  <div className="bars">
    <Bar name="First version" value={first} />
    <Bar name="Now" value={now} now />
  </div>
);

const COMPARED = [
  { name: "All documents", note: "50 invoices, receipts and contracts", first: 64.3, now: 84.5 },
  { name: "Invoice layouts never seen before", note: "20 generated invoices", ...UNSEEN },
  { name: "Real invoices and receipts", note: "24 documents", first: 57.4, now: 74.1 },
  {
    name: "Real invoices of TV and radio stations",
    note: "11, then 12 others after fixes; labels made by a model and checked by a person",
    first: 54.6,
    now: 90.9,
  },
];

const FACTS = [
  ["88.0", "invoices, field F1"],
  ["80.1", "contracts, field F1"],
  ["74.4", "receipts, field F1"],
  ["86.3%", "of the answers it gives to questions are right"],
  ["92.3%", "of questions without an answer are refused"],
  ["714 of 714", "hidden instructions to an AI were noticed"],
];

export default function Results() {
  return (
    <article className="wide page-top">
      <h1>Results</h1>
      <p className="lead">
        Field F1, in percent: it counts values that are wrong or missing, and values that are made up. The test documents
        were kept apart and scored with the code frozen.
      </p>
      <div className="compare">
        {COMPARED.map((c) => (
          <section key={c.name}>
            <div>
              <h2>{c.name}</h2>
              <p>{c.note}</p>
            </div>
            <Bars first={c.first} now={c.now} />
          </section>
        ))}
      </div>
      <dl className="facts">
        {FACTS.map(([n, what]) => (
          <div key={what}>
            <dt>{n}</dt>
            <dd>{what}</dd>
          </div>
        ))}
      </dl>
      <section className="limits">
        <h2>What it still gets wrong</h2>
        <ul>
          <li>Receipts are the weakest kind, and about one contract clause in three is missed.</li>
          <li>
            No kind of document is proven accurate enough to skip a person yet. The bar is 98% right, with 95% certainty, so
            every document is offered for review.
          </li>
          <li>Of 264 wrong values planted in documents, 108 were taken without a flag.</li>
          <li>The station invoices are few and look alike. 90.9 is not a number for invoices in general.</li>
        </ul>
        <p>
          <a className="more" href={REPORT}>Read the full report</a>
        </p>
      </section>
    </article>
  );
}
