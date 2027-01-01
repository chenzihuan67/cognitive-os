"""Restore a real pre-cell-search label set and reject its JSON-only live match."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from cognitive_os import instance_archive
from cognitive_os.task_core import cognition, document_domain as docs
from tests.probe_v4_continuity import check, restore

BASE = "c352878c9767fb92afb85575cd45569566080293"


def seed(root):
    check(Path(docs.__file__).resolve().is_relative_to(root / "old"), "unexpected writer")
    from runpy import run_path
    case = run_path(str(Path(__file__).with_name("test_v4_retrieval.py")))["Retrieval"]()
    try:
        case.setUp()
        case.accept("definition", '信息检索 又称 "IR"')
        hit, = docs.search(case.core.path, '"IR"')
        rule = case.post(**dict(case.args, alias='"IR"', **{
            k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")}))
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            case.accept(f"doc{i}", f"IR,{text}", kind="csv")
        sample = case.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in sample["additional"]]
        check(len(labels) == 4, "missing legacy samples")
        saved = case.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                          reason="legacy fixture", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        draft = dict(operation="check_draft", draft='"IR" ranking', **ref)
        case.post(**draft)
        return dict(anchor=instance_archive.build(case.config.parent, root / "archive"), draft=draft, ref=ref)
    finally:
        case.doCleanups()


def run(root):
    old = root / "old"
    with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(["git", "archive", BASE]))) as archive:
        archive.extractall(old, filter="data")
    launcher = ("import sys, runpy, json, pathlib; sys.path.insert(0, '.'); "
                "print(json.dumps(runpy.run_path(sys.argv[1])['seed'](pathlib.Path(sys.argv[2]))))")
    fixture = json.loads(subprocess.check_output(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", launcher, str(Path(__file__).resolve()), str(root)],
        cwd=old, timeout=90))
    core = restore(root, root / "archive", fixture["anchor"], "copy")
    compare = dict(operation="compare_alias", **fixture["ref"])
    check(not cognition.command(core.path, compare)["additional"], "serialized quotes still matched")
    try:
        cognition.command(core.path, fixture["draft"])
    except ValueError as error:
        check(str(error) == "unbound saved label", "unexpected refusal")
    else:
        raise ValueError("invalid label reused")
    retired = cognition.command(core.path, dict(operation="stop_feedback", **fixture["ref"],
                                                reason="JSON-only", confirmed=True))
    check("feedback" not in retired and retired["edits"][-1]["feedback"]["method"] == "bigrams_v1",
          "legacy history not preserved")
    anchor = instance_archive.build(core.path.parent.parent, root / "renewed")
    again = restore(root, root / "renewed", anchor, "second")
    check(cognition.read_entry(again.path, retired["id"]) == retired, "lost retirement")
    print("TABLE_HISTORY_OK archived=4 false_matches=0 stale_trial=blocked retired=1")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        run(Path(tmp).resolve())
