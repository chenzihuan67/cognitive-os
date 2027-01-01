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


def growth_after_upgrade(root, core, edited):
    """Use the R2 rule in V4, then recheck it with no permitted engine at all."""
    def post(operation, **kw):
        return cognition.command(core.path, dict(operation=operation, **kw))

    def ref(item):
        return dict(id=item["id"], expected=item["entry_digest"])

    def denied(args):
        try:
            cognition.command(core.path, args)
        except PermissionError:
            return
        raise ValueError("restored a stale permission")

    for i, text in enumerate(("IR ranking query", "IR ranking index", "IR infrared light"), 3):
        accept(core, text, f"v{i}")
    sample = post("compare_alias", **ref(edited))
    labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                   relevant="ranking" in h["text"]) for h in sample["additional"]]
    check(len(labels) == 4, "wrong training set")
    saved = post("save_alias", **ref(edited), labels=labels, sample_digest=sample["sample_digest"],
                 reason="owner assessment", confirmed=True)
    parent = post("goal_create", content="Review IR", reason="check ambiguity",
                  exit_rule="owner stops", confirmed=True)
    branch = post("goal_branch", **ref(parent), content="Review IR counterexamples",
                  reason="separate evidence", exit_rule="owner stops", confirmed=True)
    post("goal_exit", **ref(parent), reason="stop original only", confirmed=True)
    accept(core, "IR zebra", "v6")
    select = dict(goal=branch["id"], goal_digest=branch["entry_digest"], focus="IR")
    choice = post("next_example", **ref(saved), **select)
    hit = choice["candidate"]
    check(hit and hit["text"] == "IR zebra", "missing independent branch suggestion")
    updated = post("label_example", **ref(saved), **select, sample_digest=choice["sample_digest"],
                   **{k: hit[k] for k in ("task", "index", "artifact_digest")},
                   relevant=False, confirmed=True, reason="unrelated")
    draft = dict(operation="check_draft", draft="IR ranking today", **ref(updated))
    outcome = cognition.command(core.path, draft)
    bundle = dict(operation="note_bundle", refs=[ref(updated)], confirmed=True)
    excerpt = cognition.command(core.path, bundle)
    check("IR zebra" not in excerpt["payload"] and branch["id"] not in excerpt["payload"],
          "unexpected examples in excerpt")
    model = dialogue.permitted_models(core.path)[NEW]
    installation.set_permission(core, model["task"], model=NEW, receipt_digest=model["receipt_digest"],
                                allowed=False, confirmed=True)
    goals = post("goal_list")
    anchor = instance_archive.build(core.path.parent.parent, root / "learned")
    core = restore(root, root / "learned", anchor, "third")
    check(not dialogue.permitted_models(core.path), "a model was re-enabled")
    check(post("goal_list") == goals and cognition.read_entry(core.path, updated["id"]) == updated,
          "goal lineage or labels changed")
    check(cognition.command(core.path, draft) == outcome and cognition.command(core.path, bundle) == excerpt,
          "model removal changed the assessment or excerpt")
    post("goal_exit", **ref(branch), reason="stop branch", confirmed=True)
    denied(dict(operation="next_example", **ref(updated), **select))
    check(cognition.command(core.path, draft) == outcome, "goal exit also stopped the labels")
    stopped = post("stop_feedback", **ref(updated), confirmed=True, reason="retire examples")
    anchor = instance_archive.build(core.path.parent.parent, root / "stopped")
    core = restore(root, root / "stopped", anchor, "fourth")
    denied(draft)
    denied(dict(draft, **ref(stopped)))
    denied(bundle)
    historical = post("past_label", **ref(stopped), version=len(stopped["edits"]),
                      previous=updated["entry_digest"], position=4)
    check(historical["read_only"] and historical["citation"]["original"] == "IR zebra"
          and historical["relevant"] == updated["feedback"]["labels"][4]["relevant"],
          "retired sample could not be independently checked")
    denied(dict(draft, **ref(stopped)))
    check(len(post("goal_list")["goals"]) == 2 and
          all(g["status"] == "retired" for g in post("goal_list")["goals"]), "reactivated goal")
    check(not dialogue.permitted_models(core.path) and cognition.read_entry(core.path, stopped["id"]) == stopped,
          "lost independent retirement")
    print("R2_GROWTH_OK labels=5 goals_exited=2 engines_allowed=0 archive_cycles=4 inference=0")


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
    growth_after_upgrade(root, again, edited)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(Path(temp).resolve())
