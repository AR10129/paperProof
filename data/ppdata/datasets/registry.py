"""Dataset registry: name -> module with download(client, manifest) and convert()."""

from __future__ import annotations

from types import ModuleType

from ppdata.datasets import cord, cuad, deepform, funsd, kleister_nda, sroie

DATASETS: dict[str, ModuleType] = {m.SOURCE: m for m in (funsd, cord, sroie, cuad, kleister_nda, deepform)}
# DocILE needs a registration token from the authors (https://github.com/rossumai/docile); not automated.
MANUAL = {"docile": "request access at https://docile.rossum.ai/, then place the archive in data/raw/docile/"}
