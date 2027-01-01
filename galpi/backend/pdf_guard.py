"""Apply a Linux socket and filesystem policy only in the isolated Poppler or SVG renderer, before exec."""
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


def restrict_files():
    """After no_new_privs, permit runtime reads only. Documents travel over inherited FDs."""
    seccomp = ctypes.CDLL("libseccomp.so.2")
    libc = ctypes.CDLL(None, use_errno=True)

    def call(name, *args):
        number = seccomp.seccomp_syscall_resolve_name(name)
        if number < 0:
            raise OSError("landlock_unavailable")
        result = libc.syscall(number, *args)
        if result < 0:
            raise OSError(ctypes.get_errno(), "landlock")
        return result

    class PathRule(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("access", ctypes.c_uint64), ("parent_fd", ctypes.c_int)]

    create = b"landlock_create_ruleset"
    if call(create, None, 0, 1) < 3:
        raise OSError("landlock_truncate_required")
    # ABI 3 covers all filesystem rights through TRUNCATE (bit 14).
    handled = ctypes.c_uint64((1 << 15) - 1)
    rules = call(create, ctypes.byref(handled), ctypes.sizeof(handled), 0)
    read_file, read_dir, execute = 4, 8, 1
    try:
        for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share",
                     "/etc/fonts", "/var/cache/fontconfig", "/etc/ld.so.cache", "/dev/null"):
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue
            try:
                access = read_file
                if os.path.isdir(path):
                    access |= read_dir
                if path in ("/usr/bin", "/usr/lib", "/usr/lib64"):
                    access |= execute
                rule = PathRule(access, fd)
                call(b"landlock_add_rule", rules, 1, ctypes.byref(rule), 0)
            finally:
                os.close(fd)
        call(b"landlock_restrict_self", rules, 0)
    finally:
        os.close(rules)


if __name__ == "__main__":
    # The parent supplies fixed tool paths and flags. Document data is never a command.
    if sys.argv[1] not in ("/usr/bin/prlimit", "/bin/prlimit"):
        sys.exit(1)
    restrict_network()
    restrict_files()
    os.execv(sys.argv[1], sys.argv[1:])
