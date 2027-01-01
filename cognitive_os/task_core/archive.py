"""Semantic checks on a cold, immutable copy. Never open an executable Core."""
import json
import sqlite3

from . import Core, RESOURCES, Request, check_hash, digest, identifier, integer
from .inspection import ACTIVE, STATES, verify


def require(condition):
    if not condition:
        raise ValueError("inconsistent task archive")


def validate(db, path):
    """Check more than SQLite integrity: an orphaned operation must stay protected."""
    from .inspection import cleanup_pending
    verify(db)
    require(not cleanup_pending(db))
    old = db.row_factory
    db.row_factory = sqlite3.Row
    try:
        owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
        from . import projects
        project_flows = set()
        for project, in db.execute("SELECT project FROM workflows WHERE goal_ref=?", (projects.GOAL,)):
            project_flows.add(projects.flow(project))
            current = projects.summary(db, project)
            projects.verify_seals(db, current)
        for row in db.execute("SELECT * FROM tasks"):
            validate_task(db, row, owner, slots)
            validate_domain(db, row, path, project_flows)
        validate_install_permissions(db, path)
        from . import cognition, results, writing
        writing.history(db, path)
        results.history(db, path, verify=True)
        cognition.verify_archive(db, path)
        from .nodes import budget_entries
        budget_entries(db)
        require(not db.execute("""SELECT 1 FROM leases l JOIN attempts a ON a.id=l.attempt
                    WHERE (l.released IS NULL) != (a.ended IS NULL) OR l.generation<1 LIMIT 1""").fetchone())
        require(not db.execute("""SELECT 1 FROM events e JOIN attempts a ON e.attempt=a.id
                    WHERE e.task!=a.task LIMIT 1""").fetchone())
    except (OSError, KeyError, TypeError, AttributeError, PermissionError, OverflowError) as exc:
        raise ValueError("damaged task archive") from exc
    finally:
        db.row_factory = old


def validate_domain(db, row, path, project_flows):
    """Recheck available domain evidence on the caller's snapshot. Never return private bytes."""
    from . import cpu, dialogue, installation, document_domain
    if row["workflow"] == cpu.FLOW or row["workflow"] in project_flows:
        validate_difference(db, row, path)
    elif row["workflow"] == installation.FLOW:
        validate_install(db, row, path)
    elif row["workflow"] == dialogue.FLOW:
        turn = dialogue.read_turn(db, path, row["id"])
        if turn.get("context_digest") is not None:
            history = dialogue.context_messages(path, turn, db=db)
            require(digest(json.dumps(history, sort_keys=True).encode()) == turn["context_digest"])
        # Refusals are not visible as accepted replies, but any original
        # still tracked by an artifact must match its recorded digest.
        for art in db.execute("SELECT * FROM artifacts WHERE task=?", (row["id"],)):
            require(art["artifact_ref"] == art["attempt"])
            dialogue._read(dialogue._obj_path(path, "replies", art["attempt"]), art["digest"])
    elif row["workflow"] == document_domain.FLOW:
        record = document_domain.read_record(db, path, row, json.loads(row["spec"]))
        require(not record["clearance_pending"])
        # read_record verifies the visible result or its committed clearance.
        # A refused result is hidden but still belongs to the cold copy.
        for art in db.execute("SELECT * FROM artifacts WHERE task=?", (row["id"],)):
            require(art["artifact_ref"] == art["attempt"])
            if (art["attempt"] == row["current_attempt"]
                    and (row["state"] in ("review", "accepted") or (
                        record["originals_cleared"] and record.get("refused_digest") == art["digest"]))):
                continue
            document_domain._read(document_domain._obj_path(path, "outputs", art["attempt"]),
                                  art["digest"])
    else:
        return False
    return True


