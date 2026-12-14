"""Contracts with an LLM, section by section: one request per group of sections, then the same merge
as the rules (extract/contracts.py). Other document types are short and go in one request.

No model has been run with this yet (ADR-0023): it is tested with recorded answers only.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from paperproof_worker.extract.contracts import COMPARED, merge
from paperproof_worker.extract.llm_baseline import LLMBaseline, prompts_dir
from paperproof_worker.extract.structure import Part, split_parts
from paperproof_worker.extract.types import Candidate, Evidence, Extraction, field_names
from paperproof_worker.llm import LLMResponse, complete_validated, usage

PROMPT_VERSION = "extract_section.v1"
CHUNK_CHARS = 24_000  # about 6k tokens: room for many sections, short enough to read closely


def chunks(part: Part) -> list[list[dict[str, Any]]]:
    """Blocks of one part in groups that start at a section where possible."""
    out: list[list[dict[str, Any]]] = [[]]
    size = 0
    section: list[str] = []
    for b in part.blocks:
        n = len(b["text"])
        new_section = b["section_path"][:1] != section[:1]
        section = b["section_path"]
        if out[-1] and (size + n > CHUNK_CHARS or (new_section and size + n > CHUNK_CHARS // 2)):
            out.append([])
            size = 0
        out[-1].append(b)
        size += n
    return [c for c in out if c]


def join(read: list[dict[str, Candidate]]) -> dict[str, Candidate]:
    """Chunks of one part: the first answer counts. Two different short values need a person."""
    out: dict[str, Candidate] = {}
    for fields in read:
        for name, c in fields.items():
            if c.status == "not_found" or not c.value:
                continue
            old = out.get(name)
            if old is None:
                out[name] = c
            elif name in COMPARED and str(old.value).strip().lower() != str(c.value).strip().lower():
                out[name] = replace(old, status="ambiguous", evidence=(*old.evidence, *c.evidence))
            elif name not in COMPARED and name != "title":
                out[name] = replace(old, evidence=(*old.evidence, *c.evidence))
    return out


class LLMSections(LLMBaseline):
    name = "llm-sections"

    def versions(self) -> dict[str, str]:
        base = super().versions()
        return {**base, "prompt": f"{base['prompt']}, {PROMPT_VERSION}"}

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        if doc_type != "contract":
            return super().extract(ir, doc_type)
        prompt = (prompts_dir() / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
        parts = split_parts(ir)
        calls: list[LLMResponse] = []
        read: list[dict[str, Candidate]] = []
        for part in parts:
            answers = []
            for blocks in chunks(part):
                request = replace(
                    self.request({**ir, "blocks": blocks}, doc_type),
                    system=self._system(prompt.replace("{part}", part.kind)),
                    prompt_version=PROMPT_VERSION,
                )
                data, made = complete_validated(self.client, request)
                calls += made
                known = {b["block_id"] for b in blocks}
                answers.append({k: _candidate(f, known) for k, f in data["fields"].items()})
            read.append(join(answers))
        fields, structure = merge(parts, read, field_names(doc_type))
        return Extraction(doc_type, fields, info=usage(calls), structure=structure)


def _candidate(f: dict[str, Any], known: set[str]) -> Candidate:
    """A block id the model invented cannot be looked up later. Without evidence the value is flagged."""
    ev = tuple(Evidence(e["block_id"], e["quote"]) for e in f["evidence"] if e["block_id"] in known)
    return Candidate(f["value"], f["status"], ev)
