"""One foreground handoff after the synthetic Studio has released its lease.

The trusted parent supplies only this session's explicitly approved job ids.
No discovery, daemon, remote requests, credentials or arbitrary executables.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import cognitive_os

from . import jobs


def _worker(request):
    # Reuse the exact host package, including an unchanged older Studio, plus
    # the selected plugin. Derive roots locally, never from a task or webpage.
    core = Path(cognitive_os.__file__).resolve().parents[1]
    plugin = Path(__file__).resolve().parents[1]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tempfile.gettempdir()))
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c",
         "import sys;sys.path.insert(0,sys.argv[1]);import cognitive_os,init_instance;"
         "sys.path.insert(0,sys.argv[2]);from mini_center.jobs import request;"
         "request(sys.stdin.buffer.read(513))", str(core), str(plugin)],
        input=request, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=True, timeout=30, cwd=plugin,
        env=env,
    )


def handoff(handle, slot, key):
    """Query before dispatch and reconcile with durable state, even on lost reply."""
    def packet(action):
        return json.dumps(dict(workspace=handle, slot=slot, job=key, action=action)).encode()

    unknown = dict(state="unknown", job=key)
    try:
        before = jobs.request(packet("status"), preflight=True)
    except Exception:
        return unknown
    if before["state"] != "queued":
        return before
    try:
        _worker(packet("run"))
    except (subprocess.SubprocessError, OSError):
        # A timeout or worker error does not establish whether SQLite committed.
        pass
    try:
        return jobs.request(packet("status"))
    except Exception:
        return unknown


def finish(handle, approved, show):
    for slot, key in approved:
        receipt = handoff(handle, slot, key)
        show("项目 " + slot + " · 宿主回执 " + json.dumps(receipt))
        if receipt["state"] in ("unknown", "queued"):
            show("未确认完成，未重发。请在原工作区 T 核对，后续待办保留。")
            break
