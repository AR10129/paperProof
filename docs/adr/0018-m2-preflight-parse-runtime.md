# ADR-0018: M2 preflight + parse runtime (dependencies, isolation, normalization)

- Status: accepted · Date: 2026-12-07 · Builds on ADR-0005 (parsing stack), ADR-0006 (schemas)

## Context
M2 turns any accepted upload into a normalized PDF and a Document IR v1. Every input
is untrusted (decompression bombs, malformed PDFs, hostile DOCX), parsers are heavy
(Docling: torch + layout/table models), and downstream code must not care which
parser ran or how the page was originally rotated.

## Decisions (each a small choice; grouped per ADR-0000 guidance)

| Concern | Options | Failure modes | Decision |
|---|---|---|---|
| Where coordinates live | (a) raw input space + per-page transforms in IR; (b) **bake orientation into the normalized PDF** | (a) every consumer (UI overlay, grounding, chunking) must apply transforms and gets it wrong eventually; (b) re-encoding cost on scanned pages | **(b)**: preflight writes every page upright. Native pages are re-embedded with `show_pdf_page(rotate=…)` (text layer kept); scanned pages are rotated (Tesseract OSD), deskewed (projection profile) and re-encoded **image-only** at 300 DPI. IR coordinates are the normalized PDF's display space, which is what pdf.js renders. `rotation`/`deskew_angle` record what was corrected. |
| Old text layers on scans | trust them; **drop them** | prior OCR can be garbage (EDGE_CASES #40) and differs per scanner | Scanned pages are image-only after preflight, so every parser OCRs every scan the same way and OCR confidence is always ours. |
| Isolation | in-process; subprocess per job; **one long-lived child, recycled** | in-process: a parser segfault/OOM kills the worker; per-job spawn reloads Docling models (≈10 s) per document | `ProcessPoolExecutor(max_workers=1, forkserver)` with `RLIMIT_AS` (default 6 GiB, `PP_CHILD_RLIMIT_AS_MB`) and a per-stage timeout (parse: 120 s + 30 s/page, cap 1 h); the child is its own process group, so a kill also takes the tools it started (LibreOffice, Tesseract); a tool that times out has its whole process tree killed; compose runs the worker with `init: true` to reap orphans. The child is killed and replaced on timeout or crash and recycled every 50 tasks. Exceptions that cannot be pickled (MuPDF's SWIG errors) are re-raised in the parent as `ChildError` with their type and message. The child sees only a scratch dir: no DB, no S3 credentials in use. Timeout/crash → `failed_limits` (terminal, not retried: a bomb would just burn 5 attempts). |
| Page kind | per-document; **per-page from text chars + image-area coverage** | thresholds misjudge pages with a logo + little text | `image ≥ 80%` → scanned; `≥ 20 chars` and `image < 5%` → native (logos are ~1–3%); `≥ 20 chars` otherwise → mixed; else scanned if `image ≥ 15%`. Unit-tested table; revisit with the M3 corpus. |
| Orientation of native pages | trust `/Rotate`; **dominant text-line direction** | `/Rotate` is often wrong in scanner-produced PDFs | Majority vote of line directions (weighted by characters); fall back to `/Rotate` when there is too little text. |
| Deskew | Hough lines; minAreaRect; **projection-profile search** | Hough/minAreaRect are thrown off by tables and stamps | Coarse 0.5° then 0.1° search over ±10° on a 1000-px binarized render; skip below 0.3°. Unit test recovers −7°…+6° within 0.4°. |
| Phone photos | none; **largest convex quad → perspective warp** | backgrounds without a clear page edge | Only for PNG/JPEG uploads; no quad (or the quad is the whole frame) → keep the image as is. |
| Language ID | fastText lid.176 (CC-BY-SA model file); lingua low-accuracy mode | high-accuracy models ship in the wheel (larger image); low-accuracy mode proved unreliable on short documents | lingua, all languages, **high-accuracy** mode: low-accuracy mode called a short English invoice Dutch at confidence 1.0 during the bake-off. Measured cost is about +10 MB RSS. `und` (passes the gate) below 100 letters. Non-`en` with confidence ≥ 0.5 → `failed_unsupported_language` (IR is still stored). |
| IR models | hand-written Pydantic; **generated from the JSON Schema** | generator quirks (RootModel wrappers) | `datamodel-code-generator` with `--collapse-root-models`; a test regenerates and diffs (`scripts/gen_ir_models.sh`). |
| Docling footprint | default (CUDA torch from PyPI); **CPU wheels from the PyTorch index** | PyPI's Linux torch pulls ~3 GB of CUDA libraries | `torch`/`torchvision` pinned to the `pytorch-cpu` uv index; Docling is an optional extra (local Windows dev stays light); layout + TableFormer models baked into the image at build (`docling-tools models download`) and loaded offline (`HF_HUB_OFFLINE=1`) because the worker network has no internet. |
| Tests that need tools | install tools on CI runners; **run inside the image's `test` target** | runner tool versions drift from production | `deploy/Dockerfile.worker` has a `test` target; CI job `worker-image` builds it (GHA layer cache) and runs the full suite against Postgres. |

New runtime dependencies: PyMuPDF (AGPL, accepted in ADR-0005), pytesseract + Tesseract 5 (+OSD), qpdf 12, LibreOffice writer-nogui, opencv-python-headless, numpy, Pillow, jsonschema, pydantic, lingua, rapidfuzz (grounding, ADR-0008; bake-off metrics), docling (+ CPU torch).

## Mitigations / accepted risks
- Image size ≈ 3.8 GB (venv 2.5 GB, of which torch 0.8 GB; models 0.7 GB; OS tools 0.6 GB). Accepted for a document-ML worker; a parser-less "light" image is possible if the bake-off had picked the heuristic parser.
- Worker memory limit raised 2 → 7 GB, so the child's 6 GB `RLIMIT_AS` plus the parent (~0.5 GB) and a 256 MB `/tmp` tmpfs fit, and the rlimit's clean `MemoryError` comes before the cgroup OOM killer. The demo VM has 16 GB (ADR-0016).
- Job scratch (raw, normalized PDF, page PNGs, LibreOffice profiles) is on a disk volume (`PP_SCRATCH_DIR=/scratch`), not tmpfs: a 500-page scan needs several GB. A full disk ends as `failed_limits` (`scratch_full`).
- Re-encoding scans at 300 DPI grows some files; normalized PDFs are internal artifacts with the same retention as raw files.

## How we'll know it was wrong
- `failed_limits` from parse on legitimate documents (> 1% of uploads) → timeouts/rlimit too tight or Docling too slow on CPU.
- Error analysis (M5+) attributes > 10% of extraction misses to orientation/deskew/page-kind mistakes.
- Review UI overlays (M7) misaligned on any page type → the coordinate decision is not holding.
