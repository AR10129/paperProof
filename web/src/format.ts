import type { Field } from "./api";

export const label = (name: string) => name.replace(/_/g, " ");

/** Amounts are {amount, currency}; lists are contract parties. */
export function show(v: unknown): string {
  if (v == null) return "—";
  if (Array.isArray(v)) return v.map(show).join("; ");
  if (typeof v === "object" && "amount" in v) {
    const m = v as { amount: string; currency: string | null };
    return m.currency ? `${m.amount} ${m.currency}` : m.amount;
  }
  return String(v);
}

/** "page 12, section 8.2, Amendment No. 1" */
export function where(f: Field): string {
  const o = f.origin;
  if (!o) return "";
  return [o.page && `page ${o.page}`, o.section && `section ${o.section}`, o.kind !== "agreement" && (o.part ?? o.kind)]
    .filter(Boolean)
    .join(", ");
}

const REASONS: Record<string, string> = {
  LOW_CONFIDENCE: "the confidence is below the review threshold",
  NO_THRESHOLD: "for this kind of document no confidence is proven high enough to skip a person",
  NOT_CALIBRATED: "there is no calibrated confidence for this pipeline version",
  AMBIGUOUS_CURRENCY: "“$” is printed, but not which dollar",
  AMBIGUOUS_DATE: "the date can be read day-first or month-first",
  AMENDED_SECTION: "an amendment changes this section, but no new value was read",
  DUE_BEFORE_ISSUE: "the due date is before the invoice date",
  ENDS_BEFORE_START: "the contract ends before it starts",
  LINE_ITEMS_MISMATCH: "the line items do not add up to this amount",
  MISSING_FIELD: "this field is normally there, but was not found",
  NEGATIVE_TOTAL: "the total is negative, but this is not a credit note",
  TOTAL_MISMATCH: "subtotal plus tax is not the total",
  UNGROUNDED: "the quoted text does not contain the value",
  UNREADABLE_VALUE: "something was found, but it is not a readable value",
  SUSPICIOUS_TEXT: "the document contains text written for an AI, not for a reader",
  DOC_TYPE_UNCERTAIN: "the kind of document is uncertain",
  BUDGET_EXCEEDED: "extraction stopped at the cost limit",
  MIXED_CURRENCY: "the amounts are in different currencies",
  LINE_ITEMS_UNCONFIRMED: "the line items could not be checked against a subtotal: compare them with the page",
};
export const reason = (code: string) => REASONS[code] ?? label(code.toLowerCase());

const MONEY = new Set(["subtotal", "tax_total", "total_amount", "amount_due"]);
const DATES = new Set(["invoice_date", "due_date", "date", "effective_date", "expiration_date"]);

export type Kind = "money" | "date" | "days" | "list" | "text";
export const kindOf = (name: string): Kind =>
  MONEY.has(name)
    ? "money"
    : DATES.has(name)
      ? "date"
      : name === "renewal_notice_days"
        ? "days"
        : name === "parties"
          ? "list"
          : "text";

/** What the edit box starts with. */
export function toText(name: string, f: Field): string {
  const v = f.value ?? f.raw_value;
  if (v == null) return "";
  if (Array.isArray(v)) return v.join("\n");
  if (kindOf(name) === "money") return show(v);
  return String(v);
}

/** "1234.50 USD" -> {amount, currency}. The server checks the value; this only gives it its shape. */
export function fromText(name: string, text: string): unknown {
  const t = text.trim();
  switch (kindOf(name)) {
    case "money": {
      const currency = t.match(/\b[A-Za-z]{3}\b/)?.[0].toUpperCase() ?? null;
      return { amount: t.replace(/[A-Za-z\s]/g, ""), currency };
    }
    case "days":
      return /^\d+$/.test(t) ? Number(t) : t;
    case "list":
      return t.split("\n").map((x) => x.trim()).filter(Boolean);
    default:
      return t;
  }
}

export const HINTS: Record<Kind, string> = {
  money: "1234.50 USD",
  date: "2026-05-13",
  days: "a number of days",
  list: "one name per line",
  text: "",
};
