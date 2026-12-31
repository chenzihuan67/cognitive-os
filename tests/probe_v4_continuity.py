"""Replay a synthetic R2 cold backup against the checked-out V4 reader.

Run from the repository root with b137022 available locally. Only a fixed
historical source tree and newly generated temporary instances are used.
"""
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, cognition, dialogue, document_domain as docs, installation
from init_instance import initialize

BASE = "b13702239f67785b52839e1fdc36ff0c25d14bd1"
OLD = "synthetic_qwen_tiny"
NEW = "synthetic_llama_tiny"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def permit(core, model):
    until = int(time.time()) + 600
    item = installation.submit_catalog(core, uuid4().hex, model, until)
    task = item["task"]
    installation.authorize(core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                           until=until, confirmed=True)
    with TemporaryDirectory() as folder:
        (Path(folder) / "manifest.bin").write_bytes(f"synthetic-catalog-v1:{model}".encode())
        result = installation.execute(core, task, Path(folder))
    receipt = result["receipt_digest"]
    installation.review(core, task, attempt=result["attempt"], receipt_digest=receipt, accept=True, confirmed=True)
    installation.set_permission(core, task, model=model, receipt_digest=receipt, allowed=True, confirmed=True)


def accept(core, text, version):
    until = int(time.time()) + 600
    item = docs.submit(core, uuid4().hex, kind="txt", content_bytes=text.encode(), deadline=until,
                       source_label="public_fixture", version=version)
    task = item["task"]
    docs.authorize(core, task, fingerprint=item["fingerprint"], pin=item["pin"], until=until, confirmed=True)
    ready = docs.execute(core, task)
    docs.review(core, task, attempt=ready["attempt"], artifact_digest=ready["artifact_digest"],
                expected_units=1, accept=True, confirmed=True)
    return dict(task=task, index=0, input_hash=item["input_hash"], artifact_digest=ready["artifact_digest"])


def view(path):
    notes = cognition.command(path, dict(operation="list"))["notes"]
    sources = [cognition.command(path, dict(operation="source", id=n["id"], expected=n["entry_digest"]))
               for n in notes]
    return dict(notes=notes, sources=sources, hits=docs.search(path, "IR"))


def seed(root):
    check(Path(docs.__file__).resolve().is_relative_to(root / "source"), "wrong historical reader")
    config = initialize(root / "previous")
    core = Core(config, "owner")
    for domain in (docs, installation, dialogue):
        core.workflow("owner", domain.FLOW, domain.PROJECT, domain.GOAL)
    permit(core, OLD)
    ref = accept(core, "information retrieval IR", "v1")
    accept(core, "IR infrared", "v2")
    args = dict(operation="suggest_alias", kind="interpretation", term="information retrieval",
                alias="IR", confirmed=True, **ref)
    cognition.command(core.path, dict(args, content="conditional alias"))
    old = cognition.command(core.path, dict(args, content="overgeneralization"))
    cognition.command(core.path, dict(operation="status", id=old["id"], expected=old["entry_digest"],
                                      new_status="retracted", reason="infrared", confirmed=True))
    return dict(anchor=instance_archive.build(config.parent, root / "archive"), evidence=view(core.path))


def restore(root, package, anchor, name):
    target = root / name
    instance_archive.build(package, target, anchor)
    live = root / (name + "-live")
    shutil.copytree(target / "data", live)
    return Core(live / "instance.toml", "owner")


def run(root):
    old = root / "source"
    archive = subprocess.check_output(["git", "archive", "--format=tar", BASE])
    with tarfile.open(fileobj=BytesIO(archive)) as packed:
        packed.extractall(old, filter="data")
    # Import the fixture functions against only the R2 checkout in a fresh interpreter.
    launcher = ("import sys, runpy, json, pathlib; sys.path.insert(0, '.'); "
                "seed = runpy.run_path(sys.argv[1])['seed']; "
                "print(json.dumps(seed(pathlib.Path(sys.argv[2]))))")
    raw = subprocess.check_output([sys.executable, "-I", "-B", "-X", "utf8", "-c", launcher,
                                   str(Path(__file__).resolve()), str(root)], cwd=old, timeout=90)
    previous = json.loads(raw)
    core = restore(root, root / "archive", previous["anchor"], "first")
    check(view(core.path) == previous["evidence"], "R2 evidence changed")
    record = dialogue.permitted_models(core.path)[OLD]
    installation.set_permission(core, record["task"], model=OLD, receipt_digest=record["receipt_digest"],
                                allowed=False, confirmed=True)
    permit(core, NEW)
    check(set(dialogue.permitted_models(core.path)) == {NEW}, "unexpected permission")
    check(view(core.path) == previous["evidence"], "model change altered evidence")
    active, = [n for n in previous["evidence"]["notes"] if n["status"] == "active"]
    withdrawn, = [n for n in previous["evidence"]["notes"] if n["status"] == "retracted"]
    edited = cognition.command(core.path, dict(operation="revise", id=active["id"], expected=active["entry_digest"],
                                               content="context required", reason="ambiguous IR", confirmed=True))
    current = view(core.path)
    check(current["sources"] == previous["evidence"]["sources"], "source drift")
    check(edited["edits"][0]["previous"] == active["entry_digest"], "lost R2 revision")
    anchor = instance_archive.build(core.path.parent.parent, root / "updated")
    again = restore(root, root / "updated", anchor, "second")
    check(view(again.path) == current, "lost revised evidence")
    check(set(dialogue.permitted_models(again.path)) == {NEW}, "restored old permission")
    result = cognition.command(again.path, dict(operation="compare_alias", id=edited["id"],
                                               expected=edited["entry_digest"]))
    check([hit["text"] for hit in result["additional"]] == ["IR infrared"], "missing counterexample")
    try:
        cognition.command(again.path, dict(operation="compare_alias", id=withdrawn["id"],
                                           expected=withdrawn["entry_digest"]))
    except PermissionError:
        print("R2_TO_V4_OK sources=2 revisions=1 retracted=1 counterexamples=1 inference=0")
    else:
        raise ValueError("restored withdrawn rule")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(Path(temp).resolve())