def _attempt_history(db, row, attempt, stop, review):
    """Check the lifecycle projection even when the latest result was refused or withdrawn."""
    trail = [tuple(r) for r in db.execute("""SELECT kind,receipt_ref FROM events
        WHERE task=? AND attempt=? AND kind IN ('admitted','running','unknown','revoked',
        'cancel_requested','cancelled','driver_completed','owner_verified_stop','parser_rejected',
        'not_sent','review','accepted','failed') ORDER BY seq""", (row["id"], attempt["id"]))]
    phase = attempt["phase"]
    expected = [("admitted", None)]
    sent = attempt["session_ref"] is not None
    if sent:
        expected.append(("running", None))
    cancelled = phase in ("cancelled", "cancel_requested")
    if phase == "unknown" or (stop and stop["source"] == "owner_verified_stop" and not cancelled):
        expected.append(("unknown", None))
    if cancelled:
        if sent and trail[2:3] == [("unknown", None)]:
            expected.append(("unknown", None))
        expected.append(("revoked", None))
        if sent:
            expected.append(("cancel_requested", None))
    if stop:
        expected.extend([(stop["source"], stop["evidence_hash"]), (phase, None)])
    if review:
        expected.append((review["verdict"], review["digest"]))
    if row["state"] == "cancelled" and row["current_attempt"] == attempt["id"] and not cancelled:
        # Owner withdrew after failure, rejection, or return of an unreviewed result.
        expected.extend([("revoked", None), ("cancelled", None)])
    require(trail == expected)


