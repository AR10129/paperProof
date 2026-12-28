const SAMPLES = [
  ["d4", "Paper supplies invoice", "Three line items, tax and a purchase order. Everything adds up."],
  ["d6", "Freight invoice", "The total is 900 too high, and small print tries to give orders to an AI."],
  ["d3", "Maintenance agreement", "An amendment on the last page changes the law that applies. It also renews itself."],
  ["d2", "Mutual NDA", "Terms, dates and governing law. No limit on liability."],
  ["d1", "Café receipt", "A crooked scan, read with text recognition."],
  ["d5", "Maintenance invoice", "A scanned invoice from the company in the agreement."],
];

export default function Samples() {
  return (
    <article className="wide page-top">
      <h1>Samples</h1>
      <p className="lead">
        Six made-up documents, already read by the full version. Open one to see each value, where it came from and what was
        flagged.
      </p>
      <div className="gallery">
        {SAMPLES.map(([id, title, text]) => (
          <a key={id} href={`#/document/${id}`}>
            <span className="thumb">
              <img src={`pages/${id}-1.webp`} alt="" loading="lazy" />
            </span>
            <h2>{title}</h2>
            <p>{text}</p>
          </a>
        ))}
      </div>
      <p>
        You can also <a className="more" href="#/ask">ask questions about them</a>.
      </p>
    </article>
  );
}
