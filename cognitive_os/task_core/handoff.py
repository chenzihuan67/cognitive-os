"""Neutral cross-account checkpoint handoff package for isolated task_core instances.

Contains only verifiable metadata, digests, completed evidence, pending task pool,
active leases, blockers, and next step. Never includes credentials, worker tickets,
session tokens, or private raw payloads. A successor account can recover safely
solely from tasks.sqlite3 + this verified package without the previous account's
final chat reply.
"""
from functools import cache
from hashlib import sha256
import json
import re
import time

from . import check_hash, digest, inspection

SCHEMA = "cognitive-os-handoff:3"


def _canonical(body):
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_package(path, *, revision_ref, blockers=(), next_step=""):
    package, _ = _snapshot(path, revision_ref=revision_ref, blockers=blockers, next_step=next_step)
    return package


def _next_action(db, row, spec, now, current_pin):
    state = row["state"]
    if state in inspection.ACTIVE:
        return "needs_stop_verification"
    if state == "review":
        return "needs_review"
    if spec["deadline"] <= now:
        return "expired_tasks"
    if state == "waiting_authorization":
        return "needs_authorization"
    grant = db.execute("SELECT valid_until,fingerprint,node,pin FROM grants WHERE task=? AND revision=?",
                       (row["id"], row["revision"])).fetchone()
    if (state not in ("queued", "waiting_resource") or row["revoked"] or not grant
            or grant["fingerprint"] != row["fingerprint"] or grant["valid_until"] <= now):
        return "needs_authorization"
    # Like expiry, a driver replacement changes the live projection, never
    # the sender's sealed metadata. Other nodes have their own driver checks.
    from . import local
    if (grant["node"] == local.NODE and spec["capability"] == local.CAPABILITY
            and grant["pin"] != current_pin()):
        return "needs_authorization"
    deps = set(spec["dependencies"])
    if spec["parent"]:
        deps.add(spec["parent"])
    for dep in deps:
        prior = db.execute("SELECT state,workflow FROM tasks WHERE id=?", (dep,)).fetchone()
        if not prior or prior["state"] != "accepted" or prior["workflow"] != row["workflow"]:
            return "blocked_dependencies"
    return "resumable_tasks"


def authority_digest(db):
    # Stream canonical rows with table boundaries. Only the aggregate digest
    # leaves this process, never worker hashes, private input refs or sessions.
    authority = sha256()
    for table, order in (("workflows", "id"), ("tasks", "rowid"), ("grants", "task,revision"),
                         ("attempts", "id"), ("artifacts", "attempt"), ("reviews", "attempt"),
                         ("stops", "attempt"), ("leases", "resource,generation"), ("events", "seq")):
        authority.update(_canonical(table) + b"\n")
        for record in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            authority.update(_canonical(tuple(record)) + b"\n")
    return authority.hexdigest()


