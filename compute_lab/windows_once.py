"""One local Windows qualification. Public sinks contain enum values only."""

import asyncio
import base64
import ctypes
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

from . import agy_loopback, develop, direct_echo, personal_gpu, personal_smoke, soak
from .clients import binary
from .home_setup import NAME, fetch
from .local import require
from .pair import unique
from .personal_gate import Hold, check_binary
from .relay import BRANCH, OUTCOMES, OWNER, Mailbox, encode

PATH = f"repos/{OWNER}/cognitive-os/contents/compute-once.json"
CATALOG = "cos-once-1"
INITIAL = {"catalog": CATALOG, "state": "awaiting_local"}
FIRST = "a1a53eea269ca51338b335614edf568db51ecafe"
DEV = ("cpu", "queue", "regression", "sdk", "acp", "codex", "cleanup")
GPU = ("rtx3090", "inference", "vram")
GROUPS = (DEV, ("recovery",), ("agy_mcp",), ("offline_ab",), GPU)
KEYS = tuple(k for group in GROUPS for k in group)
CODEX = "https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-win32-x64.tgz"
ARCHIVE_SIZE = 173_135_347
CLIENT_SIZE = 412_357_936
CLIENT_PATH = "package/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
CLIENT_SHA = "1ced3037c27ab68bd7e53e7ef5801293fea743ec7474b6318d2788c8d0bbf9a2"
DIGEST = base64.b64decode(
    "d2lvL89PG2IqUOoF66EeGOUP9swhXcXDrjcEUqf0oEwa6jUWbGGpi6pnZWugr4UsqsHNcPgMlA5JnHINRH6g0Q=="
).hex()


def receipt(checks):
    require(type(checks) is dict and set(checks) == set(KEYS))
    require(all(value in OUTCOMES for value in checks.values()))
    state = "done" if set(checks.values()) == {"pass"} else "partial"
    return {"catalog": CATALOG, "state": state, "checks": checks}


def current(box):
    box.owner()
    obj = box.api(PATH + "?ref=" + BRANCH)
    require(
        obj["type"] == "file" and obj["encoding"] == "base64" and 0 < obj["size"] < 600
    )
    raw = base64.b64decode(obj["content"])
    require(len(raw) == obj["size"])
    doc = json.loads(raw, object_pairs_hook=unique)
    if doc == INITIAL:
        require(obj["sha"] == FIRST)
    else:
        require(doc == receipt(doc["checks"]))
    return doc


def deliver(box, doc, wait=time.sleep):
    """At most one PUT. After an ambiguous response, re-read only."""
    require(doc == receipt(doc["checks"]))
    sent = False
    author = {"name": OWNER, "email": f"28480837+{OWNER}@users.noreply.github.com"}
    for delay in (0, 3, 12, 30):
        if delay:
            wait(delay)
        try:
            previous = current(box)
            if previous == doc:
                return True
            require(previous == INITIAL)
            if not sent:
                box.owner()
                sent = True
                box.api(
                    PATH,
                    {
                        "branch": BRANCH,
                        "sha": FIRST,
                        "author": author,
                        "committer": author,
                        "message": "Record Windows fixed checks [skip ci]",
                        "content": base64.b64encode(encode(doc)).decode(),
                    },
                )
                if current(box) == doc:
                    return True
        except PermissionError:
            break
        except (OSError, subprocess.SubprocessError):
            continue
        except (KeyError, ValueError, TypeError):
            break
    return False


def matches_client(path):
    if not path or not path.is_file() or path.stat().st_size != CLIENT_SIZE:
        return False
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest() == CLIENT_SHA


def install_temp_codex(folder, archive=None):
    """Only unpack the pinned native client to scratch. Never run npm or installers."""
    target = folder / "codex.exe"
    if archive is None:
        installed = binary("codex")
        if installed and matches_client(Path(installed)):
            shutil.copyfile(installed, target)
            require(matches_client(target))
            return
        archive = fetch(CODEX, ARCHIVE_SIZE, DIGEST, "sha512")
    data = archive
    require(len(data) == ARCHIVE_SIZE and hashlib.sha512(data).hexdigest() == DIGEST)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tgz:
        hits = [m for m in tgz if m.isfile() and m.name == CLIENT_PATH]
        require(len(hits) == 1 and hits[0].size == CLIENT_SIZE)
        with tgz.extractfile(hits[0]) as src, target.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    require(matches_client(target))


