"""Owner-only Linux check of fixed built-ins. No project, archive or command input."""

from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from zipfile import BadZipFile

from mini_center import bindings, snapshots, templates

from .local import require
from .pair import unique
from .providers import invoke


# Keep the expected matrix independent of the generator and of saved workspaces.
CASES = tuple(product(("wechat", "douyin"), ("booking", "booking3", "catalog"), ("jade", "blue")))
BWRAP = Path("/usr/bin/bwrap")
PAGE = "pages/home/index."
HARNESS = b"""
'use strict';
let definition;
function Page(config) {
  if (definition) throw Error();
  definition = config;
}
"""
PLAY = b"""
let page;
const trace = [];
for (const tap of events) {
  const writes = [];
  if (tap === null) {
    page = {...definition, data: structuredClone(definition.data)};
  } else {
    page.setData = delta => {
      writes.push(structuredClone(delta));
      Object.assign(page.data, delta);
    };
    page[tap]();
  }
  trace.push([writes, structuredClone(page.data)]);
}
process.stdout.write(JSON.stringify(trace));
"""


def _steps(template):
    """Button positions, expected setData calls and state after each interaction."""
    if template == "catalog":
        goods = [dict(id=1, name="便签本", price=8, status="有货", stock=3),
                 dict(id=2, name="帆布袋", price=32, status="暂缺", stock=0)]
        for button in (None, 1, 1, 0, 1, None):
            state = {"items": goods[:1] if button == 1 else goods}
            yield button, [] if button is None else [state], state
        return

    slots = ("10:00", "14:00", "18:00")[:3 if template == "booking3" else 2]
    empty = dict(slot="", booked=False, message="请先选择时段")
    reserve = len(slots)
    yield None, [], empty
    yield reserve, [], empty
    for index, slot in enumerate(slots):
        # Change the choice before submitting and force a late tap on every
        # disabled control. An unchanged final screen alone can't prove no write.
        for choice in ((index + 1) % len(slots), index):
            delta = dict(slot=slots[choice], message="已选 " + slots[choice])
            yield choice, [delta], {**empty, **delta}
        saved = dict(booked=True, message="模拟预约成功 " + slot)
        done = dict(slot=slot, **saved)
        yield reserve, [saved], done
        for late in range(reserve + 1):
            yield late, [], done
        yield reserve + 1, [empty], empty
    chosen = dict(slot="10:00", message="已选 10:00")
    yield 0, [chosen], {**empty, **chosen}
    yield None, [], empty


def _case(target, template, color):
    data = templates.bundle(target, template, color)
    files = snapshots.checked_sources(data, target, template, color)
    script = files[PAGE + "js"]
    require(sha256(script).hexdigest() == bindings.LOGIC_SHA256[template])
    view = files[PAGE + bindings.PLATFORMS[target][1]]
    buttons = re.findall(rb' bindtap="([A-Za-z]+)"', view)
    require(len(buttons) == {"booking": 4, "booking3": 5, "catalog": 2}[template])
    steps = list(_steps(template))
    events = [None if i is None else buttons[i].decode("ascii") for i, _, _ in steps]
    expected = [[writes, state] for _, writes, state in steps]
    payload = HARNESS + script + b"\nconst events = " + json.dumps(events).encode() + b";\n" + PLAY
    return sha256(data).hexdigest(), payload, events, expected


def _runtime(path):
    """No writable PATH shim, checkout-local executable or user-owned tool."""
    require(path.is_absolute())
    resolved = path.resolve(strict=True)
    for part in (resolved, *resolved.parents):
        info = part.stat()
        require(info.st_uid == 0 and not info.st_mode & 0o022)
    require(stat.S_ISREG(resolved.stat().st_mode) and os.access(resolved, os.X_OK))
    return str(resolved)


def _command():
    require(sys.platform == "linux")
    node = shutil.which("node")
    require(node)
    # Bind no workspace, home, program directory, host /proc or host network.
    return [_runtime(BWRAP), "--unshare-all", "--unshare-net", "--die-with-parent",
            "--new-session", "--clearenv", "--cap-drop", "ALL",
            "--ro-bind", "/usr/lib", "/usr/lib", "--ro-bind", "/usr/lib64", "/usr/lib64",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp",
            "--ro-bind", _runtime(Path(node)), "/node", "/node", "--no-addons",
            "--disable-proto=throw", "--disallow-code-generation-from-strings",
            "--input-type=commonjs", "-"]


def _verdict(result, events, expected):
    state, out, err = result
    if state != "ok":
        return dict(status=state if state in ("timeout", "output_limit") else "unconfirmed")
    if err:
        return dict(status="invalid_evidence")
    # A successful exit and identical final screens don't prove the intermediate
    # transitions. Treat booleans and numbers as distinct, including nested ones.
    try:
        actual = json.loads(out, object_pairs_hook=unique)
        require(type(actual) is list and len(actual) == len(expected))
        for index, (item, row) in enumerate(zip(actual, expected)):
            if json.dumps(item, sort_keys=True) != json.dumps(row, sort_keys=True):
                return dict(status="mismatch", step=index + 1, event=events[index] or "open")
    except (ValueError, RecursionError):
        return dict(status="invalid_evidence")
    return dict(status="ok", steps=len(expected))


def run():
    require(not os.environ.get("COS_COMPUTE_CHILD") and not os.environ.get("COS_ITERATING"))
    report = dict(scope="built_in_page_simulation", official_compilation="not_run",
                  connection="not_checked", passed=False, suites={})
    suites = report["suites"]
    ready = {}
    for case in CASES:
        key = "/".join(case)
        try:
            digest, *record = _case(*case)
        except (BadZipFile, IndexError, KeyError, OSError, TypeError, ValueError):
            suites[key] = dict(status="source_rejected")
        else:
            suites[key] = dict(status="not_run", sha256=digest)
            ready[key] = record
    if len(ready) != len(CASES):
        return report
    try:
        command = _command()
    except (OSError, RuntimeError, ValueError):
        report["runtime"] = "unavailable"
        return report
    for key, (payload, events, expected) in ready.items():
        try:
            result = invoke(command, payload, "/", {}, 5, lambda: False)
            suites[key].update(_verdict(result, events, expected))
        except (OSError, RuntimeError, subprocess.SubprocessError):
            suites[key]["status"] = "unconfirmed"
        if suites[key]["status"] != "ok":
            break  # Never fall back to an unsandboxed host or retry a broken runtime.
    report["passed"] = all(row["status"] == "ok" for row in suites.values())
    return report
