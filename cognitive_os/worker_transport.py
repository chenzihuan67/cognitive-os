"""Bounded binary pipes for short-lived native document workers.

Reuses subprocess.Popen, independent pipe readers and a single deadline. Unlike
communicate(), no worker-controlled unbounded output is retained. This is a
resource boundary, not a sandbox or a general-purpose process runner.
"""
from dataclasses import dataclass
import math
import os
import signal
import subprocess
import threading
import time

MAX_REQUEST = 8 << 20
MAX_STDOUT = 2_000_000
MAX_STDERR = 64 << 10
CHUNK = 32 << 10
CLEANUP_SECONDS = 3


class WorkerTransportError(ValueError):
    """Fixed diagnostic only: never include output, request, cwd or argv."""


class WorkerTimeout(WorkerTransportError):
    pass


@dataclass(frozen=True)
class WorkerResult:
    returncode: int
    stdout: bytes


def run_worker(argv, *, input, cwd, env, timeout, stdout_limit, stderr_limit=MAX_STDERR):
    if (type(input) is not bytes or len(input) > MAX_REQUEST or
            type(stdout_limit) is not int or not 1 <= stdout_limit <= MAX_STDOUT or
            type(stderr_limit) is not int or not 1 <= stderr_limit <= MAX_STDERR or
            type(timeout) not in (float, int) or not math.isfinite(timeout) or not 0 < timeout <= 60):
        raise WorkerTransportError("invalid worker transport budget")
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, cwd=cwd, env=env, close_fds=True, start_new_session=os.name == "posix",
        )
    except OSError:
        raise WorkerTransportError("worker launch failed") from None

    condition = threading.Condition()
    failures = []
    completed = 0
    stdout = bytearray()

    def report(message):
        with condition:
            if not failures:
                failures.append(message)
            condition.notify_all()

    def task(function, stream):
        nonlocal completed
        try:
            with stream:
                function(stream)
        except Exception:
            report("worker pipe failed")
        finally:
            with condition:
                completed += 1
                condition.notify_all()

    def write(stream):
        view = memoryview(input)
        while view:
            count = stream.write(view[:CHUNK])
            if not count:
                report("worker input closed")
                return
            view = view[count:]

    def read(stream, limit, destination):
        total = 0
        while True:
            chunk = stream.read(CHUNK)
            if not chunk:
                return
            total += len(chunk)
            if total > limit:
                report("worker output budget exceeded")
                return
            if destination is not None:
                destination.extend(chunk)
            # In particular stderr is counted but never retained or logged.

    jobs = (
        (write, process.stdin),
        (lambda stream: read(stream, stdout_limit, stdout), process.stdout),
        (lambda stream: read(stream, stderr_limit, None), process.stderr),
    )
    threads = []
    success = False
    try:
        for function, stream in jobs:
            thread = threading.Thread(target=task, args=(function, stream),
                                      name="bounded-document-pipe", daemon=True)
            thread.start()
            threads.append(thread)
        with condition:
            while completed < len(jobs) and not failures:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise WorkerTimeout("worker timed out")
                condition.wait(remaining)
            if failures:
                raise WorkerTransportError(failures[0])
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WorkerTimeout("worker timed out")
        try:
            returncode = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            raise WorkerTimeout("worker timed out") from None
        success = True
        return WorkerResult(returncode, bytes(stdout))
    finally:
        if not success:
            # Child started its own POSIX session. Kill its group before
            # reaping the leader (PID cannot be reused yet). Not a defense
            # against an adversarial process creating a separate session.
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    process.kill()
            else:
                process.kill()
            try:
                process.wait(timeout=CLEANUP_SECONDS)
            except subprocess.TimeoutExpired:
                raise WorkerTransportError("worker cleanup failed") from None
        # Unstarted threads own no streams; started threads close their own
        # streams. Never block on closing a stream held by a pipe reader.
        for _, stream in jobs[len(threads):]:
            stream.close()
        cleanup_deadline = time.monotonic() + CLEANUP_SECONDS
        for thread in threads:
            thread.join(max(0, cleanup_deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads):
            raise WorkerTransportError("worker pipe cleanup incomplete")
