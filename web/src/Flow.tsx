import { ReactNode, useEffect, useRef, useState } from "react";

const Row = ({ a, b, hit }: { a: string; b: string; hit?: boolean }) => (
  <div className={hit ? "row hit" : "row"}>
    <span>{a}</span>
    <span>{b}</span>
  </div>
);
const Lines = ({ of }: { of: number[] }) => of.map((w, i) => <i key={i} className="line" style={{ width: `${w}%` }} />);

/** The sample documents, much shortened: what the page says, and what is found on it. */
const SHEETS: { title: string; from: string; body: ReactNode; found: string; warn?: boolean }[] = [
  {
    title: "Invoice", from: "Pennywhistle Paper Co.", found: "Total 651.66",
    body: <><Row a="Copy paper A4" b="378.00" /><Row a="Shipping labels" b="114.00" /><Row a="Archive boxes" b="110.00" /><Row a="Tax" b="49.66" /><Row a="Total due" b="651.66" hit /></>,
  },
  {
    title: "Mutual NDA", from: "Brindlewick Analytics", found: "New York law",
    body: <><Lines of={[100, 94, 98, 70]} /><p className="hit">Governed by the laws of the State of New York.</p><Lines of={[96, 100, 62]} /></>,
  },
  {
    title: "Receipt", from: "The Copper Kettle", found: "Total 17.82",
    body: <><Row a="Subtotal" b="16.50" /><Row a="Tax" b="1.32" /><Row a="Total" b="17.82" hit /><Lines of={[60, 44]} /></>,
  },
  {
    title: "Maintenance agreement", from: "Alderfinch Robotics", found: "Renews itself", warn: true,
    body: <><Lines of={[98, 92, 100]} /><p className="hit">Renews automatically for one-year periods.</p><Lines of={[100, 88, 95]} /></>,
  },
  {
    title: "Invoice", from: "Alderfinch Robotics, Inc.", found: "Due 30 Oct 2026",
    body: <><Row a="Invoice no." b="AR-1187" /><Row a="Issued" b="30 Sep 2026" /><Row a="Due" b="30 Oct 2026" hit /><Row a="Total" b="4,572.80" /></>,
  },
  {
    title: "Invoice", from: "Gristmill Freight Ltd.", found: "Does not add up", warn: true,
    body: <><Row a="Subtotal" b="948.00" /><Row a="Tax" b="78.21" /><Row a="Total" b="1,926.21" hit /><Lines of={[80, 52]} /></>,
  },
];
const COUNT = 12; // enough for a very wide screen; those that do not fit are left out
const CROSSING_MS = 64_000;

export const Icon = ({ warn }: { warn?: boolean }) => (
  <svg className={warn ? "icon warn" : "icon"} viewBox="0 0 16 16" aria-hidden="true">
    <path d={warn ? "M8 2 14.5 13.5h-13zM8 6.500v3M8 11.600v.1" : "M3 8.500 6.500 12 13 4.500"} />
  </svg>
);

/** Documents pass from left to right along a curve; the line in the middle reads them. Decoration only. */
export default function Flow() {
  const box = useRef<HTMLDivElement>(null);
  const at = useRef(0.02);
  const [moving, setMoving] = useState(() => !matchMedia("(prefers-reduced-motion: reduce)").matches);

  useEffect(() => {
    const el = box.current!;
    const sheets = [...el.querySelectorAll<HTMLElement>(".sheet")];
    let W = 0, H = 0, S = 0, shown = 0, frame = 0, last = 0;
    const x = (u: number) => -S + u * (W + 2 * S);
    const y = (u: number) => {
      const low = H - S * 0.5 - 58;
      const high = W < 860 ? low - S * 0.5 : H * 0.2;
      return low - (low - high) * Math.abs(2 * u - 1) ** 2.3;
    };
    const draw = () => {
      for (let i = 0; i < shown; i++) {
        const u = (at.current + i / shown) % 1;
        const tilt = Math.atan2(y(u + 0.004) - y(u - 0.004), x(0.008) - x(0)) * (180 / Math.PI) * 0.32;
        const scale = 1 - 0.16 * (2 * u - 1) ** 2;
        sheets[i].style.transform = `translate(${x(u) - S / 2}px, ${y(u) - S / 2}px) rotate(${tilt}deg) scale(${scale})`;
        sheets[i].classList.toggle("read", u > 0.5);
      }
    };
    const layout = () => {
      W = el.clientWidth;
      H = el.clientHeight;
      S = W < 860 ? 138 : Math.min(186, Math.max(150, Math.min(W * 0.125, H * 0.225)));
      shown = Math.min(COUNT, Math.max(4, Math.round((W + 2 * S) / (S * (W < 860 ? 1.3 : 1.42)))));
      sheets.forEach((s, i) => (s.hidden = i >= shown));
      el.style.setProperty("--size", `${S}px`);
      el.style.setProperty("--scan", `${y(0.5) - S * 0.65}px`);
      draw();
    };
    const go = (t: number) => {
      at.current = (at.current + Math.min(50, t - last) / CROSSING_MS) % 1;
      last = t;
      draw();
      frame = requestAnimationFrame(go);
    };
    const size = new ResizeObserver(layout);
    size.observe(el);
    layout();
    if (moving) frame = requestAnimationFrame((t) => go((last = t)));
    return () => {
      size.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [moving]);

  return (
    <>
      <div className="flow" ref={box} aria-hidden="true">
        <div className="lane">
          {Array.from({ length: COUNT }, (_, i) => SHEETS[i % SHEETS.length]).map((s, i) => (
            <div key={i} className="sheet">
              <div className="paper">
                <b>{s.title}</b>
                {s.from}
                <div className="text">{s.body}</div>
              </div>
              <div className="found">
                <Icon warn={s.warn} />
                {s.found}
              </div>
            </div>
          ))}
        </div>
        <div className="scan" />
      </div>
      <button className="pause" onClick={() => setMoving(!moving)} aria-label={moving ? "Pause the animation" : "Play the animation"}>
        <svg viewBox="0 0 12 12" aria-hidden="true">
          <path d={moving ? "M2 1h3v10H2zM7 1h3v10H7z" : "M2.500 1 11 6l-8.500 5z"} />
        </svg>
      </button>
    </>
  );
}
