"""Manual T1 readiness gate. Synthetic instances only, no install, update or signing.

Exit 1 means a required migration invariant is still missing. Separate from
unittest discovery because this checks prospective integration, not T0b.
"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from cognitive_os import instance_archive, ship, ship_update
from cognitive_os.task_core import Core, Request, digest
from init_instance import initialize
from cognitive_os.task_core.inspection import MixedAuthority


def cli(instance, action, *extra):
    result = subprocess.run([sys.executable, "-B", "-m", "cognitive_os.cli", action,
                             str(instance), *extra], timeout=20, capture_output=True, text=True,
                            check=True)
    return result.stdout.strip()


def fixture(root, capability):
    config = initialize(root)
    core = Core(config, "owner")
    core.workflow("owner", "work", "lab", "goal")
    until = int(time.time()) + 600
    task = core.submit("owner", "sample", Request("work", capability, "ref", digest(b"in"), until))
    core.authorize("owner", task, "fixture", digest(b"fixture"), until)
    return config, core, task


def probe(base):
    # Positive control: the original local operator's CLI really runs a fixed
    # child in a fresh workspace and keeps an accurate lifecycle.
    config = initialize(base / "legacy")
    with config.open("a", encoding="utf-8") as stream:
        stream.write('[projects.lab]\nruntime="external"\nworkspace="projects/lab"\n')
    job = cli(config, "enqueue", "lab", "--", sys.executable, "-B", "-c", "raise SystemExit(0)")
    before, = json.loads(cli(config, "jobs"))
    finished = json.loads(cli(config, "work-once"))
    after, = json.loads(cli(config, "jobs"))
    yield "legacy_cli_control", (before["state"] == "pending" and after["state"] == "succeeded"
                                 and job == after["id"] == finished["id"] and after["exit_code"] == 0)

    config, core, task = fixture(base / "cli", "cpu.digest.v1")
    rows = json.loads(cli(config, "jobs"))
    yield "cli_same_authority", (any(r["id"] == task for r in rows)
                                 and not core.path.with_name("jobs.sqlite3").exists())

    config, core, task = fixture(base / "studio", "gpu.text.v1")
    try:
        with ship.workspaces(config.parent, base, remote_port=0, observe_performance=False) as (server, _, _, _):
            rows = server.remote_access.app.snapshot()["tasks"]
            yield "studio_same_authority", (any(r["id"] == task for r in rows)
                                            and not core.path.with_name("jobs.sqlite3").exists())
    except MixedAuthority:
        yield "studio_same_authority", False

    config, core, task = fixture(base / "install", "model.install.v1")
    try:
        with ship.workspaces(config.parent, base, remote_port=0, observe_performance=False) as (server, _, _, _):
            rows = server.remote_access.owner("personalModelQueueStatus")["items"]
            yield "install_same_authority", any(r["id"] == task for r in rows)
    except MixedAuthority:
        yield "install_same_authority", False

    config, core, task = fixture(base / "update", "gpu.text.v1")
    pin = digest(b"fixture")
    ticket = core.claim(task, "fixture", pin)
    if not core.dispatch(ticket, "fixture", pin, b"in", "session"):
        raise RuntimeError("fixture could not dispatch")
    core.lost(ticket)
    yield "unknown_blocks_update", ship_update.update_hold(config) == "unresolved_tasks"

    config, core, task = fixture(base / "archive", "cpu.digest.v1")
    anchor = instance_archive.build(config.parent, base / "copy")
    instance_archive.build(base / "copy", base / "restore", anchor)
    restored = Core(base / "restore/data/instance.toml", "owner")
    yield "cold_copy_roundtrip", restored.status("owner", task) == core.status("owner", task)
    with core._transaction() as db:
        db.execute("PRAGMA user_version=999")
    try:
        instance_archive.validate(config.parent, instance_archive.inventory(config.parent))
    except ValueError:
        yield "archive_rejects_unknown_schema", True
    else:
        yield "archive_rejects_unknown_schema", False


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        checks = dict(probe(Path(directory)))
    for key, passed in checks.items():
        print(key, "PASS" if passed else "BLOCKED")
    print("passed", sum(checks.values()), "of", len(checks))
    raise SystemExit(0 if all(checks.values()) else 1)
