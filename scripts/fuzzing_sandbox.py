"""Fail-closed Linux process controls for the bounded Atheris pilot.

This is not a general-purpose sandbox: callers may fuzz only the statically
reviewed, pure targets in ``fuzzing_targets.py``. The child inherits a private
working copy, a stripped environment, no-network seccomp rules and resource
limits; corpus and artifacts live in the runner's temporary directory.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import resource
import signal
from collections.abc import Callable

CPU_GRACE_SECONDS = 5
ADDRESS_SPACE_LIMIT_BYTES = 768 * 1024 * 1024
FILE_SIZE_LIMIT_BYTES = 16 * 1024 * 1024
OPEN_FILE_LIMIT = 64

# Linux syscall numbers are deliberately explicit. Unknown architectures fail
# closed instead of silently running without network isolation.
_NETWORK_SYSCALLS = {
    "x86_64": (
        41,
        42,
        43,
        44,
        45,
        46,
        47,
        48,
        49,
        50,
        51,
        52,
        53,
        54,
        55,
        288,
        299,
        307,
        425,
        426,
        427,
    ),
    "aarch64": (
        198,
        199,
        200,
        201,
        202,
        203,
        204,
        205,
        206,
        207,
        208,
        209,
        210,
        211,
        212,
        242,
        243,
        269,
        425,
        426,
        427,
    ),
}


class _SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint),
    ]


class _SockFprog(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def install_network_filter() -> None:
    """Deny socket creation and all socket I/O in the child with seccomp."""
    if platform.system() != "Linux":
        raise RuntimeError("the Phase 8 process sandbox currently requires Linux")
    try:
        blocked_syscalls = _NETWORK_SYSCALLS[platform.machine()]
    except KeyError as exc:
        raise RuntimeError(f"unsupported Linux architecture: {platform.machine()}") from exc

    # BPF: load seccomp_data.nr; for each socket-related syscall return EPERM;
    # otherwise allow. A second host seccomp profile can only make this stricter.
    instructions = [_SockFilter(0x20, 0, 0, 0)]  # BPF_LD | BPF_W | BPF_ABS, nr offset 0
    instructions.extend(
        item
        for number in blocked_syscalls
        for item in (
            _SockFilter(0x15, 0, 1, number),  # BPF_JMP | BPF_JEQ | BPF_K
            _SockFilter(0x06, 0, 0, 0x00050000 | errno.EPERM),  # BPF_RET | ERRNO
        )
    )
    instructions.append(_SockFilter(0x06, 0, 0, 0x7FFF0000))  # BPF_RET | ALLOW
    program_array = (_SockFilter * len(instructions))(*instructions)
    program = _SockFprog(len(instructions), program_array)
    libc = ctypes.CDLL(None, use_errno=True)

    # PR_SET_NO_NEW_PRIVS is required before installing an unprivileged filter.
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), "PR_SET_NO_NEW_PRIVS")
    if libc.prctl(22, 2, ctypes.byref(program), 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), "PR_SET_SECCOMP")


def set_resource_limits(cpu_seconds: int) -> None:
    """Apply hard CPU, address-space, output-file and descriptor limits."""
    if os.name != "posix":
        raise RuntimeError("resource limits require a POSIX runner")
    if cpu_seconds < 1:
        raise ValueError("CPU limit must be positive")
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(
        resource.RLIMIT_AS,
        (ADDRESS_SPACE_LIMIT_BYTES, ADDRESS_SPACE_LIMIT_BYTES),
    )
    resource.setrlimit(
        resource.RLIMIT_FSIZE,
        (FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_BYTES),
    )
    resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILE_LIMIT, OPEN_FILE_LIMIT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)


def child_preexec(cpu_seconds: int) -> Callable[[], None]:
    """Build a pre-exec hook; the pilot launches only a single-threaded child."""

    def prepare() -> None:
        set_resource_limits(cpu_seconds)
        install_network_filter()
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    return prepare
