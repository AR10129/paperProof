// The result as a file, made in the browser. The CSV has the columns and rules of the server (export.go).
import type { Result } from "./api";

const HEADER = ["document", "doc_type", "pages", "field", "row", "value", "currency", "status", "confidence", "page", "quote"];

/** A spreadsheet runs a cell that starts with one of these as a formula, and the text is from somebody's file. */
const safe = (s: string) => (/^[=+\-@\t\r\n]/.test(s) && !/^-?[0-9][0-9.,]*$/.test(s) ? `'${s}` : s);
const cell = (s: string) => (/[",\r\n]|^\s/.test(s) ? `"${s.replaceAll('"', '""')}"` : s);

function flat(v: unknown): [value: string, currency: string] {
  if (v == null) return ["", ""];
  if (Array.isArray(v)) return [v.join("; "), ""];
  if (typeof v !== "object") return [String(v), ""];
  if ("amount" in v) return [String(v.amount), "currency" in v && v.currency ? String(v.currency) : ""];
  return [JSON.stringify(v), ""];
}

export function toCsv(result: Result): string {
  const rows = [HEADER];
  for (const d of result.documents) {
    const pages = `${d.page_start} to ${d.page_end}`;
    for (const name of Object.keys(d.fields).sort()) {
      const f = d.fields[name];
      const open = !f.settled && f.route === "needs_review";
      const e = f.evidence[0];
      rows.push([
        d.id, d.doc_type, pages, name, "", ...flat(f.value), open ? `${f.status}, not reviewed` : f.status,
        f.confidence?.toFixed(3) ?? "", e?.page ? String(e.page) : "", e?.quote ?? "",
      ]);
    }
    d.line_items.forEach((item, i) => {
      for (const name of ["description", "quantity", "unit_price", "amount"] as const) {
        const [value, currency] = flat(item[name]);
        if (value) rows.push([d.id, d.doc_type, pages, `line_item.${name}`, String(i + 1), value, currency, "", "", "", ""]);
      }
    });
  }
  return rows.map((r) => r.map((c) => cell(safe(c))).join(",") + "\n").join("");
}

export function save(name: string, type: string, text: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}
