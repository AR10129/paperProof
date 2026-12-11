from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from ppdata import paths, splits
from ppdata.http import FetchError, PoliteClient, RobotsDisallowed
from ppdata.robots import Robots

ZENODO = """User-agent: *
Disallow: /search
Disallow: /api
Disallow: /records/*/preview
Allow: /api/records/*/files
Disallow: /api/records/*/files-archive
Crawl-delay: 10
"""


def test_robots_longest_match_and_wildcards() -> None:
    r = Robots.parse(ZENODO)
    ua = "research-doc-fetcher"
    assert r.allowed(ua, "https://zenodo.org/api/records/1/files/x.zip/content")
    assert not r.allowed(ua, "https://zenodo.org/api/records/1/files-archive")
    assert not r.allowed(ua, "https://zenodo.org/api/other")
    assert r.allowed(ua, "https://zenodo.org/records/1/files/x.zip?download=1")
    assert not r.allowed(ua, "https://zenodo.org/records/1/preview")
    assert r.crawl_delay(ua) == 10
    end = Robots.parse("User-agent: *\nDisallow: /*.pdf$\n")
    assert not end.allowed(ua, "https://x/a.pdf") and end.allowed(ua, "https://x/a.pdf?x=1")
    specific = Robots.parse("User-agent: *\nDisallow: /\n\nUser-agent: research-doc-fetcher\nAllow: /\n")
    assert specific.allowed(ua, "https://x/anything")


class Server:
    def __init__(self) -> None:
        self.hits: list[str] = []
        self.fail_first: dict[str, int] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.hits.append(path)
        assert "research-doc-fetcher" in req.headers["user-agent"]
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if self.fail_first.get(path, 0) > 0:
            self.fail_first[path] -= 1
            return httpx.Response(429, headers={"Retry-After": "3"})
        if path == "/missing":
            return httpx.Response(404)
        return httpx.Response(200, json={"path": path, "q": dict(req.url.params)})


@pytest.fixture
def client(tmp_path: Path) -> tuple[PoliteClient, Server, list[float]]:
    srv, sleeps = Server(), []
    c = PoliteClient(cache_root=tmp_path / "cache", transport=httpx.MockTransport(srv), sleep=sleeps.append)
    return c, srv, sleeps


def test_cache_retry_robots(client: tuple[PoliteClient, Server, list[float]]) -> None:
    c, srv, sleeps = client
    srv.fail_first["/a"] = 2
    r = c.get("https://h/a", params={"x": "1"})
    assert r.json() == {"path": "/a", "q": {"x": "1"}} and not r.from_cache
    assert sleeps.count(3.0) == 2  # Retry-After honoured twice
    again = c.get("https://h/a", params={"x": "1"})
    assert again.from_cache and srv.hits.count("/a") == 3
    with pytest.raises(RobotsDisallowed):
        c.get("https://h/private/x")
    with pytest.raises(FetchError):
        c.get("https://h/missing")
    assert srv.hits.count("/robots.txt") == 1


def test_throttle_waits_between_requests(client: tuple[PoliteClient, Server, list[float]]) -> None:
    c, _, sleeps = client
    c.get("https://h/1")
    c.get("https://h/2")
    assert any(0.5 < s <= 1.0 for s in sleeps)


def test_dest_download(client: tuple[PoliteClient, Server, list[float]], tmp_path: Path) -> None:
    c, _, _ = client
    out = tmp_path / "f" / "x.json"
    c.get("https://h/file", dest=out)
    assert out.exists() and not list(out.parent.glob("*.part"))


@pytest.mark.parametrize(("status", "allowed"), [(404, True), (503, False)])
def test_robots_status_handling(tmp_path: Path, status: int, allowed: bool) -> None:
    def srv(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(status)
        return httpx.Response(200, text="ok")

    c = PoliteClient(cache_root=tmp_path, transport=httpx.MockTransport(srv), sleep=lambda s: None)
    if allowed:
        assert c.get("https://h/x").text() == "ok"
    else:
        with pytest.raises(RobotsDisallowed):
            c.get("https://h/x")


def test_robots_unreachable_disallows(tmp_path: Path) -> None:
    def srv(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    c = PoliteClient(cache_root=tmp_path, transport=httpx.MockTransport(srv), sleep=lambda s: None)
    with pytest.raises(RobotsDisallowed):
        c.get("https://h/x")


def test_splits_base_manifest_refuses_unknown_base() -> None:
    from ppdata.cli import base_manifest

    rel = splits.manifest_path().relative_to(paths.repo_root()).as_posix()
    with pytest.raises(RuntimeError, match="cannot resolve base revision"):
        base_manifest("0" * 40, rel)  # a push event's "before" for a new branch
    with pytest.raises(RuntimeError, match="cannot resolve base revision"):
        base_manifest("no-such-ref-xyz", rel)
    # A path that never existed at a real commit is the only empty case.
    assert base_manifest("HEAD", "data/no/such/manifest.json") == {"docs": {}}
