"""Run untrusted-document work in a child process with resource limits.

PIPELINE_CONTRACTS: parsing runs in a subprocess with RLIMIT_AS and a timeout.
The child only sees files in a scratch dir (no S3, no DB, no sockets: lockdown.py); the parent moves bytes.
One long-lived child keeps parser models warm; it is recycled after
`max_tasks` jobs, and killed and replaced on timeout or crash.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import pickle
import signal
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from concurrent.futures.process import BrokenProcessPool
from typing import Any, TypeVar

from paperproof_worker.lockdown import forbid_network

log = logging.getLogger("paperproof.isolate")

T = TypeVar("T")


class IsolationTimeout(Exception):
    pass


class IsolationCrash(Exception):
    """The child died (OOM kill, segfault, rlimit) instead of returning or raising."""


class ChildError(RuntimeError):
    """An exception from the child that could not be pickled (e.g. MuPDF's SWIG
    errors), re-raised with its type name and message so the parent sees the cause."""


def _trampoline[R](fn: Callable[..., R], *args: Any) -> R:
    try:
        return fn(*args)
    except Exception as e:
        try:
            pickle.loads(pickle.dumps(e))  # noqa: S301 - round-trips our own exception object
        except Exception:
            raise ChildError(f"{type(e).__name__}: {e}"[:1000]) from None
        raise


def _child_init(rlimit_as_bytes: int) -> None:
    if sys.platform != "win32":
        # Own process group: kill() then takes the tools this child started
        # (LibreOffice, Tesseract) with it instead of orphaning them.
        os.setsid()
    if rlimit_as_bytes > 0 and sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (rlimit_as_bytes, rlimit_as_bytes))
    forbid_network()
    # Native libs (Tesseract, torch) must not oversubscribe the container's CPUs.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")


class Isolated:
    def __init__(self, rlimit_as_mb: int = 6144, max_tasks: int = 50):
        self.rlimit_as = rlimit_as_mb * 1024 * 1024
        self.max_tasks = max_tasks
        self._pool: ProcessPoolExecutor | None = None

    def _get(self) -> ProcessPoolExecutor:
        if self._pool is None:
            method = "forkserver" if sys.platform != "win32" else "spawn"
            self._pool = ProcessPoolExecutor(
                max_workers=1,
                mp_context=mp.get_context(method),
                initializer=_child_init,
                initargs=(self.rlimit_as,),
                max_tasks_per_child=self.max_tasks,
            )
        return self._pool

    def kill(self) -> None:
        pool, self._pool = self._pool, None
        if pool is None:
            return
        procs = list(getattr(pool, "_processes", {}).values())
        for p in procs:
            if not p.is_alive():
                continue
            if sys.platform != "win32" and p.pid:
                try:
                    os.killpg(p.pid, signal.SIGKILL)  # the child is its group's leader
                    continue
                except (ProcessLookupError, PermissionError):
                    pass
            p.kill()
        pool.shutdown(wait=False, cancel_futures=True)

    def run(self, fn: Callable[..., T], *args: Any, timeout_s: float) -> T:
        fut = self._get().submit(_trampoline, fn, *args)
        try:
            return fut.result(timeout=timeout_s)
        except FutureTimeout as e:
            log.warning("isolated task timed out; killing child", extra={"fields": {"timeout_s": timeout_s}})
            self.kill()
            raise IsolationTimeout(f"timed out after {timeout_s:.0f}s") from e
        except BrokenProcessPool as e:
            self.kill()
            raise IsolationCrash("worker subprocess died (memory limit, crash or kill)") from e
        except MemoryError as e:
            self.kill()
            raise IsolationCrash("memory limit exceeded in worker subprocess") from e
