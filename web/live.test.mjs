// The engine of the demo page (npm run engine), in Node: the made-up documents must give the known values.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { before, test } from "node:test";
import * as pyodide from "pyodide";
import { getDocument } from "pdfjs-dist/legacy/build/pdf.mjs";
import { startEngine } from "./src/engine.ts";
import { documentWords } from "./src/words.ts";

const file = (p) => readFileSync(new URL(p, import.meta.url));
let run;

before(async () => {
  const zip = file("demo/engine/engine.zip");
  const code = zip.buffer.slice(zip.byteOffset, zip.byteOffset + zip.byteLength);
  run = await startEngine(pyodide, fileURLToPath(new URL("node_modules/pyodide/", import.meta.url)), code);
});

async function read(name) {
  const pdf = await getDocument({ data: new Uint8Array(file(`../demo/documents/${name}.pdf`)), verbosity: 0 }).promise;
  return JSON.parse(run(JSON.stringify(await documentWords(pdf))));
}
const recorded = JSON.parse(file("demo/data.json"));
const server = (name) =>
  recorded.results[recorded.documents.find((d) => d.document.original_filename === `${name}.pdf`).document.id].documents[0];

for (const name of ["invoice-paper-supplies", "invoice-freight-does-not-add-up", "maintenance-agreement-with-amendment"])
  test(`${name}: the same values and flags as on the server`, async () => {
    const [doc, ...more] = (await read(name)).documents;
    const want = server(name);
    assert.equal(more.length, 0);
    assert.equal(doc.doc_type, want.doc_type);
    for (const [k, f] of Object.entries(want.fields)) {
      // Two recorded clauses run on into the next heading ("… arose. 7. Assignment."); the browser stops before it.
      const value = typeof f.value === "string" ? f.value.replace(/(?<=\.) \d+\. [A-Z][\w ]+\.$/, "") : f.value;
      assert.deepEqual(doc.fields[k].value, value, k);
    }
    assert.deepEqual(new Set(doc.flags.map((f) => f.code)), new Set(want.flags.map((f) => f.code)));
    for (const f of Object.values(doc.fields))
      if (f.status === "found") assert.ok(f.confidence > 0 && f.evidence.every((e) => e.bbox && e.page), JSON.stringify(f));
  });

test("a scan is refused", async () => {
  assert.deepEqual(await read("receipt-cafe-scanned"), { error: "no_text" });
});

test("CSV: the columns of the server, and no cell that a spreadsheet would run", async () => {
  const { toCsv } = await import("./src/export.ts");
  const field = (value) => ({ value, status: "found", settled: false, route: "needs_review", confidence: 0.9, evidence: [{ page: 1, quote: 'a "b", c' }] });
  const csv = toCsv({
    documents: [{
      id: "s1", doc_type: "invoice", page_start: 1, page_end: 2, fields: { vendor_name: field("=1+1"), total: field({ amount: "-5.00", currency: "USD" }) },
      line_items: [{ description: "Tea", quantity: null, unit_price: null, amount: { amount: "5.00", currency: null } }],
    }],
  });
  assert.equal(csv, [
    "document,doc_type,pages,field,row,value,currency,status,confidence,page,quote",
    's1,invoice,1 to 2,total,,-5.00,USD,"found, not reviewed",0.900,1,"a ""b"", c"',
    "s1,invoice,1 to 2,vendor_name,,'=1+1,,\"found, not reviewed\",0.900,1,\"a \"\"b\"\", c\"",
    "s1,invoice,1 to 2,line_item.description,1,Tea,,,,,",
    "s1,invoice,1 to 2,line_item.amount,1,5.00,,,,,",
    "",
  ].join("\n"));
});