def _snapshot(path, *, revision_ref, blockers, next_step, action_filter=None):
    if not isinstance(revision_ref, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", revision_ref):
        raise ValueError("invalid revision_ref")
    if not isinstance(blockers, (list, tuple)) or not all(isinstance(b, str) and b.strip() for b in blockers):
        raise ValueError("invalid blockers")
    if not isinstance(next_step, str):
        raise ValueError("invalid next_step")

    completed_evidence = []
    pending_pool = []
    actions = {k: [] for k in ("needs_stop_verification", "needs_review", "expired_tasks",
                                "needs_authorization", "blocked_dependencies", "resumable_tasks")}
    with inspection.readonly(path) as db:
        owner, slots = db.execute("SELECT owner, slots FROM authority").fetchone()
        unresolved = inspection.unresolved_snapshot(path, db)
        from .nodes import budget_entries
        budget_entries(db)
        authority = authority_digest(db)
        from . import archive, dialogue, document_domain, installation, local, projects
        projects.verified_flows(db)
        @cache
        def catalog_permissions():
            return installation.permission_snapshot(path, db)

        def transferable(task):
            # Exact-tag permissions exist only on the live bridge. A neutral
            # successor never inherits them, even with the same model bytes.
            turn = dialogue.read_turn(db, path, task["id"])
            if ":" in turn["model"]:
                return False
            grant = db.execute("SELECT node,pin FROM grants WHERE task=? AND revision=?",
                               (task["id"], task["revision"])).fetchone()
            record = catalog_permissions().get(turn["model"])
            return (grant["node"] == dialogue.NODE and grant["pin"] == turn["pin"]
                    and record and record["allowed"] and turn["generation"]
                    and record.get("generation") == turn["generation"]
                    and record["receipt_digest"] == turn["model_receipt"])

        current_pin = cache(local.pin)  # read at most once for this snapshot
        now = time.time()
        for row in db.execute("SELECT * FROM tasks ORDER BY rowid"):
            # A fresh package digest binds even a damaged ledger. Validate all
            # task histories before offering any successor a resumption list.
            decisions = archive.validate_task(db, row, owner, slots)
            spec = json.loads(row["spec"])
            state = row["state"]
            if state == "accepted":
                # The final accepted review binds the current artifact and owner.
                rev = decisions[-1]
                completed_evidence.append({
                    "task": row["id"],
                    "workflow": row["workflow"],
                    "capability": spec["capability"],
                    "fingerprint": row["fingerprint"],
                    "input_hash": spec["input_hash"],
                    "attempt": row["current_attempt"],
                    "artifact_digest": rev["digest"],
                    "review_digest": rev["evidence_hash"],
                    "reviewer": owner,
                })
            elif state not in ("failed", "cancelled"):
                # Scoped callers need the entire ledger seal but must
                # not open other workflows' inputs to project unused candidates.
                if action_filter is None or action_filter(row):
                    action = _next_action(db, row, spec, now, current_pin)
                    if action == "resumable_tasks" and row["workflow"] == dialogue.FLOW and not transferable(row):
                        action = "needs_authorization"
                    if action == "resumable_tasks" and row["workflow"] == document_domain.FLOW:
                        # Re-read the bound envelope and parser grant in this snapshot.
                        # A matching pin does not grant access to a host's binary offers.
                        doc = document_domain.read_record(db, path, row, spec)
                        if doc["approved_pin"] != doc["pin"]:
                            action = "needs_authorization"
                    if (action == "resumable_tasks" and row["workflow"] == installation.FLOW
                            and spec["capability"] == installation.CAPABILITY):
                        install = installation.read_record(db, path, row, spec)
                        if install["approved_pin"] != install["pin"]:
                            action = "needs_authorization"
                    actions[action].append(row["id"])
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
        "unresolved": unresolved,
        "authority_digest": authority,
        "completed_evidence": completed_evidence,
        "pending_pool": pending_pool,
        "active_leases": active_leases,
        "blockers": list(blockers),
        "next_step": next_step,
    }
    return {**body, "package_digest": digest(_canonical(body))}, actions


def verify_package(path, package, *, expected_revision=None):
    """Fail-closed verification of a neutral handoff package against live tasks.sqlite3."""
    return _verify_package(path, package, expected_revision, None)


def _verify_package(path, package, expected_revision, action_filter):
    if type(package) is not dict or "package_digest" not in package:
        raise ValueError("missing package_digest")
    claimed = package["package_digest"]
    check_hash(claimed)
    body = {k: v for k, v in package.items() if k != "package_digest"}
    if body.get("schema") != SCHEMA:
        raise ValueError("unsupported handoff schema")
    if digest(_canonical(body)) != claimed:
        raise ValueError("handoff package tampered")

    if expected_revision is not None and body.get("revision_ref") != expected_revision:
        raise ValueError("handoff revision conflict")
    current, actions = _snapshot(path, revision_ref=body.get("revision_ref"),
                                 blockers=body.get("blockers"), next_step=body.get("next_step"),
                                 action_filter=action_filter)
    if _canonical(current) != _canonical(package):
        raise ValueError("stale or incomplete handoff")
    return _projection(current, actions, expected_revision is not None)


