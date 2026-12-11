"""Checksummed downloads + the download manifest (data/manifests/downloads.v1.json).

Each artifact's SHA-256 is pinned in the committed manifest: the first download records it
(trust on first use, with the publisher's checksum compared where one exists), every later
download must match it.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ppdata import paths
from ppdata.hashing import md5_file, sha256_file
from ppdata.http import PoliteClient, free_bytes

MIN_FREE_BYTES = 5 * 1024**3


class ChecksumError(Exception):
    pass


class DiskSpaceError(Exception):
    pass


def manifest_path() -> Path:
    return paths.manifests_dir() / "downloads.v1.json"


def load_manifest() -> dict[str, Any]:
    p = manifest_path()
    if p.exists():
        data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
        return data
    return {"version": 1, "artifacts": {}}


def save_manifest(m: dict[str, Any]) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    m["artifacts"] = dict(sorted(m["artifacts"].items()))
    p.write_text(json.dumps(m, indent=1) + "\n", encoding="utf-8", newline="\n")


@dataclass(frozen=True)
class Artifact:
    key: str  # e.g. "funsd/dataset.zip"
    url: str
    md5: str | None = None  # publisher checksum, if any
    approx_bytes: int = 0

    @property
    def path(self) -> Path:
        return paths.raw_dir() / self.key


def check_disk(need: int) -> None:
    free = free_bytes(paths.data_dir())
    if free - need < MIN_FREE_BYTES:
        raise DiskSpaceError(
            f"need ~{need / 1e9:.2f} GB but only {free / 1e9:.1f} GB free "
            f"(keeping {MIN_FREE_BYTES / 1e9:.0f} GB spare)"
        )


def fetch(art: Artifact, client: PoliteClient, manifest: dict[str, Any]) -> Path:
    """Download (or reuse) an artifact and verify it against the pinned checksum."""
    pinned = manifest["artifacts"].get(art.key, {}).get("sha256")
    if art.path.exists():
        digest = sha256_file(art.path)
        if pinned and digest != pinned:
            raise ChecksumError(f"{art.key}: on-disk sha256 {digest} != pinned {pinned}; delete it and retry")
        if not pinned:
            _record(art, digest, manifest)
        return art.path
    check_disk(art.approx_bytes)
    print(f"downloading {art.key} (~{art.approx_bytes / 1e6:.0f} MB) from {art.url}")
    client.get(art.url, dest=art.path)
    digest = sha256_file(art.path)
    if art.md5 and md5_file(art.path) != art.md5:
        art.path.unlink()
        raise ChecksumError(f"{art.key}: md5 does not match the publisher's checksum")
    if pinned and digest != pinned:
        art.path.unlink()
        raise ChecksumError(f"{art.key}: sha256 {digest} != pinned {pinned}")
    _record(art, digest, manifest)
    return art.path


def _record(art: Artifact, digest: str, manifest: dict[str, Any]) -> None:
    manifest["artifacts"][art.key] = {
        "url": art.url,
        "sha256": digest,
        "bytes": art.path.stat().st_size,
        "first_fetched": manifest["artifacts"].get(art.key, {}).get("first_fetched")
        or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    save_manifest(manifest)


def git_sparse_checkout(repo: str, dest: Path, rev: str, subdirs: list[str]) -> Path:
    """Shallow, sparse clone pinned to a commit (the commit id is the checksum)."""
    git = ["git", "-c", "advice.detachedHead=false"]
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                *git,
                "clone",
                "--filter=blob:none",
                "--no-checkout",
                "--depth",
                "1",
                "--branch",
                "master",
                repo,
                str(dest),
            ],
            check=True,
        )
        subprocess.run([*git, "-C", str(dest), "sparse-checkout", "set", *subdirs], check=True)
        subprocess.run([*git, "-C", str(dest), "checkout"], check=True)
    head = subprocess.run(
        [*git, "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if rev and head != rev:
        raise ChecksumError(f"{repo}: checked out {head}, pinned {rev}")
    return dest
