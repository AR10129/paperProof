"""robots.txt per RFC 9309: longest matching rule wins, Allow wins ties, `*` and `$` wildcards.

(urllib.robotparser uses first-match and ignores wildcards, which gets e.g. Zenodo's
`Disallow: /api` + `Allow: /api/records/*/files` wrong.) Also exposes Crawl-delay.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, pattern)
    crawl_delay: float | None = None


def _pattern_regex(p: str) -> re.Pattern[str]:
    anchored = p.endswith("$")
    body = re.escape(p[:-1] if anchored else p).replace(r"\*", ".*")
    return re.compile(body + ("$" if anchored else ""))


@dataclass
class Robots:
    groups: list[_Group]

    @classmethod
    def parse(cls, text: str) -> Robots:
        groups: list[_Group] = []
        cur: _Group | None = None
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, val = (s.strip() for s in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if cur is None or not last_was_agent:
                    cur = _Group()
                    groups.append(cur)
                cur.agents.append(val.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if cur is None:
                continue
            if key in ("allow", "disallow") and val:
                cur.rules.append((key == "allow", val))
            elif key == "crawl-delay":
                with contextlib.suppress(ValueError):
                    cur.crawl_delay = float(val)
        return cls(groups)

    def _group_for(self, ua_token: str) -> _Group | None:
        token = ua_token.lower()
        specific = [g for g in self.groups if any(a != "*" and a in token for a in g.agents)]
        if specific:
            merged = _Group(
                rules=[r for g in specific for r in g.rules],
                crawl_delay=next((g.crawl_delay for g in specific if g.crawl_delay), None),
            )
            return merged
        star = [g for g in self.groups if "*" in g.agents]
        if not star:
            return None
        return _Group(
            rules=[r for g in star for r in g.rules],
            crawl_delay=next((g.crawl_delay for g in star if g.crawl_delay), None),
        )

    def allowed(self, ua_token: str, url: str) -> bool:
        g = self._group_for(ua_token)
        if g is None:
            return True
        parts = urlsplit(url)
        path = unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: tuple[int, bool] | None = None
        for allow, pat in g.rules:
            if _pattern_regex(pat).match(path):
                key = (len(pat), allow)
                if best is None or key > best:
                    best = key
        return True if best is None else best[1]

    def crawl_delay(self, ua_token: str) -> float | None:
        g = self._group_for(ua_token)
        return g.crawl_delay if g else None
