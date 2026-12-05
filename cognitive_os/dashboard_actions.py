"""Explicit, limited browser actions built on the existing private registry and queue."""
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import uuid

from check_instance import check_instance
from .policy import check_run
from .registry import plan_project

PROJECT = "smoke_test"
WORKSPACE = "projects/smoke_test"
DECLARATION = b'\n[projects.smoke_test]\nruntime = "external"\nworkspace = "projects/smoke_test"\nread_collections = []\nresources = []\n'


def ensure_smoke_project(instance):
    instance = Path(instance).resolve()
    config = check_instance(instance)
    root = instance.parent
    workspace = root / WORKSPACE
    check_run({"instance_root": str(root), "workspace": str(workspace)})
    if workspace.resolve() != workspace:
        raise ValueError("smoke workspace must not redirect")
    if PROJECT in config.get("projects", {}):
        entry = config["projects"][PROJECT]
        plan = plan_project(instance, PROJECT)
        if (plan["workspace"] != str((root / WORKSPACE).resolve())
                or entry.get("read_collections") or entry.get("resources")):
            raise ValueError("existing smoke_test is not the expected isolated test project")
        return
    original = instance.read_bytes()
    pending = None
    try:
        with NamedTemporaryFile(dir=root, suffix=".toml", delete=False) as stream:
            pending = Path(stream.name)
            stream.write(original + DECLARATION)
        check_instance(pending)
        if instance.read_bytes() != original:
            raise ValueError("configuration changed; retry after closing other editors")
        os.replace(pending, instance)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def enqueue_smoke(instance, queue):
    ensure_smoke_project(instance)
    filename = "smoke-" + uuid.uuid4().hex + ".txt"
    code = "from pathlib import Path; Path(" + repr(filename) + ").open('x', encoding='utf-8').write('Cognitive OS smoke test OK\\n')"
    return queue.enqueue(PROJECT, [sys.executable, "-c", code])
