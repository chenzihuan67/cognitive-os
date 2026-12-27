"""Two disposable synthetic teaching workers. No user-provided media, paths or code."""

import errno
import json
import os
from pathlib import Path
import socket
import sys
import time

TAGS = ("first", "second")
CHECKS = (
    "allowed",
    "other_denied",
    "input_read_only",
    "creation_denied",
    "thread_denied",
    "socket_denied",
    "filter_loaded",
    "no_new_privileges",
)


def denied(path, mode):
    try:
        with path.open(mode):
            return False
    except PermissionError as exc:
        return exc.errno in (errno.EPERM, errno.EACCES)


def worker(tag):
    # No numerical runtimes or thread pools before the file access rules apply.
    import landlock
    import project_lab
    from cognitive_os.linux_worker_policy import apply_linux_policy
    from media_lab.portable import require

    require(sys.platform == "linux" and tag in TAGS)
    root = Path(__file__).resolve().parent.parent
    require(Path(project_lab.__file__).resolve().parent == root / "project_lab")
    path = Path.cwd()
    mine = path / tag
    rival = path / TAGS[1 - TAGS.index(tag)]
    abi = landlock.landlock_abi_version()
    require(abi >= 3, "need truncate protection")
    require(len(os.listdir("/proc/self/task")) == 1, "threads already running")
    access = landlock.FSAccess
    fs = landlock.Ruleset()
    for folder in {
        Path(sys.prefix),
        Path(sys.base_prefix),
        Path("/usr/lib"),
        root / "media_lab",
        root / "project_lab",
    }:
        fs.allow(folder, rules=access.READ_FILE | access.READ_DIR)
    fs.allow(mine, rules=access.READ_FILE)
    fs.apply()
    policy = apply_linux_policy()
    start = time.monotonic_ns()
    payload = mine.read_bytes()
    checks = dict(
        allowed=payload == tag.encode("ascii"),
        other_denied=denied(rival, "rb"),
        input_read_only=denied(mine, "r+b"),
        creation_denied=denied(path / "unexpected", "xb"),
        socket_denied=False,
        filter_loaded=policy["filter_loaded"],
        no_new_privileges=policy["no_new_privileges"],
    )
    try:
        with socket.socket():
            pass
    except PermissionError as exc:
        checks["socket_denied"] = exc.errno == errno.EPERM
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        checks["thread_denied"] = pool.submit(denied, rival, "rb").result()
    require(set(checks) == set(CHECKS) and all(checks.values()))
    from project_lab.ephemeral import exercise, Grid

    from project_lab.transition_trial import exercise as change

    from project_lab.scratch import exercise as try_notes

    notes = try_notes(payload)
    lesson = exercise(payload, Grid())
    transition = change(payload, Grid())
    require(denied(rival, "rb") and denied(mine, "r+b"))
    return dict(
        start=start,
        stop=time.monotonic_ns(),
        abi=abi,
        checks=checks,
        lesson=lesson,
        notes=notes,
        transition=transition,
    )


def validate(blob, first):
    from media_lab.portable import require, number, unique
    from .scratch import expected as note_check
    from media_lab.portable import encoded
    from .ephemeral import validate as check_proof
    from .transition_trial import validate as check_transition

    require(type(blob) is bytes and 0 < len(blob) <= 2048)
    proof = json.loads(blob, object_pairs_hook=unique)
    require(
        set(proof)
        == {"start", "stop", "abi", "checks", "lesson", "transition", "notes"}
    )
    checks = proof["checks"]
    require(
        type(checks) is dict
        and set(checks) == set(CHECKS)
        and all(v is True for v in checks.values())
    )
    require(
        number(proof["start"], 1)
        and number(proof["stop"], proof["start"] + 1)
        and number(proof["abi"], 3)
    )
    require(encoded(proof["notes"]) == encoded(note_check(first)))
    check_proof(proof["lesson"], first)
    check_transition(proof["transition"], first)
    return proof["start"], proof["stop"], proof["abi"]


def run():
    from concurrent.futures import ThreadPoolExecutor
    import tempfile
    import threading
    from cognitive_os.worker_transport import run_worker
    from media_lab.portable import require

    require(sys.platform == "linux")
    worker_file = Path(__file__).resolve()
    barrier = threading.Barrier(2, timeout=10)
    with tempfile.TemporaryDirectory(prefix="public-sessions-") as tmp:
        root = Path(tmp).resolve()
        for value in TAGS:
            (root / value).write_bytes(value.encode("ascii"))

        def one(tag):
            barrier.wait()
            response = run_worker(
                [sys.executable, "-I", "-B", str(worker_file), "worker", tag],
                input=b"",
                cwd=root,
                env=dict(
                    OPENBLAS_NUM_THREADS="1",
                    OMP_NUM_THREADS="1",
                    PYTHONUTF8="1",
                    LANG="C.UTF-8",
                ),
                timeout=45,
                stdout_limit=2048,
            )
            if response.returncode == 3:
                raise RuntimeError("file access controls unavailable")
            require(response.returncode == 0, "worker qualification incomplete")
            return validate(response.stdout, tag == "first")

        with ThreadPoolExecutor(max_workers=2) as pool:
            records = list(pool.map(one, TAGS))
        require({p.name for p in root.iterdir()} == set(TAGS))
        require(all((root / v).read_bytes() == v.encode("ascii") for v in TAGS))
        require(records[0][2] == records[1][2])
        overlap = min(b for a, b, c in records) - max(a for a, b, c in records)
        require(overlap > 0, "no recorded overlap")
    require(not root.exists())
    return dict(
        abi=records[0][2],
        overlapped=True,
        workers=2,
        checks=list(CHECKS),
        opposite_conventions=True,
        images=10,
        change_frames=20,
        change_orders=4,
        change_withdrawals=2,
        withdrawals=2,
        provisional_groups=2,
        blocked_after_withdrawal=4,
        temporary_removed=True,
        private_approved=False,
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        try:
            result = worker(sys.argv[2])
        except (OSError, ImportError):
            raise SystemExit(3)
        print(json.dumps(result))
    else:
        print(json.dumps(run()))
