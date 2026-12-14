"""Cut a document into passages along its own structure.

A passage never crosses a section, an exhibit or a table, and it knows which block every character
came from, so a quote from it can be shown on the page.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from paperproof_worker.extract.clauses import sentence_spans
from paperproof_worker.extract.structure import split_parts

CHUNKER_VERSION = "chunks.v1"
# About 250 tokens: the models read 512 at most, question included, and a long passage about
# several things is close to no question.
MAX_WORDS = 170
MIN_WORDS = 40  # a shorter passage is joined with the next one of its section


@dataclass(frozen=True)
class Piece:
    """text[start:end] of the passage is from this block."""

    block_id: str
    page: int
    bbox: list[float]
    start: int
    end: int


@dataclass
class Chunk:
    text: str = ""
    kind: str = "text"  # text | table
    part: str = ""  # heading of the exhibit or amendment it is in
    section: list[str] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)

    @property
    def words(self) -> int:
        return len(self.text.split())

    def add(self, text: str, b: dict[str, Any]) -> None:
        if self.text:
            self.text += "\n"
        start = len(self.text)
        self.text += text
        self.pieces.append(Piece(b["block_id"], b["page_no"], b["bbox"], start, len(self.text)))

    def as_row(self) -> dict[str, Any]:
        return {**asdict(self), "pages": sorted({p.page for p in self.pieces})}


def _split(text: str) -> list[str]:
    """Sentences packed up to MAX_WORDS; a longer sentence is cut between words."""
    out: list[str] = []
    for a, z in sentence_spans(text):
        words = text[a:z].split()
        for i in range(0, len(words), MAX_WORDS):
            s = " ".join(words[i : i + MAX_WORDS])
            if out and len(out[-1].split()) + len(s.split()) <= MAX_WORDS:
                out[-1] += " " + s
            else:
                out.append(s)
    return out


def _split_table(text: str) -> list[str]:
    """Whole rows, with the first row on top of every piece."""
    rows = [r for r in text.split("\n") if r.strip()]
    if not rows:
        return []
    head, out, cur, n = rows[0], [], [rows[0]], len(rows[0].split())
    for r in rows[1:]:
        w = len(r.split())
        if n + w > MAX_WORDS and len(cur) > 1:
            out.append("\n".join(cur))
            cur, n = [head], len(head.split())
        cur.append(r)
        n += w
    return [*out, "\n".join(cur)]


def chunk_blocks(blocks: list[dict[str, Any]], part: str = "") -> list[Chunk]:
    out: list[Chunk] = []
    cur = Chunk(part=part)

    def close() -> None:
        nonlocal cur
        if cur.text:
            out.append(cur)
        cur = Chunk(part=part)

    for b in blocks:
        text = " ".join(str(b["text"]).split()) if b["type"] != "table" else str(b["text"]).strip()
        if b["boilerplate"] or not text:
            continue
        if b["type"] == "table":
            close()
            for piece in _split_table(text):
                out.append(Chunk(kind="table", part=part, section=list(b["section_path"])))
                out[-1].add(piece, b)
            continue
        section = list(b["section_path"])
        # A heading starts something new; so does a section, unless the last one was only a line or two.
        if cur.text and (section[:1] != cur.section[:1] or b["type"] == "heading") and cur.words >= MIN_WORDS:
            close()
        for piece in _split(text):
            if cur.text and cur.words + len(piece.split()) > MAX_WORDS:
                close()
            if not cur.text:
                cur.section = section
            cur.add(piece, b)
    close()
    return out


def chunk_document(ir: dict[str, Any], doc_type: str) -> list[Chunk]:
    if doc_type != "contract":
        return chunk_blocks(sorted(ir["blocks"], key=lambda b: b["reading_order"]))
    return [
        c for p in split_parts(ir) for c in chunk_blocks(p.blocks, p.title if p.kind != "agreement" else "")
    ]
