"""Collects what the demo page needs to run the pipeline in the browser, into demo/engine (not committed):
Python as WebAssembly (the npm package pyodide) and the parts of the worker that need no server.

    npm ci && pip install rapidfuzz==<version in worker/uv.lock> && npm run engine
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import sys
import zipfile
from importlib.metadata import version
from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
WORKER = ROOT / "worker" / "paperproof_worker"
OUT = WEB / "demo" / "engine"
PYODIDE = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
MODULES = ["__init__.py", "browser.py", "normalize.py", "steps.py", "parse/postprocess.py", "parse/types.py"]
PACKAGES = ["classify", "confidence", "extract", "validate"]


def rapidfuzz() -> Path:
    """Its Python version gives the same scores as the compiled one, so no build for WebAssembly is needed."""
    lock = (ROOT / "worker" / "uv.lock").read_text(encoding="utf-8")
    want = re.search(r'name = "rapidfuzz"\nversion = "(.+?)"', lock)
    spec = importlib.util.find_spec("rapidfuzz")
    if not want or not spec or not spec.origin or version("rapidfuzz") != want[1]:
        sys.exit(f"needs rapidfuzz {want[1] if want else '?'}, as in worker/uv.lock")
    return Path(spec.origin).parent


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    for name in PYODIDE:
        shutil.copy(WEB / "node_modules" / "pyodide" / name, OUT / name)
    files = [(WORKER / m, f"paperproof_worker/{m}") for m in MODULES]
    for p in PACKAGES:
        files += [(f, f"paperproof_worker/{p}/{f.name}") for f in (WORKER / p).iterdir() if f.is_file()]
    files += [(f, f"schemas/extraction/{f.name}") for f in (ROOT / "schemas" / "extraction").glob("*.json")]
    fuzz = rapidfuzz()
    for f in [*fuzz.glob("*.py"), *(fuzz / "distance").glob("*.py")]:
        files.append((f, f"rapidfuzz/{f.relative_to(fuzz).as_posix()}"))
    with zipfile.ZipFile(OUT / "engine.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for path, name in files:
            z.write(path, name)
    print(f"{OUT}: {sum(f.stat().st_size for f in OUT.iterdir()) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
