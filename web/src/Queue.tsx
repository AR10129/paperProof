import { useEffect, useState } from "react";
import { errorText, QueueItem, reviewQueue } from "./api";

export default function Queue() {
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    const load = () =>
      reviewQueue()
        .then((r) => {
          if (current) {
            setItems(r.items);
            setTotal(r.total);
            setError("");
          }
        })
        .catch((e) => current && setError(errorText(e)));
    load();
    const t = setInterval(load, 5000);
    return () => {
      current = false;
      clearInterval(t);
    };
  }, []);

  if (error) return <p className="reason">{error}</p>;
  if (!items) return <p>Loading…</p>;
  return (
    <>
      <h1>Review</h1>
      <p className="lead">
        {total === 0 ? "Nothing is waiting for review." : `${total} waiting, oldest first.`}
        {items[0] && (
          <a className="button dark next" href={`#/document/${items[0].document_id}/${items[0].id}`}>
            Start reviewing
          </a>
        )}
      </p>
      {items.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>File</th>
              <th>Type</th>
              <th>Pages</th>
              <th>To decide</th>
              <th>Waiting since</th>
            </tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.id} onClick={() => (location.hash = `#/document/${i.document_id}/${i.id}`)}>
                <td>{i.original_filename}</td>
                <td>{i.doc_type}</td>
                <td>{i.page_start === i.page_end ? i.page_start : `${i.page_start}–${i.page_end}`}</td>
                <td>
                  {i.open_fields} {i.open_fields === 1 ? "field" : "fields"}
                  {i.needs_sign_off && " + sign-off"}
                </td>
                <td>{new Date(i.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
