"""The naive LLM baseline: one prompt, the whole document, nothing checked afterwards."""

from __future__ import annotations

import os
from html import escape
from pathlib import Path
from typing import Any

from paperproof_worker.extract.types import (
    SCHEMA_VERSIONS,
    SCHEMAS,
    Candidate,
    Evidence,
    Extraction,
    extraction_schema,
)
from paperproof_worker.llm import LLMClient, LLMRequest, complete_validated, usage

PROMPT_VERSION = "extract_baseline.v1"


def prompts_dir() -> Path:
    env = os.environ.get("PP_PROMPTS_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[3] / "prompts"


def render_document(ir: dict[str, Any]) -> str:
    """Blocks in reading order. Text is escaped so a document cannot close its own tag."""
    blocks = sorted(ir["blocks"], key=lambda b: b["reading_order"])
    return "\n".join(
        ["<document>"]
        + [
            f'<block id="{b["block_id"]}" page="{b["page_no"]}">{escape(b["text"], quote=False)}</block>'
            for b in blocks
            if not b["boilerplate"] and b["text"].strip()
        ]
        + ["</document>"]
    )


class LLMBaseline:
    name = "llm-baseline"

    def __init__(self, client: LLMClient, model: str, params: dict[str, Any] | None = None, note: str = ""):
        """`note` is added to the rules of every prompt."""
        self.client, self.model, self.params, self.note = client, model, params or {}, note
        self._prompt = (prompts_dir() / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")

    def versions(self) -> dict[str, str]:
        return {
            "extractor": self.name,
            "model": self.model,
            "prompt": PROMPT_VERSION,
            "schema": SCHEMAS,
        }

    def _system(self, prompt: str) -> str:
        return prompt.rstrip() + self.note if self.note else prompt

    def request(self, ir: dict[str, Any], doc_type: str) -> LLMRequest:
        schema = {k: v for k, v in extraction_schema(doc_type).items() if not k.startswith("$")}
        return LLMRequest(
            purpose="extract",
            model=self.model,
            system=self._system(self._prompt.replace("{doc_type}", doc_type)),
            user=render_document(ir),
            schema=schema,
            schema_version=f"{doc_type}.{SCHEMA_VERSIONS[doc_type]}",
            prompt_version=PROMPT_VERSION,
            params=self.params,
        )

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        data, calls = complete_validated(self.client, self.request(ir, doc_type))
        return Extraction(
            doc_type=doc_type,
            fields={
                k: Candidate(
                    f["value"], f["status"], tuple(Evidence(e["block_id"], e["quote"]) for e in f["evidence"])
                )
                for k, f in data["fields"].items()
            },
            line_items=data.get("line_items", []),
            info=usage(calls),
        )
