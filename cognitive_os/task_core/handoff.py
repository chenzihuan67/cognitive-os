"""Neutral cross-account checkpoint handoff package for isolated task_core instances.

Contains only verifiable metadata, digests, completed evidence, pending task pool,
active leases, blockers, and next step. Never includes credentials, worker tickets,
session tokens, or private raw payloads. A successor account can recover safely
solely from tasks.sqlite3 + this verified package without the previous account's
final chat reply.
"""
import json
import re

from . import Core, check_hash, digest, inspection

SCHEMA = "cognitive-os-handoff:1"


def _canonical(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_package(path, *, revision_ref, blockers=(), next_step=""):
    if not isinstance(revision_ref, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", revision_ref):
        raise ValueError("invalid revision_ref")
    if not isinstance(blockers, (list, tuple)) or not all(isinstance(b, str) and b.strip() for b in blockers):
        raise ValueError("invalid blockers")
    if not isinstance(next_step, str):
        raise ValueError("invalid next_step")

    completed_evidence = []
    pending_pool = []
    with inspection.readonly(path) as db:
        owner, slots = db.execute("SELECT owner, slots FROM authority").fetchone()
        rows = db.execute("SELECT * FROM tasks ORDER BY rowid").fetchall()
        for row in rows:
            spec = json.loads(row["spec"])
            if digest(row["spec"].encode()) != row["fingerprint"]:
                raise ValueError("damaged task fingerprint")
            state = row["state"]
            if state == "accepted":
                art = Core._artifact(db, row["id"], row)
                rev = db.execute(
                    "SELECT reviewer, evidence_hash FROM reviews WHERE attempt=?",
                    (row["current_attempt"],),
                ).fetchone()
                completed_evidence.append({
                    "task": row["id"],
                    "workflow": row["workflow"],
                    "capability": spec["capability"],
                    "fingerprint": row["fingerprint"],
                    "input_hash": spec["input_hash"],
                    "attempt": row["current_attempt"],
                    "artifact_digest": art["digest"],
                    "review_digest": rev["evidence_hash"],
                    "reviewer": rev["reviewer"],
                })
            elif state not in ("failed", "cancelled"):
                pending_pool.append({
                    "task": row["id"],
                    "workflow": row["workflow"],
                    "capability": spec["capability"],
                    "state": state,
                    "fingerprint": row["fingerprint"],
                    "input_hash": spec["input_hash"],
                    "revision": row["revision"],
                    "current_attempt": row["current_attempt"],
                })
        active_leases = [
            dict(r) for r in db.execute(
                """SELECT l.resource, l.generation, l.attempt, a.task, a.node, a.phase
                FROM leases l JOIN attempts a ON a.id=l.attempt
                WHERE l.released IS NULL ORDER BY l.resource"""
            ).fetchall()
        ]
    body = {
        "schema": SCHEMA,
        "revision_ref": revision_ref,
        "owner": owner,
        "slots": slots,
        "unresolved": inspection.unresolved(path),
        "completed_evidence": completed_evidence,
        "pending_pool": pending_pool,
        "active_leases": active_leases,
        "blockers": list(blockers),
        "next_step": next_step,
    }
    return {**body, "package_digest": digest(_canonical(body))}


def verify_package(path, package):
    """Fail-closed verification of a neutral handoff package against live tasks.sqlite3."""
    if type(package) is not dict or "package_digest" not in package:
        raise ValueError("missing package_digest")
    claimed = package["package_digest"]
    check_hash(claimed)
    body = {k: v for k, v in package.items() if k != "package_digest"}
    if body.get("schema") != SCHEMA:
        raise ValueError("unsupported handoff schema")
    if digest(_canonical(body)) != claimed:
        raise ValueError("handoff package tampered")

    with inspection.readonly(path) as db:
        owner, slots = db.execute("SELECT owner, slots FROM authority").fetchone()
        if body.get("owner") != owner or body.get("slots") != slots:
            raise ValueError("handoff authority mismatch")
        for item in body["completed_evidence"]:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (item["task"],)).fetchone()
            if not row or row["state"] != "accepted":
                raise ValueError("claimed completed task not accepted in authority")
            spec = json.loads(row["spec"])
            art = Core._artifact(db, row["id"], row)
            if (row["fingerprint"] != item["fingerprint"]
                    or spec["input_hash"] != item["input_hash"]
                    or row["current_attempt"] != item["attempt"]
                    or art["digest"] != item["artifact_digest"]):
                raise ValueError("completed evidence mismatch")

        needs_stop = []
        resumable = []
        for item in body["pending_pool"]:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (item["task"],)).fetchone()
            if not row:
                raise ValueError("pending task missing in authority")
            if row["fingerprint"] != item["fingerprint"]:
                raise ValueError("pending task fingerprint mismatch")
            if row["state"] in ("unknown", "cancel_requested", "running", "admitted"):
                needs_stop.append(row["id"])
            elif row["state"] in ("waiting_authorization", "queued", "waiting_resource", "review"):
                resumable.append(row["id"])

    return {
        "verified": True,
        "unresolved": inspection.unresolved(path),
        "needs_stop_verification": needs_stop,
        "resumable_tasks": resumable,
        "completed_count": len(body["completed_evidence"]),
    }