def validate_task(db, row, owner, slots):
    task = identifier(row["id"])
    identifier(row["request"])
    state = row["state"]
    require(state in STATES and row["revoked"] == int(state in ("cancel_requested", "cancelled")))
    spec = json.loads(row["spec"])
    spec["dependencies"] = tuple(spec["dependencies"])
    request = Request(**spec)
    require(request.encode() == row["spec"] and digest(row["spec"].encode()) == row["fingerprint"])
    require(request.workflow == row["workflow"])
    prerequisites = request.dependencies + (() if request.parent is None else (request.parent,))
    if prerequisites:
        first = db.execute("SELECT min(seq) FROM events WHERE task=? AND kind='admitted'", (task,)).fetchone()[0]
        for dep in dict.fromkeys(prerequisites):
            parent = db.execute("SELECT * FROM tasks WHERE id=? AND workflow=? AND rowid < "
                                "(SELECT rowid FROM tasks WHERE id=?)", (dep, request.workflow, task)).fetchone()
            require(parent)
            # Waiting tasks may still be blocked. An admitted task must have
            # seen every accepted result before its very first attempt.
            if first is not None:
                require(parent["state"] == "accepted")
                result = Core._artifact(db, dep, parent)
                require(db.execute("""SELECT 1 FROM events WHERE task=? AND attempt=?
                    AND kind='accepted' AND receipt_ref=? AND seq < ?""",
                    (dep, parent["current_attempt"], result["digest"], first)).fetchone())
    grants = db.execute("SELECT * FROM grants WHERE task=? ORDER BY revision", (task,)).fetchall()
    require(len(grants) == row["revision"])
    for revision, grant in enumerate(grants, start=1):
        require(grant["revision"] == revision and grant["fingerprint"] == row["fingerprint"])
        integer(grant["valid_until"], 1, request.deadline)
        require(identifier(grant["node"]) != owner)
        check_hash(grant["pin"])
    attempts = db.execute("SELECT * FROM attempts WHERE task=? ORDER BY rowid", (task,)).fetchall()
    require(len(attempts) <= request.max_attempts)
    # An approval may be replaced before admission, but each attempt consumes
    # its own revision. Compare authority sequence numbers, not wall clocks.
    revisions = [r["revision"] for r in attempts]
    require(revisions == sorted(set(revisions)))
    by_revision = {r["revision"]: r["id"] for r in attempts}
    expected = [("submitted", None, row["fingerprint"])]
    for revision in range(1, len(grants)+1):
        expected.append(("authorized", None, str(revision)))
        if revision in by_revision:
            expected.append(("admitted", by_revision[revision], None))
    history = db.execute("""SELECT kind,attempt,receipt_ref FROM events WHERE task=?
                         AND kind IN ('submitted','authorized','admitted') ORDER BY seq""", (task,))
    require([tuple(r) for r in history] == expected)
    require(row["current_attempt"] == (attempts[-1]["id"] if attempts else None))
    require(state not in ACTIVE + ("review", "accepted", "failed") or attempts)
    if state in ("queued", "waiting_resource"):
        require(not attempts or attempts[-1]["revision"] < row["revision"])
        require(len(attempts) < request.max_attempts)
    if state == "waiting_authorization":
        require(not grants and not attempts)
    require(state in ("waiting_authorization", "cancelled") or grants)
    decisions = []
    for attempt in attempts:
        revision = attempt["revision"]
        require(1 <= revision <= len(grants))
        grant = grants[revision - 1]
        require((grant["node"], grant["pin"]) == (attempt["node"], attempt["pin"]))
        require(request.input_hash == attempt["input_hash"])
        review = db.execute("SELECT * FROM reviews WHERE attempt=?", (attempt["id"],)).fetchone()
        active = attempt["ended"] is None
        if review:
            require(not active and attempt["phase"] == "review")
        require(active == (state in ACTIVE and attempt["id"] == row["current_attempt"]))
        stop = db.execute("SELECT * FROM stops WHERE attempt=?", (attempt["id"],)).fetchone()
        if active:
            require(not stop and revision == row["revision"] and attempt["phase"] == state)
            require(state == "admitted" or attempt["session_ref"])
        else:
            require(stop and stop["at"] == attempt["ended"])
            check_hash(stop["evidence_hash"])
            source = stop["source"]
            matching = [tuple(r) for r in db.execute(
                """SELECT kind,receipt_ref FROM events WHERE task=? AND attempt=?
                AND kind IN ('driver_completed','owner_verified_stop','not_sent','parser_rejected')""", (task, attempt["id"]))]
            require(matching == [(source, stop["evidence_hash"])])
            require((source == "not_sent") == (attempt["session_ref"] is None))
            if source == "parser_rejected":
                from . import document_domain as docs
                require(row["workflow"] == docs.FLOW and request.capability == docs.CAPABILITY
                        and attempt["node"] == docs.NODE and attempt["session_ref"]
                        and stop["evidence_hash"] == docs.rejection_digest(
                            task, attempt["id"], attempt["pin"], attempt["session_ref"], attempt["input_hash"]))
            if source == "not_sent":
                require(stop["evidence_hash"] == row["fingerprint"])
            artifact = db.execute("SELECT task,origin,version,digest FROM artifacts WHERE attempt=?",
                                  (attempt["id"],)).fetchone()
            if source == "driver_completed":
                require(attempt["phase"] == "review" and artifact and tuple(artifact) == (
                    task, attempt["node"], revision, stop["evidence_hash"]))
                from . import inventory_recovery
                if attempt["node"] in (inventory_recovery.NODE, inventory_recovery.EXISTING, inventory_recovery.OBSERVE):
                    inventory_recovery.validate_receipt(db, row, spec)
                verdicts = [tuple(r) for r in db.execute(
                    """SELECT kind,receipt_ref FROM events WHERE task=? AND attempt=?
                       AND kind IN ('accepted','failed') ORDER BY seq""", (task, attempt["id"]))]
                if review:
                    verdict = review["verdict"]
                    require(verdict in ("accepted", "failed") and review["reviewer"] == owner
                            and review["digest"] == artifact["digest"]
                            and verdicts == [(verdict, artifact["digest"])])
                    check_hash(review["evidence_hash"])
                    identifier(review["criteria_ref"])
                    integer(review["at"])
                    if verdict == "accepted":
                        require(state == "accepted" and row["current_attempt"] == attempt["id"])
                    decisions.append(dict(attempt=attempt["id"], revision=revision,
                                          verdict=verdict, digest=review["digest"],
                                          criteria_ref=review["criteria_ref"],
                                          evidence_hash=review["evidence_hash"], at_ns=str(review["at"])))
                else:
                    require(not verdicts and row["current_attempt"] == attempt["id"]
                            and state in ("review", "cancelled"))
            else:
                require(attempt["phase"] in ("failed", "cancelled") and not artifact)
        if attempt["error"] == "ollama_cleanup_pending":
            # Live handoff and read-only reconciliation share this validator.
            # Cold copies still refuse any pending cleanup at validate() entry.
            from .inspection import cleanup_pending
            require(request.capability == "model.install.v1" and state in ("failed", "cancelled")
                    and row["current_attempt"] == attempt["id"] and stop
                    and cleanup_pending(db) == (task, attempt["id"]))
        else:
            require(attempt["error"] == (stop["source"] if attempt["phase"] == "failed" else None))
        _attempt_history(db, row, attempt, stop, review)
        leases = db.execute("SELECT resource,released FROM leases WHERE attempt=?", (attempt["id"],)).fetchall()
        keys = {r[0] for r in leases}
        require(len(keys) == len(leases) and all(r[1] == attempt["ended"] for r in leases))
        required = RESOURCES[request.capability]
        if required:
            require(keys == set(required))
        else:
            require(len(keys) == 1 and keys <= {f"cpu:{slot}" for slot in range(slots)})
    if state in ("review", "accepted"):
        Core._artifact(db, task, row)
    return decisions


