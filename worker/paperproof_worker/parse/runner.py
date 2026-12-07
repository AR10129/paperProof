"""Entry points executed inside the isolated child (picklable, top-level)."""

from __future__ import annotations

from functools import cache
from typing import Any

from paperproof_worker.parse.postprocess import build_ir
from paperproof_worker.parse.types import PageInput, ParseFail, Parser

PARSERS = ("docling", "pymupdf-tesseract")


@cache
def get_parser(name: str) -> Parser:
    """One instance per child process: Docling's models load once and stay warm."""
    if name == "pymupdf-tesseract":
        from paperproof_worker.parse.heuristic import HeuristicParser

        return HeuristicParser()
    if name == "docling":
        from paperproof_worker.parse.docling_parser import DoclingParser

        return DoclingParser()
    raise ValueError(f"unknown parser {name!r} (known: {', '.join(PARSERS)})")


def run_parse(
    pdf_path: str,
    pages: list[dict[str, Any]],
    parser_name: str,
    document_id: str,
    source_sha256: str,
    normalized_sha256: str,
) -> dict[str, Any]:
    parser = get_parser(parser_name)
    pages_in = [PageInput(**p) for p in pages]
    import pymupdf

    try:
        parsed = parser.parse(pdf_path, pages_in)
    except pymupdf.mupdf.FzErrorBase as e:  # damaged content that survived preflight
        raise ParseFail(
            "failed_corrupt", "unreadable_content", f"the PDF content is damaged: {e}"[:300]
        ) from e
    return build_ir(
        document_id=document_id,
        source_sha256=source_sha256,
        normalized_sha256=normalized_sha256,
        parser=parser.info(),
        pages_in=pages_in,
        parsed=parsed,
    )


def parser_info(parser_name: str) -> dict[str, Any]:
    info = get_parser(parser_name).info()
    return {"name": info.name, "version": info.version, "ocr": info.ocr, "config_hash": info.config_hash}