def local_summary(path, *, revision_ref):
    """Project the default package and live action classes from one read transaction."""
    current, actions = _snapshot(path, revision_ref=revision_ref, blockers=(), next_step="")
    return dict(_projection(current, actions, False), verified=False,
                package_digest=current["package_digest"], revision_ref=revision_ref, read_only=True)


def _checked_snapshot(path, revision_ref, package_digest):
    check_hash(package_digest)
    if type(revision_ref) is not str or not re.fullmatch("[a-f0-9]{40}", revision_ref):
        raise ValueError("full revision reference required")
    current, actions = _snapshot(path, revision_ref=revision_ref, blockers=(), next_step="")
    if current["package_digest"] != package_digest:
        raise ValueError("unknown or changed handoff")
    return current, actions


def check_local_package(path, *, revision_ref, package_digest):
    """Recheck a default package made by this host without transmitting the entire pool."""
    current, actions = _checked_snapshot(path, revision_ref, package_digest)
    return dict(_projection(current, actions, True), package_digest=package_digest,
                revision_ref=revision_ref, read_only=True)


EVIDENCE_PAGE = 8


def check_evidence(path, *, revision_ref, package_digest, page, confirmed, closed=False):
    """Owner-triggered local recheck of one page. No evidence bytes or ids leave this process."""
    from . import archive, integer, projects
    if confirmed is not True:
        raise PermissionError("explicit local evidence read required")
    integer(page)
    current, actions = _checked_snapshot(path, revision_ref, package_digest)
    if type(closed) is not bool:
        raise ValueError("unexpected evidence scope")
    states = ("failed", "cancelled") if closed else ("accepted", "review")
    outcomes = dict(failed=0, cancelled=0)
    sources = dict(no_attempt=0, not_sent=0, owner_verified_stop=0, parser_rejected=0, driver_completed=0)
    with inspection.readonly(path) as db:
        # Rebuild the digest against this exact read snapshot, including
        # grants, leases and events outside the requested page.
        if authority_digest(db) != current["authority_digest"]:
            raise ValueError("authority changed before evidence check")
        owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
        scopes = {projects.flow(r[0]) for r in db.execute(
            "SELECT project FROM workflows WHERE goal_ref=?", (projects.GOAL,))}
        total = db.execute("SELECT count(*) FROM tasks WHERE state IN (?,?)", states).fetchone()[0]
        pages = (total + EVIDENCE_PAGE - 1) // EVIDENCE_PAGE
        if page > (max(1, pages) if closed else pages):
            raise ValueError("evidence page unavailable")
        checked = domain = 0
        for row in db.execute("""SELECT * FROM tasks WHERE state IN (?,?)
                                 ORDER BY rowid LIMIT ? OFFSET ?""", (*states, EVIDENCE_PAGE, (page-1)*EVIDENCE_PAGE)):
            archive.validate_task(db, row, owner, slots)
            domain += int(archive.validate_domain(db, row, path, scopes))
            if closed:
                outcomes[row["state"]] += 1
                attempt = row["current_attempt"]
                source = db.execute("SELECT source FROM stops WHERE attempt=?", (attempt,)).fetchone()
                sources[source[0] if attempt else "no_attempt"] += 1
            checked += 1
        if checked != min(EVIDENCE_PAGE, total-(page-1)*EVIDENCE_PAGE):
            raise ValueError("stale page")
    check_local_package(path, revision_ref=revision_ref, package_digest=package_digest)
    return dict(package_digest=package_digest, page=page, pages=pages, total=total, checked=checked,
                domain=domain, ledger_only=checked-domain, read_only=True,
                **(dict(outcomes=outcomes, latest_stop=sources) if closed else {}))


def _projection(current, actions, revision_matched):
    # Caller-supplied prose is advisory only. Verification is neither an
    # execution grant nor proof of authorship or a check of a Git server.
    # Candidates still require live driver, domain, budget, and resource checks.
    return {
        "verified": True,
        "revision_verified": revision_matched,
        "unresolved": current["unresolved"],
        **actions,
        "completed_count": len(current["completed_evidence"]),
    }
