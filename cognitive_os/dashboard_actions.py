"""Explicit, limited browser actions built on the existing private registry and queue."""
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import uuid

from check_instance import check_instance
from .policy import check_run
from .owner_control import read_policy
from .registry import plan_project

PROJECT = "smoke_test"
WORKSPACE = "projects/smoke_test"
DECLARATION = b'\n[projects.smoke_test]\nruntime = "external"\nworkspace = "projects/smoke_test"\nread_collections = []\nresources = []\n'


def ensure_smoke_project(instance):
    ensure_test_project(instance, PROJECT)


def ensure_test_project(instance, project):
    if project not in ("smoke_test", "sd_sample", "llm_sample", "llm_chat"):
        raise ValueError("unknown built-in project")
    workspace_name = "projects/" + project
    declaration = DECLARATION.replace(b"smoke_test", project.encode("ascii"))
    instance = Path(instance).resolve()
    config = check_instance(instance)
    root = instance.parent
    workspace = root / workspace_name
    check_run({"instance_root": str(root), "workspace": str(workspace)})
    if workspace.resolve() != workspace:
        raise ValueError("smoke workspace must not redirect")
    if project in config.get("projects", {}):
        entry = config["projects"][project]
        plan = plan_project(instance, project)
        if (plan["workspace"] != str(workspace.resolve())
                or entry.get("read_collections") or entry.get("resources")):
            raise ValueError(f"existing {project} is not the expected isolated test project")
        return
    original = instance.read_bytes()
    pending = None
    try:
        with NamedTemporaryFile(dir=root, suffix=".toml", delete=False) as stream:
            pending = Path(stream.name)
            stream.write(original + declaration)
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


def enqueue_sd_sample(instance, queue):
    ensure_test_project(instance, "sd_sample")
    script = Path(__file__).resolve().with_name("sd_adapter.py")
    return queue.enqueue("sd_sample", [sys.executable, str(script)])


def enqueue_llm_sample(instance, queue):
    ensure_test_project(instance, "llm_sample")
    script = Path(__file__).resolve().with_name("ollama_adapter.py")
    return queue.enqueue("llm_sample", [sys.executable, str(script)])


def enqueue_model_test(instance, queue, model, kind, defer_validation=False, *, catalog_pin=None):
    from .ollama_adapter import catalog_digest, model_details
    if catalog_pin is not None and (not model or model == "auto" or catalog_digest(catalog_pin) != catalog_pin):
        raise ValueError("invalid manual laboratory version")
    required = {"text": "completion", "embedding": "embedding"}.get(kind)
    if required is None or (not defer_validation and required not in model_details(model, catalog_pin=catalog_pin)):
        raise ValueError("model does not support test")
    ensure_test_project(instance, "llm_sample")
    script = Path(__file__).resolve().with_name("ollama_adapter.py")
    argv = [sys.executable, str(script), model, kind]
    if catalog_pin is None:
        return queue.enqueue("llm_sample", argv)
    identifier = uuid.uuid4().hex
    argv.extend(["--catalog=" + catalog_pin, "--job=" + identifier])
    return queue.enqueue("llm_sample", argv, identifier=identifier)


def enqueue_chat(instance, queue, model, prompt, defer_validation=False, *, catalog_pin=None, page_revision=None):
    from .ollama_adapter import model_details, catalog_digest
    from .chat_page import DialoguePermissionError, workspace, write_record, validate_prompt
    validate_prompt(prompt)
    if catalog_pin is not None and (model == "auto" or catalog_digest(catalog_pin) != catalog_pin):
        raise ValueError("invalid manual dialogue version")
    try:
        policy = read_policy(Path(instance).resolve().parent)
    except (OSError, ValueError, RecursionError) as exc:
        raise DialoguePermissionError(DialoguePermissionError.BEFORE_SEND) from exc
    # None is a direct local submission. An empty string is a browser
    # form issued before an owner policy existed.
    if page_revision is not None and page_revision != (policy["revision"] if policy else ""):
        raise DialoguePermissionError(DialoguePermissionError.BEFORE_SEND)
    if policy and model != "auto" and model not in policy["executors"]:
        raise ValueError("executor not authorized by owner")
    if model != "auto" and not defer_validation and "completion" not in model_details(model):
        raise ValueError("model does not support text generation")
    ensure_test_project(instance, "llm_chat")
    folder = workspace(instance)
    folder.mkdir(parents=True, exist_ok=True)
    identifier = uuid.uuid4().hex
    record = {"model": model, "prompt": prompt}
    if policy:
        record["owner_revision"] = policy["revision"]
        record["owner_snapshot"] = policy
    if model == "auto":
        routing = check_instance(Path(instance)).get("routing", {})
        record.update({key: routing[key] for key in ("hub_model", "hub_pool") if key in routing})
    script = Path(__file__).resolve().with_name("chat_page.py")
    argv = [sys.executable, str(script), identifier]
    if catalog_pin is not None:
        # Old dialogue runners refuse extra arguments instead of silently
        # sending a pinned question to a different version after rollback.
        record["catalog_digest"] = catalog_pin
        argv.append("--catalog=" + catalog_pin)
    write_record(folder, identifier, "request", record)
    return queue.enqueue("llm_chat", argv, identifier=identifier)
