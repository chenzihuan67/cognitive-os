"""Owner-only, synthetic re-proposal. Never copies a live state database or grants."""
import json

from ..instance_archive import location
from ..studio import canonical, require
from ..vault_cli import disjoint
from .archive_evidence import inspect
from .owner import log, sha
from .report_evidence import checksum, identifier

PROFILE = "synthetic-report-reproposal:1"


def plan(archive, anchor):
    """Read a trusted cold archive; expose choices without activating or granting."""
    evidence = inspect(archive, anchor, include_candidates=True)
    blockers = []
    if not evidence["recorded_stopped"]:
        blockers.append("source_not_recorded_stopped")
    if evidence["recorded_stopped"] and not evidence["recorded_stop_witness"]:
        blockers.append("source_stop_witness_missing")
    if evidence["unresolved_effects"]:
        blockers.append("source_unresolved_effects")
    if evidence["request_counts"].get("pending"):
        blockers.append("source_pending_requests")
    eligible = evidence["candidates"] if not blockers else []
    eligible_ids = {c["source_task"] for c in eligible}
    # Review, accepted, cancelled, failed, and unknown remain history only.
    retained = [dict(source_task=t["task_id"],state=t["state"],coverage=t["coverage"])
                for t in evidence["tasks"] if t["task_id"] not in eligible_ids]
    return dict(format=1, mode=PROFILE, archive_sha256=anchor, source_instance=evidence["instance"],
                source_project=evidence["project"], blockers=blockers, candidates=eligible,
                history_only=retained, authority="none", activated=False,
                live_source_verified=False, runtime_restorable=False)


def request_id(identity, source, key):
    # One source task in one destination, not one request per archive or retry.
    # This provides local idempotency only, not global exactly-once execution.
    return sha([PROFILE,identity,source,key])[:32]


def repropose(owner, archive, anchor, source_tasks):
    """Register 1–5 selected fixed reports as new pending requests, atomically.

    Re-check the archive rather than accepting a caller-supplied plan. No prior
    permissions, request/session secrets, task state, or outputs are imported.
    """
    require(type(source_tasks) in (tuple,list) and 1 <= len(source_tasks) <= 5
            and all(identifier(x) for x in source_tasks)
            and len(set(source_tasks)) == len(source_tasks), "explicit unique 1–5 source tasks required")
    archive = location(archive)
    require(disjoint(archive,owner.app.root), "archive and destination overlap")
    value = plan(archive,anchor)
    require(not value["blockers"], "resolve source archive blockers")
    require(owner.identity != value["source_instance"] and owner.project != value["source_project"],
            "distinct destination identity and project required")
    candidates = {c["source_task"]:c for c in value["candidates"]}
    require(all(k in candidates for k in source_tasks), "source task not eligible")
    with owner.lock, owner.app.transaction() as db:
        require(not owner.closed and not owner.stopped
                and not db.execute("SELECT 1 FROM tasks WHERE state IN ('running','unknown')").fetchone()
                and not db.execute("SELECT 1 FROM requests WHERE status IN ('unknown','executing')").fetchone(),
                "destination unavailable or unresolved")
        require([tuple(r) for r in db.execute("SELECT identity,project FROM manager")] ==
                [(owner.identity,owner.project)], "destination identity changed")
        records = []
        for key in source_tasks:
            candidate = candidates[key]
            new = request_id(owner.identity,value["source_instance"],key)
            require(new != key, "request identity collision")
            args = dict(project_id=owner.project,request_id=new,kind="report",
                        typed_payload=dict(sample=candidate["sample"]))
            lineage = dict(profile=PROFILE,source_instance=value["source_instance"],
                           source_project=value["source_project"],archive_sha256=anchor,**candidate)
            prior = db.execute("SELECT tool,args,status FROM requests WHERE id=?",(new,)).fetchone()
            events = db.execute("SELECT detail FROM journal WHERE action='migration_proposed' AND target=?",
                                (new,)).fetchall()
            if prior:
                require(len(events) == 1 and prior["tool"] == "task_propose"
                        and prior["args"] == canonical(args), "request collision")
                old = json.loads(events[0][0])
                require(type(old) is dict and old.keys() == lineage.keys() and checksum(old["archive_sha256"])
                        and all(old[k] == lineage[k] for k in lineage if k != "archive_sha256"),
                        "source lineage conflict")
                records.append(dict(source_task=key,request_id=new,status=prior["status"],
                                    created=False,archive_sha256=old["archive_sha256"]))
            else:
                require(not events and not db.execute("SELECT 1 FROM tasks WHERE id=?",(new,)).fetchone(),
                        "incomplete migration lineage")
                owner._register_pending(db,"task_propose",args)
                log(db,"migration_proposed",new,canonical(lineage))
                records.append(dict(source_task=key,request_id=new,status="pending",
                                    created=True,archive_sha256=anchor))
    return dict(results=records, imported_authority=False, auto_approved=False,
                auto_dispatched=False, auto_accepted=False, authority="none")
