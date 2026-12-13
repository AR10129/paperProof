import { useEffect, useState } from "react";
import { Evidence, Page, pageImage } from "./api";

const MARGIN = 2; // points around the quoted words, so the frame does not cover them

/** The page image with a frame around each quote. Image and boxes share the page's own coordinates. */
export default function PageView({
  docId,
  page,
  info,
  boxes,
  first,
  last,
  onPage,
}: {
  docId: string;
  page: number;
  info?: Page;
  boxes: Evidence[];
  first: number;
  last: number;
  onPage: (p: number) => void;
}) {
  const [missing, setMissing] = useState(false);
  useEffect(() => setMissing(false), [docId, page]);
  const here = boxes.filter((b) => b.page === page && b.bbox);
  return (
    <div className="page">
      <div className="pager">
        <button disabled={page <= first} onClick={() => onPage(page - 1)} aria-label="Previous page">‹</button>
        page {page}
        {last > first && ` of ${first}–${last}`}
        <button disabled={page >= last} onClick={() => onPage(page + 1)} aria-label="Next page">›</button>
      </div>
      {missing && <p className="empty">There is no image of this page. The quotes at the right still apply.</p>}
      {info && !missing && (
        <svg viewBox={`0 0 ${info.width} ${info.height}`} role="img" aria-label={`Page ${page}`}>
          <image
            href={pageImage(docId, page)}
            width={info.width}
            height={info.height}
            preserveAspectRatio="none"
            onError={() => setMissing(true)}
          />
          {here.map((b, i) => {
            const [x0, y0, x1, y1] = b.bbox!;
            return (
              <rect
                key={i}
                className="box"
                x={x0 - MARGIN}
                y={y0 - MARGIN}
                width={x1 - x0 + 2 * MARGIN}
                height={y1 - y0 + 2 * MARGIN}
              />
            );
          })}
        </svg>
      )}
    </div>
  );
}
