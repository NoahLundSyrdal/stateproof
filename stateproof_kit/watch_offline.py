"""Linux child launcher. Require a kernel filter before executing the test worker."""

import ctypes
import errno
import os
import sys


def _restrict():
    lib = ctypes.CDLL("libseccomp.so.2")
    ptr = ctypes.c_void_p
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ptr
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ptr, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ptr]
    lib.seccomp_release.argtypes = [ptr]
    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError
    try:
        # Keep socketpair available for local event loops. The launcher inherits
        # no open network sockets. Deny socket creation and outbound connections.
        for name in (b"socket", b"connect", b"io_uring_setup"):
            number = lib.seccomp_syscall_resolve_name(name)
            if number < 0 or lib.seccomp_rule_add(
                ctx, 0x50000 | errno.EPERM, number, 0
            ):
                raise RuntimeError
        if lib.seccomp_load(ctx):
            raise RuntimeError
    finally:
        lib.seccomp_release(ctx)


if __name__ == "__main__":
    try:
        _restrict()
    except (RuntimeError, OSError, AttributeError):
        raise SystemExit(
            "Offline network restrictions unavailable. Install libseccomp2."
        )
    os.execvp(sys.argv[1], sys.argv[1:])
