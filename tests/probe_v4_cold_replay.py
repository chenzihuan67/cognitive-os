"""Rehearse an anchored task-core restore in a disposable sibling. Never start a service."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from cognitive_os import instance_archive as archive
from cognitive_os.task_core import check_hash, cognition, document_domain as docs, inspection, results, writing


def counts(path):
    with inspection.readonly(path) as db:
        by_state = dict(db.execute("SELECT state,count(*) FROM tasks GROUP BY state"))
        if not set(by_state) <= set(inspection.STATES):
            raise ValueError("unexpected task state")
        writings, _ = writing.history(db, path)
        tables = results.history(db, path, verify=True)
        documents = []
        retired = 0
        for row in db.execute("SELECT * FROM tasks WHERE workflow=?", (docs.FLOW,)):
            record = docs.read_record(db, path, row, json.loads(row["spec"]))
            retired += int(record.get("study_retired", False))
            documents.append((record["originals_cleared"], "abstract_note" in record))
    entries = cognition.list_entries(path)
    goals = [e for e in entries if e["kind"] == "owner_goal"]

    def versions(items):
        return dict(total=len(items), withdrawn=sum(v["withdrawn"] for v in items.values()))

    return dict(tasks=by_state, writing=versions(writings), csv=versions(tables),
                documents=len(documents), cleared=sum(clear for clear, _ in documents),
                retired_studies=retired, study_abstracts=sum(clear and note for clear, note in documents),
                goals=len(goals), retired_goals=sum(g["status"] == "retired" for g in goals),
                other_entries=len(entries)-len(goals))


def rehearse(package, anchor):
    check_hash(anchor)
    package = archive.location(package)
    inventory = archive.checked(package, anchor)
    if archive.TASK_CORE not in inventory:
        raise ValueError("task authority missing")
    with TemporaryDirectory(dir=package.parent) as tmp:
        restored = Path(tmp) / "restored"
        if archive.build(package, restored, anchor) != anchor:
            raise ValueError("restored anchor changed")
        observed = counts(restored / "data" / archive.TASK_CORE)
        for root in (restored, package):
            if archive.checked(root, anchor) != inventory:
                raise ValueError("archive changed")
    return dict(activated=False, restored_copy_checked=True, counts=observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--offline-research-copy", action="store_true", required=True)
    parser.add_argument("package", type=Path)
    parser.add_argument("anchor")
    args = parser.parse_args()
    try:
        report = rehearse(args.package, args.anchor)
    except Exception:
        print("未通过冷备恢复核对。请检查独立摘要、副本完整性、可用空间与任务状态。", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
