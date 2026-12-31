"""Native Linux syscall restrictions for disposable, trusted document workers.

libseccomp generates and loads the kernel filter. This is NOT filesystem ACL
isolation or a hostile-document sandbox. No changes to parent/host settings.
"""
import ctypes as c
import errno
import sys

# libseccomp public ABI, include/seccomp.h.in at v2.6.0.
ALLOW = 0x7FFF0000
KILL_PROCESS = 0x80000000
BADARCH, NNP, TSYNC = 2, 3, 4
MASKED_EQ = 7
CLONE_THREAD = 0x00010000
X86_64 = 0xC000003E
AARCH64 = 0xC00000B7
DENY = (
    "socket", "socketpair", "connect", "bind", "listen", "accept", "accept4",
    "sendto", "sendmsg", "sendmmsg", "recvfrom", "recvmsg", "recvmmsg",
    "shutdown", "getsockname", "getpeername", "getsockopt", "setsockopt",
    "io_uring_setup", "io_uring_enter", "io_uring_register",
    "execve", "execveat", "unshare", "setns",
    "ptrace", "process_vm_readv", "process_vm_writev", "pidfd_getfd",
)


class Comparison(c.Structure):
    _fields_ = [("arg", c.c_uint), ("op", c.c_int),
                ("datum_a", c.c_uint64), ("datum_b", c.c_uint64)]


class Version(c.Structure):
    _fields_ = [("major", c.c_uint), ("minor", c.c_uint), ("micro", c.c_uint)]


def _ok(result):
    if result != 0:
        raise RuntimeError("native worker syscall policy unavailable")


def _load():
    library = c.CDLL("libseccomp.so.2", use_errno=True)
    signatures = {
        "seccomp_version": ([], c.POINTER(Version)),
        "seccomp_api_get": ([], c.c_uint),
        "seccomp_arch_native": ([], c.c_uint32),
        "seccomp_init": ([c.c_uint32], c.c_void_p),
        "seccomp_release": ([c.c_void_p], None),
        "seccomp_attr_set": ([c.c_void_p,c.c_int,c.c_uint32], c.c_int),
        "seccomp_syscall_resolve_name": ([c.c_char_p], c.c_int),
        "seccomp_rule_add_array": ([c.c_void_p,c.c_uint32,c.c_int,c.c_uint,
                                    c.POINTER(Comparison)], c.c_int),
        "seccomp_load": ([c.c_void_p], c.c_int),
    }
    for function,(args,result) in signatures.items():
        f = getattr(library,function)
        f.argtypes, f.restype = args,result
    return library


def apply_linux_policy():
    """Require an actual filter before document bytes are consumed.

    x86-64 and AArch64 use flags at clone argument 0. clone3's pointer
    argument cannot be inspected by seccomp; ENOSYS permits the libc
    pthread_create fallback to clone. Ordinary non-thread clone is denied
    by EPERM. No pre-existing sockets are passed by the parent.
    """
    if not sys.platform.startswith("linux") or sys.maxsize <= 2**32:
        raise RuntimeError("native worker syscall policy requires 64-bit Linux")
    lib = _load()
    version = lib.seccomp_version().contents
    api, arch = lib.seccomp_api_get(), lib.seccomp_arch_native()
    if version.major != 2 or api < 3 or arch not in (X86_64,AARCH64):
        raise RuntimeError("unsupported native worker syscall policy")
    context = lib.seccomp_init(ALLOW)
    if not context:
        raise RuntimeError("native worker syscall policy initialization failed")
    try:
        _ok(lib.seccomp_attr_set(context,BADARCH,KILL_PROCESS))
        _ok(lib.seccomp_attr_set(context,NNP,1))
        _ok(lib.seccomp_attr_set(context,TSYNC,1))

        def rule(name,error=errno.EPERM,comparison=None):
            number = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number < 0:
                raise RuntimeError("required native worker syscall not resolved")
            action = 0x00050000 | error
            _ok(lib.seccomp_rule_add_array(context,action,number,
                    int(comparison is not None),c.byref(comparison) if comparison is not None else None))

        for name in DENY:
            rule(name)
        if arch == X86_64:
            rule("fork")
            rule("vfork")
        # AArch64 has no fork/vfork syscalls; libc uses clone.
        rule("clone",comparison=Comparison(0,MASKED_EQ,CLONE_THREAD,0))
        rule("clone3",errno.ENOSYS)
        _ok(lib.seccomp_load(context))
    finally:
        lib.seccomp_release(context)
    libc = c.CDLL(None,use_errno=True)
    libc.prctl.argtypes = [c.c_int,c.c_ulong,c.c_ulong,c.c_ulong,c.c_ulong]
    libc.prctl.restype = c.c_int
    if libc.prctl(39,0,0,0,0) != 1 or libc.prctl(21,0,0,0,0) != 2:
        raise RuntimeError("native worker syscall state unverified")
    return {"library":f"{version.major}.{version.minor}.{version.micro}", "api":api,
            "architecture":"x86_64" if arch == X86_64 else "aarch64",
            "filter_loaded":True,"no_new_privileges":True,"os_isolation_verified":False}
