"""Rehearse an anchored task-core restore in a disposable sibling. Never start a service."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from cognitive_os import instance_archive as archive
from cognitive_os.task_core import check_hash, cognition, document_domain as docs, inspection, results, writing


def growth_counts(entries):
    """Count validated decisions without copying private terms, identifiers or timestamps."""
    steps = dict.fromkeys(("create", "branch", "edit", "restore", "exit"), 0)
    kinds = dict.fromkeys(cognition.KINDS, 0)
    states = dict.fromkeys(cognition.STATUSES, 0)
    feedback = dict(active_sets=0, active_labels=0, inactive_sets=0, historical_sets=0)
    edits = changes = reserved_exits = 0
    for entry in entries:
        if entry["kind"] == "owner_goal":
            for step in entry["goal_history"]:
                steps[step["action"]] += 1
            continue
        kinds[entry["kind"]] += 1
        states[entry["status"]] += 1
        changes += len(entry.get("status_history", []))
        history = entry.get("edits", [])
        edits += len(history)
        reserved_exits += int(len(history) == 33)
        feedback["historical_sets"] += sum("feedback" in prior for prior in history)
        if "feedback" in entry:
            if entry["status"] == "active":
                feedback["active_sets"] += 1
                feedback["active_labels"] += len(entry["feedback"]["labels"])
            else:
                feedback["inactive_sets"] += 1
    return dict(goal_steps=steps, kinds=kinds, states=states, edits=edits,
                status_changes=changes, feedback=feedback, reserved_exits=reserved_exits)


def execution_counts(db):
    """A consistent rescue copy may still contain work that must not be replayed."""
    stops = dict.fromkeys(("not_sent", "driver_completed", "owner_verified_stop", "parser_rejected"), 0)
    for source, count in db.execute("SELECT source,count(*) FROM stops GROUP BY source"):
        if source not in stops:
            raise ValueError("unexpected stop type")
        stops[source] = count
    active = db.execute("SELECT count(*) FROM attempts WHERE ended IS NULL").fetchone()[0]
    held = db.execute("SELECT count(*) FROM leases WHERE released IS NULL").fetchone()[0]
    attempts = db.execute("SELECT count(*) FROM attempts").fetchone()[0]
    if attempts != active + sum(stops.values()) or bool(active) != bool(held):
        raise ValueError("unverified execution counts")
    return dict(attempts=attempts, stops=stops, unresolved_attempts=active,
                held_leases=held, needs_stop_verification=bool(active))


def counts(path):
    with inspection.readonly(path) as db:
        execution = execution_counts(db)
        by_state = dict(db.execute("SELECT state,count(*) FROM tasks GROUP BY state"))
        if not set(by_state) <= set(inspection.STATES):
            raise ValueError("unexpected task state")
        writings, _ = writing.history(db, path)
        tables = results.history(db, path, verify=True)
        modes = {mode: dict(total=0, cleared=0, owner_refused=0, parser_rejected=0, refused_cleared=0)
                 for mode in docs.RETENTION_MODES}
        retired = abstracts = 0
        for row in db.execute("SELECT * FROM tasks WHERE workflow=?", (docs.FLOW,)):
            record = docs.read_record(db, path, row, json.loads(row["spec"]))
            retired += int(record.get("study_retired", False))
            cleared = record["originals_cleared"]
            abstracts += int(cleared and "abstract_note" in record)
            group = modes[record["retention"]]
            group["total"] += 1
            group["cleared"] += int(cleared)
            if "refused_digest" in record:
                group["parser_rejected" if record["parser_rejected"] else "owner_refused"] += 1
                group["refused_cleared"] += int(cleared)
    entries = cognition.list_entries(path)
    goals = [e for e in entries if e["kind"] == "owner_goal"]

    def versions(items):
        return dict(total=len(items), withdrawn=sum(v["withdrawn"] for v in items.values()))

    return dict(tasks=by_state, execution=execution, writing=versions(writings), csv=versions(tables),
                documents=sum(g["total"] for g in modes.values()), document_modes=modes,
                cleared=sum(g["cleared"] for g in modes.values()),
                retired_studies=retired, study_abstracts=abstracts,
                goals=len(goals), retired_goals=sum(g["status"] == "retired" for g in goals),
                other_entries=len(entries)-len(goals), growth=growth_counts(entries))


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
