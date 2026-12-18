"""Read-only coverage of a trusted cold synthetic lab archive, never a restore."""
from collections import Counter
from contextlib import closing
import json
from pathlib import PurePosixPath, PureWindowsPath
import sqlite3

from ..instance_archive import checked, inventory, location
from ..studio import canonical, check, require
from .contract import MUTATIONS, SCHEMAS, VERSION, valid
from .report_evidence import (SAMPLES, approved_report, capsule, checksum, context,
                              event, identifier, positive, report_spec, sha)
from .transport import unique

DATABASE = ".cognitive-os/studio.sqlite3"
TABLES = {"projects", "tasks", "events", "manager", "requests", "lessons", "journal", "health"}
STATES = {"pending", "executing", "ok", "denied", "unknown", "failed"}


def requests(db, identity, project):
    rows = {}
    for row in db.execute("SELECT * FROM requests"):
        args = json.loads(row["args"], object_pairs_hook=unique)
        tool, key, status = row["tool"], row["id"], row["status"]
        require(tool in MUTATIONS and valid(SCHEMAS[tool], args) and args["request_id"] == key
                and row["args"] == canonical(args) and identifier(row["session"]) and positive(row["expires"])
                and status in STATES, "invalid request record")
        require(row["binding"] == sha([VERSION, identity, row["session"], tool, args, row["expires"]]),
                "request binding mismatch")
        require(tool != "task_propose" or args["project_id"] == project, "foreign proposal")
        rows[key] = (row, args)
    return rows


def coverage(db, identity, *, include_candidates=False, include_lessons=False):
    require(db.execute("PRAGMA user_version").fetchone()[0] == 1
            and [tuple(r) for r in db.execute("PRAGMA integrity_check")] == [("ok",)]
            and not db.execute("PRAGMA foreign_key_check").fetchone(), "Studio database integrity failure")
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    require(TABLES <= names <= TABLES | {"resource"}, "unsupported lab schema")
    managers = db.execute("SELECT identity,project,stopped FROM manager").fetchall()
    require(len(managers) == 1 and managers[0]["identity"] == identity
            and identifier(managers[0]["project"]) and managers[0]["stopped"] in (0, 1),
            "archive identity mismatch")
    project, stopped = managers[0]["project"], bool(managers[0]["stopped"])
    require([tuple(r) for r in db.execute("SELECT id,title,closed FROM projects")] == [(project,"Synthetic",0)],
            "unsupported project scope")
    records = requests(db, identity, project)
    results = []
    candidates = []
    for task in db.execute("SELECT * FROM tasks ORDER BY id"):
        key, state = task["id"], task["state"]
        require(identifier(key) and task["project"] == project and key in records, "foreign task")
        row, args = records[key]
        require(row["tool"] == "task_propose", "missing report proposal")
        sample = args["typed_payload"]["sample"]
        spec = check(task)
        require(task["spec"] == canonical(spec), "noncanonical report spec")
        report_spec(spec, project, key, sample)
        require(task["input"] == SAMPLES[sample], "non-synthetic or unavailable input")
        event(db, key, "queued", task["fingerprint"])
        # Outstanding effects remain outstanding; do not reconcile, re-grant, or execute.
        if row["status"] != "ok":
            require(state == "queued" and row["status"] in ("unknown","executing"),
                    "task has no matching approval receipt")
            item = dict(task_id=key, state=state, coverage="unresolved_proposal")
        elif state == "accepted":
            value = capsule(db, project, key)
            item = dict(task_id=key, state=state, coverage=value["verification_kind"],
                        output_sha256=value["output_sha256"])
        elif state == "review":
            value = context(db, project, key, state)
            item = dict(task_id=key, state=state, coverage="result_semantics_only",
                        output_sha256=value["output_sha256"])
        elif state == "queued":
            _, _, _, _, _, _, _, revision = approved_report(db, project, key, state)
            if include_candidates and task["output"] is None and task["hash"] is None and not db.execute(
                    "SELECT 1 FROM journal WHERE target=? AND action='dispatch_attempt'", (key,)).fetchone():
                candidates.append(dict(source_task=key, sample=sample, source_revision=revision,
                                       spec_sha256=task["fingerprint"]))
            item = dict(task_id=key, state=state, coverage="historical_approval_only")
        else:
            item = dict(task_id=key, state=state, coverage="registration_only")
        results.append(item)
    task_ids = {r["task_id"] for r in results}
    require(all(row["tool"] != "task_propose" or row["status"] != "ok" or key in task_ids
                for key, (row, _) in records.items()), "missing approved task")
    counts = dict(Counter(r["state"] for r in results))
    statuses = dict(Counter(row["status"] for row, _ in records.values()))
    value = dict(instance=identity, project=project, recorded_stopped=stopped,
                task_counts=counts, request_counts=statuses, tasks=results,
                unresolved_effects=bool(counts.get("unknown") or counts.get("running")
                                        or statuses.get("unknown") or statuses.get("executing")),
                pending_owner_review=bool(statuses.get("pending") or counts.get("review")))
    if include_candidates:
        stop_event = db.execute("SELECT action FROM journal WHERE target=? AND action IN ('stop','resume') "
                                "ORDER BY seq DESC LIMIT 1",(identity,)).fetchone()
        value["recorded_stop_witness"] = bool(stop_event and stop_event[0] == "stop")
        value["candidates"] = candidates
    if include_lessons:
        from .lesson_evidence import inspect_all
        value["lessons"] = inspect_all(db,project)
    return value


def inspect(archive, anchor, *, include_candidates=False, include_lessons=False):
    """Check cold bytes and report coverage, independently of source or live session.

    The caller must retain the anchor independently and ensure the trusted copy
    has no concurrent writers. Non-report tables are not semantically certified.
    """
    require(checksum(anchor), "independent archive SHA-256 required")
    archive = location(archive)
    files = checked(archive, anchor)
    root = archive / "data"
    require(all(files.get(k) is not None for k in ("butler.lab","instance.toml",DATABASE)),
            "not a Butler lab archive")
    require(files["butler.lab"][0] <= 16384
            and (root/"instance.toml").read_bytes() == b"schema_version = 1\n", "unsupported lab marker")
    try:
        marker = json.loads((root/"butler.lab").read_bytes(), object_pairs_hook=unique)
        require(type(marker) is list and len(marker) == 2 and type(marker[0]) is str
                and identifier(marker[1]), "invalid lab marker")
        require(any(p.is_absolute() and p.name.startswith("butler-lab-")
                    for p in (PurePosixPath(marker[0]),PureWindowsPath(marker[0]))), "invalid source marker")
        with closing(sqlite3.connect((root/DATABASE).as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            value = coverage(db, marker[1], include_candidates=include_candidates, include_lessons=include_lessons)
    except (sqlite3.Error, KeyError, TypeError, AttributeError, UnicodeError, RecursionError) as exc:
        raise ValueError("invalid Butler archive evidence") from exc
    require(inventory(root) == files, "archive changed during inspection")
    return dict(value, format=1, mode="synthetic-lab-report-coverage", sha256=anchor,
                activated=False, authority="none", runtime_restorable=False,
                full_semantic_verification=False)
