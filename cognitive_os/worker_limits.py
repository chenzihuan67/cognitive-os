"""Native per-document worker process limits; not a filesystem sandbox.

Only invoke inside the disposable parser worker, before consuming document bytes.
The Windows Job handle intentionally stays open until process exit.
"""
import sys

MEMORY_BYTES = 512 * 1024 * 1024
# Separate opt-in ONNX recognizer profile, never general parser default.
RECOGNIZER_MEMORY_BYTES = 768 * 1024 * 1024
CPU_SECONDS = 10
_JOB_HANDLE = None


def apply_windows_job(*, memory_bytes=MEMORY_BYTES, cpu_seconds=CPU_SECONDS, profile="standard"):
    """Create an unnamed job, limit this process, and verify actual assignment.

    A parser may not start other processes. Refuse to process the payload if
    the host's existing job policy cannot accommodate a nested job.
    """
    global _JOB_HANDLE
    if sys.platform != "win32":
        raise RuntimeError("Windows job requires Windows")
    if _JOB_HANDLE is not None:
        raise RuntimeError("job already assigned")
    if profile not in ("standard","independent-ocr"):
        raise ValueError("invalid worker profile")
    maximum=RECOGNIZER_MEMORY_BYTES if profile=="independent-ocr" else MEMORY_BYTES
    if (type(memory_bytes) is not int or not 128*1024*1024 <= memory_bytes <= maximum
            or type(cpu_seconds) is not int or not 1 <= cpu_seconds <= CPU_SECONDS):
        raise ValueError("invalid worker resource bounds")

    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [("PerProcessUserTimeLimit",c.c_longlong),("PerJobUserTimeLimit",c.c_longlong),
                    ("LimitFlags",w.DWORD),("MinimumWorkingSetSize",c.c_size_t),
                    ("MaximumWorkingSetSize",c.c_size_t),("ActiveProcessLimit",w.DWORD),
                    ("Affinity",c.c_size_t),("PriorityClass",w.DWORD),("SchedulingClass",w.DWORD)]

    class IO(c.Structure):
        _fields_ = [(name,c.c_ulonglong) for name in ("ReadOperationCount","WriteOperationCount",
                     "OtherOperationCount","ReadTransferCount","WriteTransferCount","OtherTransferCount")]

    class Extended(c.Structure):
        _fields_ = [("BasicLimitInformation",Basic),("IoInfo",IO),("ProcessMemoryLimit",c.c_size_t),
                    ("JobMemoryLimit",c.c_size_t),("PeakProcessMemoryUsed",c.c_size_t),
                    ("PeakJobMemoryUsed",c.c_size_t)]

    # Win32 JOB_OBJECT_LIMIT_PROCESS_TIME | ACTIVE_PROCESS | PROCESS_MEMORY |
    # JOB_MEMORY | KILL_ON_JOB_CLOSE. No breakaway flags or inheritable job handle.
    flags = 0x00000002 | 0x00000008 | 0x00000100 | 0x00000200 | 0x00002000
    info = Extended()
    info.BasicLimitInformation.LimitFlags = flags
    info.BasicLimitInformation.PerProcessUserTimeLimit = cpu_seconds * 10_000_000
    info.BasicLimitInformation.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = memory_bytes
    info.JobMemoryLimit = memory_bytes
    k = c.WinDLL("kernel32",use_last_error=True)
    k.CreateJobObjectW.argtypes = [c.c_void_p,w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE,c.c_int,c.c_void_p,w.DWORD]
    k.SetInformationJobObject.restype = w.BOOL
    k.QueryInformationJobObject.argtypes = [w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.POINTER(w.DWORD)]
    k.QueryInformationJobObject.restype = w.BOOL
    k.GetCurrentProcess.argtypes = []
    k.GetCurrentProcess.restype = w.HANDLE
    k.AssignProcessToJobObject.argtypes = [w.HANDLE,w.HANDLE]
    k.AssignProcessToJobObject.restype = w.BOOL
    k.IsProcessInJob.argtypes = [w.HANDLE,w.HANDLE,c.POINTER(w.BOOL)]
    k.IsProcessInJob.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL

    job = k.CreateJobObjectW(None,None)
    if not job:
        raise c.WinError(c.get_last_error())
    assigned = False
    try:
        if not k.SetInformationJobObject(job,9,c.byref(info),c.sizeof(info)):
            raise c.WinError(c.get_last_error())
        current = k.GetCurrentProcess()
        if not k.AssignProcessToJobObject(job,current):
            raise c.WinError(c.get_last_error())
        assigned = True
        # Do not close kill-on-close job handle when the current process belongs to it.
        _JOB_HANDLE = job
        verified = w.BOOL()
        if not k.IsProcessInJob(current,job,c.byref(verified)) or not verified.value:
            raise RuntimeError("job membership unverified")
        effective = Extended()
        if not k.QueryInformationJobObject(job,9,c.byref(effective),c.sizeof(effective),None):
            raise c.WinError(c.get_last_error())
        basic = effective.BasicLimitInformation
        if (basic.LimitFlags & flags != flags or basic.ActiveProcessLimit != 1 or
                basic.PerProcessUserTimeLimit != cpu_seconds*10_000_000 or
                effective.ProcessMemoryLimit != memory_bytes or effective.JobMemoryLimit != memory_bytes):
            raise RuntimeError("job limit verification failed")
        return {"job_assigned":True,"process_commit_bytes":memory_bytes,"job_commit_bytes":memory_bytes,
                "cpu_user_seconds":cpu_seconds,"active_processes":1,"kill_on_job_close":True,
                "os_isolation_verified":False}
    finally:
        if not assigned:
            k.CloseHandle(job)


def apply_worker_limits(*,profile="standard"):
    if profile not in ("standard","independent-ocr"):
        raise ValueError("invalid worker profile")
    memory=RECOGNIZER_MEMORY_BYTES if profile=="independent-ocr" else MEMORY_BYTES
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(memory,memory))
        if resource.getrlimit(resource.RLIMIT_AS)!=(memory,memory):
            raise RuntimeError("worker memory limit unverified")
        resource.setrlimit(resource.RLIMIT_CPU,(CPU_SECONDS,CPU_SECONDS))
        # The worker is a standalone -I script. Load only the precise sibling
        # policy before any document bytes or native parsers are consumed.
        from pathlib import Path
        from runpy import run_path
        return run_path(str(Path(__file__).resolve().with_name("linux_worker_policy.py")))["apply_linux_policy"]()
    elif sys.platform=="win32":
        return apply_windows_job(memory_bytes=memory,profile=profile)
