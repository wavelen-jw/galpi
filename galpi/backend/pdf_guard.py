"""Apply a Linux socket policy only in the isolated Poppler or SVG renderer, before exec."""
import ctypes
import errno
import os
import sys


def restrict_network():
    # libseccomp sets no_new_privs on filter installation by default.
    lib = ctypes.CDLL("libseccomp.so.2")
    ptr, u32, integer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
    lib.seccomp_init.argtypes = [u32]
    lib.seccomp_init.restype = ptr
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ptr, u32, integer, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ptr]
    lib.seccomp_release.argtypes = [ptr]
    lib.seccomp_release.restype = None
    allow = 0x7fff0000  # SCMP_ACT_ALLOW
    deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO
    context = lib.seccomp_init(allow)
    if not context:
        raise OSError("pdf_filter_init")
    try:
        for name in (b"socket", b"connect", b"io_uring_setup"):
            number = lib.seccomp_syscall_resolve_name(name)
            if number == -1 or lib.seccomp_rule_add(context, deny, number, 0):
                raise OSError("pdf_filter_rule")
        if lib.seccomp_load(context):
            raise OSError("pdf_filter_load")
    finally:
        lib.seccomp_release(context)


if __name__ == "__main__":
    # The parent supplies fixed tool paths and flags. Document data is never a command.
    if sys.argv[1] not in ("/usr/bin/prlimit", "/bin/prlimit"):
        sys.exit(1)
    restrict_network()
    os.execv(sys.argv[1], sys.argv[1:])
