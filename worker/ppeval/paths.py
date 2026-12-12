"""Where evals read and write. Only evals/subsets, evals/ci and evals/reports are committed."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    env = os.environ.get("PP_REPO_ROOT")
    return Path(env).resolve() if env else Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    return repo_root() / "data"


def evals_dir() -> Path:
    return repo_root() / "evals"


def cache_dir() -> Path:
    return evals_dir() / "cache"


def runs_dir() -> Path:
    return evals_dir() / "runs"


def reports_dir() -> Path:
    return evals_dir() / "reports"


def subsets_path() -> Path:
    return evals_dir() / "subsets" / "subsets.v1.json"


def ci_dir() -> Path:
    return evals_dir() / "ci"
