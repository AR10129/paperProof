"""A parser that was taken over finds no credentials and no network (edge case #5)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys

import pytest

from paperproof_worker import lockdown
from paperproof_worker.isolate import Isolated

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="seccomp and /proc are Linux-only")


def _attack(parent: int, port: int) -> dict[str, str]:
    """Runs in the child: what an exploit would try first."""

    def attempt(fn) -> str:
        try:
            return f"worked: {fn()!r}"
        except OSError as e:
            return type(e).__name__

    def connect(family: int, kind: int, address: object) -> str:
        with socket.socket(family, kind) as s:
            s.connect(address)
            return "connected"

    def read_env(pid: int) -> str:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return "SENTINEL" if b"SENTINEL" in f.read() else "clean"

    tool = subprocess.run(
        [sys.executable, "-c", f"import socket; socket.create_connection(('127.0.0.1', {port}), 5)"],
        capture_output=True,
    )
    a, b = socket.socketpair()
    a.close()
    b.close()
    return {
        "own environment": os.environ.get("PP_DATABASE_URL", "clean"),
        "own /proc": attempt(lambda: read_env(os.getpid())),
        "server /proc": attempt(lambda: read_env(os.getppid())),
        "parent /proc": attempt(lambda: read_env(parent)),
        "parent memory": attempt(lambda: open(f"/proc/{parent}/mem", "rb").close()),
        "tcp": attempt(lambda: connect(socket.AF_INET, socket.SOCK_STREAM, ("127.0.0.1", port))),
        "tcp6": attempt(lambda: connect(socket.AF_INET6, socket.SOCK_STREAM, ("::1", port))),
        "udp": attempt(lambda: connect(socket.AF_INET, socket.SOCK_DGRAM, ("127.0.0.1", port))),
        "a tool": "worked" if tool.returncode == 0 else tool.stderr.decode().strip().splitlines()[-1],
    }


def _parent_and_child() -> dict[str, str]:
    """The worker's side, in a process of its own: hide_secrets cannot be undone."""
    lockdown.hide_secrets()
    with socket.create_server(("127.0.0.1", 0)) as s:
        iso = Isolated(rlimit_as_mb=1024)
        try:
            return iso.run(_attack, os.getpid(), s.getsockname()[1], timeout_s=60)
        finally:
            iso.kill()


def test_a_hijacked_child_gets_nothing() -> None:
    env = {**os.environ, "PP_DATABASE_URL": "postgresql://u:SENTINEL@db/x", "PP_S3_SECRET_KEY": "SENTINEL"}
    code = "import json; from tests.test_lockdown import _parent_and_child as f; print(json.dumps(f()))"
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    import json

    got = json.loads(r.stdout.splitlines()[-1])
    if os.getuid() == 0:  # root may read every /proc; the worker never runs as root
        got["parent /proc"] = got["parent memory"] = "PermissionError"
    assert got == {
        "own environment": "clean",
        "own /proc": "worked: 'clean'",
        "server /proc": "worked: 'clean'",
        "parent /proc": "PermissionError",
        "parent memory": "PermissionError",
        "tcp": "PermissionError",
        "tcp6": "PermissionError",
        "udp": "PermissionError",
        "a tool": "PermissionError: [Errno 1] Operation not permitted",
    }
