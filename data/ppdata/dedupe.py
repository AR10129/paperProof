"""Duplicate detection: exact (SHA-256) and near-duplicate text (MinHash LSH, Jaccard >= 0.8)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from datasketch import MinHash, MinHashLSH

NUM_PERM = 128
THRESHOLD = 0.8
SHINGLE = 5


def shingles(text: str, k: int = SHINGLE) -> set[str]:
    # Digits are masked so the same vendor template with different amounts/dates collides.
    words = re.sub(r"\d", "0", text.lower()).split()
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def minhash(text: str) -> MinHash:
    m = MinHash(num_perm=NUM_PERM, seed=1)
    for s in shingles(text):
        m.update(s.encode())
    return m


def exact_dupes(items: Iterable[tuple[str, str]]) -> dict[str, str]:
    """(id, sha256) pairs -> {duplicate id: kept id}; the first occurrence is kept."""
    first: dict[str, str] = {}
    dupes: dict[str, str] = {}
    for item_id, sha in items:
        if sha in first:
            dupes[item_id] = first[sha]
        else:
            first[sha] = item_id
    return dupes


def near_dupes(items: Sequence[tuple[str, str]], threshold: float = THRESHOLD) -> dict[str, str]:
    """(id, text) pairs in priority order -> {near-duplicate id: kept id}. Empty texts are skipped."""
    lsh = MinHashLSH(threshold=threshold, num_perm=NUM_PERM)
    hashes: dict[str, MinHash] = {}
    dupes: dict[str, str] = {}
    for item_id, text in items:
        if not shingles(text):
            continue
        m = minhash(text)
        hits = [h for h in lsh.query(m) if m.jaccard(hashes[h]) >= threshold]
        if hits:
            dupes[item_id] = hits[0]
            continue
        lsh.insert(item_id, m)
        hashes[item_id] = m
    return dupes
