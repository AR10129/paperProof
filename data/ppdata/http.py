"""Polite HTTP client shared by downloaders and scrapers (spec §5.3 scraping rules, ADR-0020).

- Honest, generic User-Agent (says it is an automated research fetcher; names no person or
  project). Contact details only if the operator sets PP_SCRAPER_CONTACT.
- robots.txt checked per host (a missing/4xx robots.txt allows everything; 5xx or unreachable
  disallows everything, per RFC 9309).
- Minimum interval between requests per host (default 1 s).
- GET responses cached on disk keyed by URL hash, so re-runs and resumed crawls are free.
- Retries with exponential backoff on 429/5xx/transport errors, honouring Retry-After.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from ppdata import __version__, paths
from ppdata.robots import Robots

UA_TOKEN = "research-doc-fetcher"  # noqa: S105 - a User-Agent token, not a secret
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
DISALLOW_ALL = Robots.parse("User-agent: *\nDisallow: /\n")  # robots.txt unreachable (RFC 9309 §2.3.1.4)


class FetchError(Exception):
    pass


class RobotsDisallowed(FetchError):
    pass


def user_agent() -> str:
    contact = os.environ.get("PP_SCRAPER_CONTACT", "").strip()
    extra = f"; {contact}" if contact else ""
    return f"{UA_TOKEN}/{__version__} (automated; document-AI evaluation dataset{extra})"


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("Retry-After")
    if not v:
        return None
    if v.isdigit():
        return float(v)
    try:
        dt = email.utils.parsedate_to_datetime(v)
    except (TypeError, ValueError):
        return None
    return max(0.0, (dt - datetime.now(UTC)).total_seconds())


@dataclass
class CachedResponse:
    url: str
    status: int
    headers: dict[str, str]
    body_path: Path
    fetched_at: str
    from_cache: bool

    def bytes(self) -> bytes:
        return self.body_path.read_bytes()

    def json(self) -> Any:
        return json.loads(self.body_path.read_bytes())

    def text(self) -> str:
        return self.body_path.read_text(encoding="utf-8", errors="replace")


@dataclass
class PoliteClient:
    min_interval: float = 1.0
    per_host_interval: dict[str, float] = field(default_factory=dict)
    cache_root: Path = field(default_factory=lambda: paths.cache_dir() / "http")
    max_retries: int = 5
    respect_robots: bool = True
    timeout: float = 60.0
    sleep: Callable[[float], None] = time.sleep
    transport: httpx.BaseTransport | None = None

    def __post_init__(self) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": user_agent()},
            timeout=self.timeout,
            follow_redirects=True,
            transport=self.transport,
        )
        self._last: dict[str, float] = {}
        self._robots: dict[str, Robots | None] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- internals -------------------------------------------------------------
    def _throttle(self, host: str) -> None:
        gap = self.per_host_interval.get(host, self.min_interval)
        wait = self._last.get(host, 0.0) + gap - time.monotonic()
        if wait > 0:
            self.sleep(wait)
        self._last[host] = time.monotonic()

    def _allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            rules = self._fetch_robots(origin, parts.netloc)
            self._robots[origin] = rules
            delay = rules.crawl_delay(UA_TOKEN) if rules else None
            if delay and delay > self.per_host_interval.get(parts.netloc, self.min_interval):
                self.per_host_interval[parts.netloc] = delay
        rules = self._robots[origin]
        return rules is None or rules.allowed(UA_TOKEN, url)

    def _fetch_robots(self, origin: str, host: str) -> Robots | None:
        """RFC 9309 §2.3.1: 2xx -> its rules; 4xx -> no rules (allow all); 5xx/429 or unreachable
        after retries -> complete disallow for this run."""
        delay = 2.0
        for attempt in range(3):
            if attempt:
                self.sleep(delay)
                delay *= 2
            try:
                self._throttle(host)
                r = self._client.get(f"{origin}/robots.txt")
            except httpx.HTTPError:
                continue
            if 200 <= r.status_code < 300:
                return Robots.parse(r.text)
            if 400 <= r.status_code < 500 and r.status_code != 429:
                return None
        return DISALLOW_ALL

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        h = hashlib.sha256(url.encode()).hexdigest()
        d = self.cache_root / h[:2]
        return d / f"{h}.body", d / f"{h}.meta.json"

    # --- public ----------------------------------------------------------------
    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        use_cache: bool = True,
        dest: Path | None = None,
    ) -> CachedResponse:
        """GET with throttle/retry/cache. Non-2xx after retries raises FetchError.

        With `dest`, the body is streamed into that file instead of the cache (large downloads).
        """
        full = str(httpx.URL(url, params=params)) if params else url
        body_path, meta_path = self._cache_paths(full)
        if dest is None and use_cache and meta_path.exists() and body_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return CachedResponse(full, meta["status"], meta["headers"], body_path, meta["fetched_at"], True)
        if not self._allowed(full):
            raise RobotsDisallowed(f"robots.txt disallows {full}")
        host = urlsplit(full).netloc
        target = dest or body_path
        target.parent.mkdir(parents=True, exist_ok=True)
        delay = 2.0
        last_err: str = ""
        for _attempt in range(self.max_retries + 1):
            self._throttle(host)
            try:
                with self._client.stream("GET", full) as resp:
                    if resp.status_code in RETRY_STATUS:
                        last_err = f"HTTP {resp.status_code}"
                        self.sleep(_retry_after(resp) or delay)
                        delay = min(delay * 2, 120)
                        continue
                    if resp.status_code >= 400:
                        raise FetchError(f"HTTP {resp.status_code} for {full}")
                    part = target.with_name(target.name + ".part")
                    with part.open("wb") as f:
                        for chunk in resp.iter_bytes(1 << 16):
                            f.write(chunk)
                    part.replace(target)
                    headers = {
                        k.lower(): v
                        for k, v in resp.headers.items()
                        if k.lower() in {"content-type", "content-length", "last-modified", "etag"}
                    }
                    fetched = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if dest is None:
                        meta_path.write_text(
                            json.dumps(
                                {
                                    "url": full,
                                    "status": resp.status_code,
                                    "headers": headers,
                                    "fetched_at": fetched,
                                }
                            ),
                            encoding="utf-8",
                        )
                    return CachedResponse(full, resp.status_code, headers, target, fetched, False)
            except httpx.TransportError as e:
                last_err = f"{type(e).__name__}: {e}"
                self.sleep(delay)
                delay = min(delay * 2, 120)
        raise FetchError(f"giving up on {full}: {last_err}")


def free_bytes(path: Path) -> int:
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free
