"""Gemini pre-labeler (google-genai SDK, JSON-schema structured output).

Needs GEMINI_API_KEY in the environment (.env). Model pinned by PP_PRELABEL_MODEL, default
`gemini-4-carbon` (Google's strongest model per ai.google.dev/gemini-api/docs/models, checked
2026-12-07). The exact `model_version` the API reports is stored with every label.
"""

from __future__ import annotations

import json
import os
import re
import time

from ppdata.prelabel.base import (
    PROMPT_VERSION,
    SYSTEM,
    LabelResult,
    QuotaExhausted,
    response_schema,
    user_prompt,
)

DEFAULT_MODEL = "gemini-4-carbon"
# Longest server-requested wait we sit out; anything longer (a daily limit) stops the run.
MAX_QUOTA_WAIT_S = 120.0


def retry_delay_s(err: Exception) -> float | None:
    """The wait a 429 asks for (RetryInfo `retryDelay`), if it states one."""
    m = re.search(r"retryDelay'?\"?:\s*'?\"?(\d+(?:\.\d+)?)s", str(err))
    return float(m.group(1)) if m else None


def quota_exhausted(err: Exception) -> str | None:
    """Why waiting will not help: a zero limit or a per-day quota (None if a short wait might)."""
    msg = str(err)
    if re.search(r"limit: 0\b", msg):
        return "this model has no quota on this key's tier (limit 0)"
    delay = retry_delay_s(err)
    if "PerDay" in msg and (delay is None or delay > MAX_QUOTA_WAIT_S):
        return "the daily quota is used up"
    if delay is not None and delay > MAX_QUOTA_WAIT_S:
        return f"the quota resets in {delay / 60:.0f} min"
    return None


class GeminiLabeler:
    name = "gemini"

    def __init__(self, model: str | None = None, api_key: str | None = None, max_retries: int = 4) -> None:
        from google import genai

        key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (add it to .env); the pre-labeler cannot run")
        self.model = model or os.environ.get("PP_PRELABEL_MODEL") or DEFAULT_MODEL
        self._client = genai.Client(api_key=key)
        self._retries = max_retries

    def label(self, pdf: bytes, mime: str, category_hint: str, page_texts: list[str]) -> LabelResult:
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM,
            temperature=0,
            response_mime_type="application/json",
            response_json_schema=response_schema(),
        )
        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_bytes(data=pdf, mime_type=mime),
                    types.Part.from_text(text=user_prompt(category_hint, page_texts)),
                ],
            )
        ]
        delay = 5.0
        for attempt in range(self._retries + 1):
            try:
                resp = self._client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
                break
            except errors.APIError as e:
                code = getattr(e, "code", None)
                if code == 429 and (why := quota_exhausted(e)):
                    raise QuotaExhausted(f"{self.model}: {why}") from e
                if code == 429 and attempt == self._retries:
                    # Some daily limits ask for a short wait; waiting did not help, so stop cleanly.
                    raise QuotaExhausted(f"{self.model}: still rate limited after {attempt} retries") from e
                if code not in (429, 500, 502, 503, 504) or attempt == self._retries:
                    raise
                time.sleep(max(delay, retry_delay_s(e) or 0.0) if code == 429 else delay)
                delay *= 2
        data = json.loads(resp.text or "{}")
        usage = resp.usage_metadata
        return LabelResult(
            labeler=self.name,
            model=self.model,
            model_version=resp.model_version,
            prompt_version=PROMPT_VERSION,
            doc_type=data.get("doc_type", "other"),
            fields=data.get("fields", []),
            line_items=data.get("line_items", []),
            usage={
                "prompt_tokens": getattr(usage, "prompt_token_count", None),
                "output_tokens": getattr(usage, "candidates_token_count", None),
                "thought_tokens": getattr(usage, "thoughts_token_count", None),
            },
        )
