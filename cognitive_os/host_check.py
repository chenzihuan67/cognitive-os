"""Owner-only, fixed local diagnostic. No mailbox, device or instance lookup."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FAILURES = ("load", "workspace", "register", "handoff", "reopen", "cleanup")


def _result(state, **fields):
    return dict(scope="local_synthetic", connection="not_checked", state=state, **fields)


def _decode(code, raw):
    # Only two exact owner formats may cross the process boundary.
    if len(raw) <= 128:
        for web in (True, False):
            if code == 0 and raw.strip() == json.dumps(
                    dict(ok=True, stage="complete", web_hook=web)).encode():
                return _result("verified", web_hook=web)
        for stage in FAILURES:
            if code == 1 and raw.strip() == json.dumps(dict(ok=False, stage=stage)).encode():
                return _result("failed", stage=stage)
    return _result("unverified")


def diagnose():
    """Check the co-installed plugin only. Never import a user/site fallback."""
    return _check_core(ROOT)


def _check_core(core):
    """Called only for this kit or a verified owner-selected release."""

    try:
        plugin = ROOT / "mini_center"
        if plugin.is_symlink() or plugin.resolve() != plugin:
            return _result("incomplete")
        try:
            plugin.stat()
        except FileNotFoundError:
            return _result("not_installed")
        for name in ("__init__", "owner", "host", "jobs", "workspace", "snapshots",
                     "bindings", "templates", "resume"):
            file = plugin / (name + ".py")
            if file.resolve() != file or not file.is_file():
                return _result("incomplete")
        for name in ("cognitive_os/__init__.py", "init_instance.py", "check_instance.py"):
            file = core / name
            if file.resolve() != file or not file.is_file():
                return _result("incomplete")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
        with tempfile.TemporaryDirectory() as tmp:
            env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tmp))
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c",
                 "import sys;sys.path.insert(0,sys.argv.pop(1));"
                 "import cognitive_os,init_instance,check_instance;"
                 "sys.path.insert(0,sys.argv.pop(1));"
                 "from mini_center.owner import main;sys.exit(main())", str(core), str(ROOT), "--check"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=tmp, env=env, timeout=45, check=False)
        return _decode(proc.returncode, proc.stdout)
    except subprocess.TimeoutExpired:
        return _result("timeout")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return _result("unavailable")


def cli():
    result = diagnose()
    print(json.dumps(result))
    return 0 if result["state"] == "verified" else 1
