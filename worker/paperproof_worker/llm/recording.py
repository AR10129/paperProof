"""Record and replay responses by request hash.

With an inner client: answer from disk, else call it and save the answer. Without one: replay
only, so an eval can never spend money or depend on a network by accident. `requests_jsonl`
writes the missing requests to a file that can be run elsewhere (for example on a rented or
free GPU); `import_responses` brings the answers back.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from paperproof_worker.llm.base import LLMClient, LLMRequest, LLMResponse, MissingRecording


class RecordingClient:
    def __init__(self, directory: Path, inner: LLMClient | None = None):
        self.dir = directory
        self.inner = inner
        self.provider = inner.provider if inner else "replay"

    def _path(self, h: str) -> Path:
        return self.dir / h[:2] / f"{h}.json"

    def has(self, req: LLMRequest) -> bool:
        return self._path(req.hash()).exists()

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        h = req.hash()
        p = self._path(h)
        if retry and self.inner is not None:
            p.unlink(missing_ok=True)  # if this call fails, the rejected answer must not stay
        if p.exists():
            rec = json.loads(p.read_text(encoding="utf-8"))
            return replace(LLMResponse(**rec["response"]), replayed=True)
        if self.inner is None:
            raise MissingRecording(h)
        resp = self.inner.complete(req, retry)
        self.save(h, resp, {"model": req.model, "prompt_version": req.prompt_version})
        return resp

    def save(self, h: str, resp: LLMResponse, info: dict[str, Any]) -> None:
        p = self._path(h)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({**info, "response": asdict(resp)}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)


def requests_jsonl(requests: Iterable[LLMRequest]) -> str:
    """One OpenAI-style chat request per line; custom_id is the request hash."""
    from paperproof_worker.llm.openai_compat import chat_body

    return "".join(
        json.dumps({"custom_id": r.hash(), "body": chat_body(r)}, ensure_ascii=False) + "\n" for r in requests
    )


def import_responses(client: RecordingClient, lines: Iterable[str]) -> int:
    """Lines of {"custom_id": <hash>, "body": <chat completion>}. Returns how many were saved."""
    from paperproof_worker.llm.openai_compat import parse_chat

    n = 0
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        h = str(row["custom_id"])
        if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
            raise ValueError(f"custom_id is not a request hash: {h[:80]!r}")
        client.save(h, parse_chat(row["body"], int(row.get("latency_ms", 0))), {"imported": True})
        n += 1
    return n
