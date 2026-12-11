"""Both TableFormer modes on each PDF: time, failed tables, and table-word recall vs the PDF text layer."""
import collections, json, logging, os, re, sys, time
from pathlib import Path
import pymupdf
from docling.datamodel.settings import settings
settings.debug.profile_pipeline_timings = True
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode, TesseractCliOcrOptions
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

class Count(logging.Handler):
    def __init__(self): super().__init__(); self.n = 0
    def emit(self, rec):
        if "Discarding" in rec.getMessage(): self.n += 1
cnt = Count(); logging.getLogger().addHandler(cnt); logging.getLogger().setLevel(logging.INFO)

def conv(mode):
    o = PdfPipelineOptions(artifacts_path=os.environ["PP_DOCLING_ARTIFACTS"])
    o.do_ocr = True; o.ocr_options = TesseractCliOcrOptions(lang=["eng"])
    o.do_table_structure = True; o.table_structure_options.do_cell_matching = True
    o.table_structure_options.mode = TableFormerMode.ACCURATE if mode == "accurate" else TableFormerMode.FAST
    o.accelerator_options = AcceleratorOptions(num_threads=2, device=AcceleratorDevice.CPU)
    c = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})
    c.initialize_pipeline(InputFormat.PDF); return c

W = re.compile(r"\S+")
def words(s): return collections.Counter(w.lower() for w in W.findall(s))

convs = {m: conv(m) for m in ("fast", "accurate")}
out = []
for pdf in sorted(Path(sys.argv[1]).glob("*.pdf")):
    d = pymupdf.open(pdf); row = {"file": pdf.name, "pages": d.page_count}
    for m, c in convs.items():
        cnt.n = 0; t = time.time()
        try:
            res = c.convert(str(pdf), raises_on_error=True)
        except Exception as e:
            row[m] = {"error": repr(e)[:200]}; continue
        tot = time.time() - t
        tabs = []
        for tb in res.document.tables:
            g = tb.data; pv = tb.prov[0]; pg = d[pv.page_no - 1]
            bb = pv.bbox.to_top_left_origin(page_height=pg.rect.height)
            rect = pymupdf.Rect(bb.l, bb.t, bb.r, bb.b)
            region = words(" ".join(w[4] for w in pg.get_text("words") if pymupdf.Rect(w[:4]).intersects(rect)
                                    and pymupdf.Rect(w[:4]).get_area() and (pymupdf.Rect(w[:4]) & rect).get_area() / pymupdf.Rect(w[:4]).get_area() > 0.5))
            cells = words(" ".join(c.text for row_ in g.grid for c in row_))
            # grid repeats spanning cells: compare against distinct cell texts
            cells = words(" ".join({(c.start_row_offset_idx, c.start_col_offset_idx): c.text for row_ in g.grid for c in row_}.values()))
            hit = sum((region & cells).values()); n = sum(region.values())
            tabs.append({"page": pv.page_no, "rows": g.num_rows, "cols": g.num_cols, "region_words": n,
                         "recall": round(hit / n, 3) if n else None,
                         "nonempty_cells": sum(1 for c in g.table_cells if c.text.strip())})
        ts = res.timings.get("table_structure")
        row[m] = {"total_s": round(tot, 1), "table_s": round(sum(ts.times), 1) if ts else 0.0,
                  "discarded": cnt.n, "tables": tabs}
        Path(sys.argv[2], f"{pdf.stem}.{m}.json").write_text(json.dumps(
            [{"page": tb.prov[0].page_no, "grid": [[c.text for c in r] for r in tb.data.grid]} for tb in res.document.tables]))
    out.append(row); print(json.dumps(row), flush=True)
Path(sys.argv[2], "compare.json").write_text(json.dumps(out, indent=1))
