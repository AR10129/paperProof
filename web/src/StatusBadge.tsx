const GOOD = new Set(["validated", "finalized", "succeeded", "delivered", "auto_accepted"]);
const BAD = /^(failed|dead)/;

export default function StatusBadge({ status }: { status: string }) {
  const cls = BAD.test(status) ? "bad" : GOOD.has(status) ? "good" : "busy";
  return <span className={`badge ${cls}`}>{status.replace(/_/g, " ")}</span>;
}
