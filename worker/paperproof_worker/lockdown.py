"""What code that reads hostile files may not do, even when a parser is exploited (edge case #5).

The container already has no internet, no capabilities and a read-only disk. This closes what is left
between the child that parses and its parent, which holds the database and storage credentials:

* `hide_secrets`: the child starts without them in its environment, and cannot read its parent's
  environment or memory through /proc.
* `forbid_network`: a seccomp filter. The child and the tools it starts can open no socket except
  local ones (AF_UNIX), so Postgres and object storage on the sandbox network are out of reach.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import struct
import sys
from typing import Any

_SECRET = re.compile(r"KEY|SECRET|PASSWORD|TOKEN|DATABASE_URL|CREDENTIAL", re.I)

_PR_SET_DUMPABLE, _PR_SET_SECCOMP, _PR_SET_NO_NEW_PRIVS = 4, 22, 38
_ALLOW, _DENY = 0x7FFF0000, 0x00050000 | 1  # SECCOMP_RET_ALLOW; SECCOMP_RET_ERRNO with EPERM
_AF_UNIX = 1
_X32 = 0x40000000
# audit architecture, socket, ptrace, process_vm_readv, process_vm_writev, pidfd_getfd, io_uring_setup
# (io_uring opens sockets without the socket call).
_CALLS = {
    "x86_64": (0xC000003E, 41, (101, 310, 311, 438, 425)),
    "aarch64": (0xC00000B7, 198, (117, 270, 271, 438, 425)),
}


def _prctl(*args: Any) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    padded = [a if not isinstance(a, int) else ctypes.c_ulong(a) for a in (*args, 0, 0, 0, 0)[:5]]
    if libc.prctl(*padded) != 0:
        e = ctypes.get_errno()
        raise OSError(e, f"prctl({args[0]}): {os.strerror(e)}")


def hide_secrets() -> None:
    """Call in the parent once the configuration is read, before the first child starts."""
    for name in [n for n in os.environ if _SECRET.search(n)]:
        del os.environ[name]
    if sys.platform == "linux":
        _prctl(_PR_SET_DUMPABLE, 0)


def _program(machine: str) -> bytes:
    """Classic BPF over struct seccomp_data: nr at 0, arch at 4, the low half of argument 0 at 16."""
    arch, socket_call, denied = _CALLS[machine]
    load, equal, at_least, ret = 0x20, 0x15, 0x35, 0x06

    def op(code: int, k: int, yes: int = 0, no: int = 0) -> bytes:
        return struct.pack("=HBBI", code, yes, no, k)

    out = [op(load, 4), op(equal, arch, 1, 0), op(ret, _DENY), op(load, 0)]
    out += [op(at_least, _X32, 0, 1), op(ret, _DENY)]  # a second table of calls on x86
    for nr in denied:
        out += [op(equal, nr, 0, 1), op(ret, _DENY)]
    out += [op(equal, socket_call, 0, 3), op(load, 16), op(equal, _AF_UNIX, 1, 0), op(ret, _DENY)]
    return b"".join([*out, op(ret, _ALLOW)])


def forbid_network() -> None:
    """Call in the child. Cannot be undone; tools started later inherit it. Raises if it cannot be set:
    a sandbox that is silently missing is worse than a worker that does not start."""
    if sys.platform != "linux":
        return
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine(), platform.machine())
    if machine not in _CALLS:
        raise RuntimeError(f"no seccomp filter for {machine}")
    code = _program(machine)
    buffer = ctypes.create_string_buffer(code, len(code))

    class Prog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    prog = Prog(len(code) // 8, ctypes.cast(buffer, ctypes.c_void_p))
    _prctl(_PR_SET_NO_NEW_PRIVS, 1)
    _prctl(_PR_SET_SECCOMP, 2, ctypes.byref(prog))
