"""Gemini pre-labeler (google-genai SDK, JSON-schema structured output).

Needs GEMINI_API_KEY in the environment (.env). Model pinned by PP_PRELABEL_MODEL, default
`gemini-4-carbon` (Google's strongest model per ai.google.dev/gemini-api/docs/models, checked
2026-12-07). The exact `model_version` the API reports is stored with every label.
"""

from __future__ import annotations

import json
import os
import time

from ppdata.prelabel.base import PROMPT_VERSION, SYSTEM, LabelResult, response_schema, user_prompt

DEFAULT_MODEL = "gemini-4-carbon"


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
                retryable = getattr(e, "code", None) in (429, 500, 502, 503, 504)
                if not retryable or attempt == self._retries:
                    raise
                time.sleep(delay)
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