@contextmanager
def clients(smoke):
    if os.name != "nt":
        require(smoke)
        yield
        return
    saved = os.environ["PATH"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            local = Path(os.environ["LOCALAPPDATA"])
            exe = local / "agy/bin/agy.exe"
            if smoke:
                exe = Path(binary("agy"))
            elif not exe.exists():
                exe = local / NAME / "bridge-bin/agy.exe"
            check_binary(str(exe))
            shutil.copyfile(exe, root / "agy.exe")
            check_binary(str(root / "agy.exe"))
        except (Hold, OSError, TypeError, ValueError):
            (root / "agy.exe").unlink(missing_ok=True)
            print("Offline Antigravity client unavailable.")
        try:
            print("Staging disposable Codex client for offline MCP only.")
            archive = (
                Path(os.environ["COS_SMOKE_ARCHIVE"]).read_bytes() if smoke else None
            )
            install_temp_codex(root, archive)
        except (OSError, ValueError, EOFError, tarfile.TarError):
            (root / "codex.exe").unlink(missing_ok=True)
            print("Offline Codex client unavailable.")
        try:
            os.environ["PATH"] = (
                tmp + os.pathsep + str(Path(os.environ["SystemRoot"]) / "System32")
            )
            yield
        finally:
            os.environ["PATH"] = saved


def development():
    report = develop.run()
    data = report["jobs"]

    def code(key):
        return {"ok": "pass", "unavailable": "unavailable"}.get(
            data[key]["status"], "fail"
        )

    require(report["model_turns"] == 0)
    return {
        "cpu": code("layout") if code("lookup") == "pass" else "fail",
        "queue": "pass",
        "regression": code("queue_runtime"),
        "sdk": code("sdk"),
        "acp": code("antigravity"),
        "codex": code("codex"),
        "cleanup": "pass" if report["removed"] else "fail",
    }


def recovery():
    with redirect_stdout(io.StringIO()):
        result = asyncio.run(soak.run())
    require(
        result["model_calls"] == 0
        and result["steps"] == 12
        and result["cancelled"] == result["recovered"] == 1
        and result["state_removed"]
    )
    return {"recovery": "pass"}


def loopback():
    with tempfile.TemporaryDirectory() as tmp:
        return {"agy_mcp": agy_loopback.run(Path(tmp), {"status": "empty"})}


def offline():
    if not binary("agy"):
        return {"offline_ab": "unavailable"}
    personal_smoke.smoke()
    return {"offline_ab": "pass"}


def gpu():
    observed = personal_gpu.observe()
    return {k: observed[k] for k in GPU}


def checked(keys, fn):
    try:
        outcome = fn()
        require(
            set(outcome) == set(keys) and all(v in OUTCOMES for v in outcome.values())
        )
        return outcome
    except Exception:  # noqa: BLE001 - isolate independent fixed checks
        # Do not expose paths, native diagnostics, account data or Python tracebacks.
        return dict.fromkeys(keys, "fail")


def qualify(smoke):
    checks = {}
    try:
        with clients(smoke):
            for keys, fn in zip(
                GROUPS[:-1], (development, recovery, loopback, offline), strict=True
            ):
                print("Offline:", ", ".join(keys))
                checks.update(checked(keys, fn))
    except Exception:  # noqa: BLE001 - staging or cleanup must not block GPU and echo
        for key in KEYS:
            checks.setdefault(key, "unavailable")
        checks["cleanup"] = "fail"
    if not smoke:
        print("Checking existing local GPU and idle Ollama. No model download.")
    checks.update(dict.fromkeys(GPU, "unavailable") if smoke else checked(GPU, gpu))
    return receipt(checks)


def one_run(base):
    saved = base / "windows-once.json"
    require(saved.resolve() == saved)
    if saved.exists():
        doc = json.loads(saved.read_bytes(), object_pairs_hook=unique)
        require(doc == receipt(doc["checks"]))
        print("Reusing the local diagnostic receipt.")
    else:
        doc = qualify(False)
        with tempfile.NamedTemporaryFile(dir=base, delete=False) as tmp:
            tmp.write(encode(doc))
        os.replace(tmp.name, saved)
    print(json.dumps(doc))
    # The old local guard, history and SQLite reservation are the only route
    # to a personal echo. No remote data is read to select or start a check.
    try:
        rc = direct_echo.run_direct()
    except Exception:  # noqa: BLE001 - never expose credentials or replay
        print("Personal echo not confirmed. No retry.")
        rc = 3
    try:
        delivered = deliver(Mailbox(), doc)
    except Exception:  # noqa: BLE001 - transport diagnostics stay private
        delivered = False
    print(
        "Diagnostic status delivered."
        if delivered
        else "Status saved locally. Delivery not confirmed."
    )
    return 0 if delivered and rc == 0 and doc["state"] == "done" else 2


def main():
    if sys.argv[1:] == ["--smoke"]:
        doc = qualify(True)
        print("Package smoke", json.dumps(doc, sort_keys=True))
        require(all(doc["checks"][k] == "pass" for k in KEYS if k not in GPU))
        return 0
    require(
        not sys.argv[1:]
        and os.name == "nt"
        and not ctypes.windll.shell32.IsUserAnAdmin()
        and not os.environ.get("COS_COMPUTE_CHILD")
    )
    import msvcrt

    base = (
        Path(os.environ["LOCALAPPDATA"]).resolve(strict=True) / "CognitiveOS-Personal-1"
    )
    require(base.resolve() == base)
    base.mkdir(exist_ok=True)
    guard = base / "windows-once.lock"
    require(guard.resolve() == guard)
    with guard.open("a+b") as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return one_run(base)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - no local data in tracebacks
        raise SystemExit(
            "Local run interrupted or unavailable. No automatic replay."
        ) from None