def validate_difference(db, row, path):
    from . import cpu, local
    spec = json.loads(row["spec"])
    require(spec["capability"] == local.CAPABILITY and spec["input_ref"] == spec["input_hash"])
    data = cpu.read_object(path, spec["input_ref"], spec["input_hash"])
    values = json.loads(data)
    require(local.encode(values) == data)
    if row["state"] in ("review", "accepted"):
        artifact = Core._artifact(db, row["id"], row)
        require(artifact["artifact_ref"] == row["current_attempt"])
        output = cpu.read_object(path, artifact["artifact_ref"], artifact["digest"])
        if row["state"] == "accepted":
            cpu.verify_acceptance(db, row["id"], artifact, values, output)
    elif row["state"] in ("failed", "cancelled"):
        for artifact in db.execute("SELECT * FROM artifacts WHERE task=?", (row["id"],)):
            require(artifact["artifact_ref"] == artifact["attempt"])
            cpu.read_object(path, artifact["attempt"], artifact["digest"])


def validate_install(db, row, path):
    from . import installation
    spec = json.loads(row["spec"])
    require(spec["capability"] == installation.CAPABILITY
            and spec["input_ref"] == spec["input_hash"] and spec["max_attempts"] == 1)
    data = installation._read_plain(installation.manifest_path(path, spec["input_ref"]), spec["input_hash"])
    manifest = json.loads(data)
    require(installation.encode_manifest(manifest) == data)
    if row["state"] in ("review", "accepted"):
        Core._artifact(db, row["id"], row)
    # This workflow permits only one attempt. Cancellation or rejection can
    # remove staged files but must leave the completed receipt verifiable.
    for artifact in db.execute("SELECT * FROM artifacts WHERE task=?", (row["id"],)):
        require(artifact["artifact_ref"] == artifact["attempt"] == row["current_attempt"])
        require(artifact["origin"] == installation.NODE)
        receipt_bytes = installation._read_plain(
            installation.receipt_path(path, artifact["artifact_ref"]), artifact["digest"])
        receipt = json.loads(receipt_bytes)
        require(receipt == {
            "attempt": row["current_attempt"],
            "model": manifest["model"],
            "manifest_hash": spec["input_hash"],
            "files": manifest["files"],
        })
        decision = db.execute("SELECT verdict FROM reviews WHERE attempt=?", (artifact["attempt"],)).fetchone()
        if decision:
            installation._verify_decision(db, row["id"], artifact["attempt"], artifact["digest"],
                                          decision[0] == "accepted")
        if row["state"] == "accepted":
            installation.verify_staged(path, row["current_attempt"], manifest)


def validate_install_permissions(db, path):
    from . import installation
    from ..vault_candidate import plain
    perm_dir = path.parent / "install-v1" / "permissions"
    # Live grants never transfer, but their journal order must survive.
    from .inventory_recovery import FLOW
    for kind, in db.execute("SELECT DISTINCT kind FROM events WHERE kind GLOB 'chat_pull_*'"):
        check_hash(kind.removeprefix("chat_pull_"))
        installation.permission_history(db, kind, FLOW)
    # Every journaled decision needs its latest file, including revocations.
    # Legacy files can predate journaling and still undergo the normal checks.
    pending = {row[0] for row in db.execute(
        "SELECT DISTINCT kind FROM events WHERE kind GLOB 'model_permission_*'")}
    if perm_dir.exists() or perm_dir.is_symlink():
        checked_dir = plain(perm_dir)
        require(checked_dir.is_dir())
        for entry in sorted(checked_dir.iterdir()):
            record = installation.verify_permission_file(db, path, entry)
            pending.discard(installation._permission_kind(record["model"]))
    require(not pending)
