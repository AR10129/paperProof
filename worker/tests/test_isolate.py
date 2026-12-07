"""The subprocess sandbox: timeouts, memory limit and crashes become typed errors (edge case #5)."""

from __future__ import annotations

import os
import sys
import time

import pytest

from paperproof_worker.isolate import Isolated, IsolationCrash, IsolationTimeout

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS/forkserver are POSIX-only")


@pytest.fixture
def iso():
    i = Isolated(rlimit_as_mb=1024, max_tasks=50)
    yield i
    i.kill()


@posix_only
def test_returns_value(iso: Isolated) -> None:
    assert iso.run(abs, -3, timeout_s=30) == 3


@posix_only
def test_child_exceptions_propagate_unchanged(iso: Isolated) -> None:
    with pytest.raises(ValueError, match="invalid literal"):
        iso.run(int, "x", timeout_s=30)
    assert iso.run(abs, -1, timeout_s=30) == 1  # pool still usable


@posix_only
def test_timeout_kills_child_and_recovers(iso: Isolated) -> None:
    t0 = time.monotonic()
    with pytest.raises(IsolationTimeout):
        iso.run(time.sleep, 60, timeout_s=1)
    assert time.monotonic() - t0 < 10
    assert iso.run(abs, -2, timeout_s=30) == 2


@posix_only
def test_memory_limit_is_enforced(iso: Isolated) -> None:
    with pytest.raises(IsolationCrash):
        iso.run(bytearray, 4 * 1024**3, timeout_s=30)
    assert iso.run(abs, -4, timeout_s=30) == 4


@posix_only
def test_hard_crash_is_reported_and_recovers(iso: Isolated) -> None:
    with pytest.raises(IsolationCrash):
        iso.run(os._exit, 1, timeout_s=30)
    assert iso.run(abs, -5, timeout_s=30) == 5


def test_typed_errors_survive_the_process_boundary() -> None:
    import pickle

    from paperproof_worker.docproc.preflight import PreflightFail
    from paperproof_worker.docproc.tools import ToolError

    pf = pickle.loads(pickle.dumps(PreflightFail("failed_encrypted", "encrypted", "locked")))
    assert (pf.doc_status, pf.code, str(pf)) == ("failed_encrypted", "encrypted", "locked")
    te = pickle.loads(pickle.dumps(ToolError("tool_timeout", "slow")))
    assert (te.code, str(te)) == ("tool_timeout", "slow")


def _gone(pid: int) -> bool:
    """Dead or a zombie (the test container's PID 1 may not reap orphans)."""
    from pathlib import Path

    for _ in range(50):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return True
        if stat[stat.rfind(")") + 2] == "Z":
            return True
        time.sleep(0.1)
    return False


@posix_only
def test_tool_timeout_kills_grandchildren(tmp_path) -> None:
    from paperproof_worker.docproc.tools import ToolError, run

    pidfile = tmp_path / "pid"
    with pytest.raises(ToolError) as ei:
        run(["sh", "-c", f"sleep 300 & echo $! > {pidfile}; wait"], timeout_s=1)
    assert ei.value.code == "tool_timeout"
    assert _gone(int(pidfile.read_text()))


@posix_only
def test_isolated_kill_takes_tools_with_it(iso: Isolated, tmp_path) -> None:
    import subprocess

    pidfile = tmp_path / "pid"
    with pytest.raises(IsolationTimeout):
        iso.run(subprocess.run, ["sh", "-c", f"sleep 300 & echo $! > {pidfile}; wait"], timeout_s=2)
    assert _gone(int(pidfile.read_text()))


@posix_only
def test_unpicklable_child_error_is_reported(iso: Isolated) -> None:
    from paperproof_worker.isolate import ChildError

    with pytest.raises(ChildError, match="FzError"):
        iso.run(_raise_mupdf_error, timeout_s=30)
    assert iso.run(abs, -6, timeout_s=30) == 6


def _raise_mupdf_error() -> None:
    import pymupdf

    raise pymupdf.mupdf.FzErrorFormat("code=7: broken object")
