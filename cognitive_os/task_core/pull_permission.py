"""Host-only opt-in to one exact, owner-accepted pull on this live bridge.

The ledger holds only decision digests. No live permissions travel in backups.
"""
import json
import re
import sqlite3
from uuid import uuid4

from . import Core, digest, event, fetch, inspection
from .ollama_bridge import OllamaBridge, PULL_NODE, _pull_receipt, pull_pin


def exact_tag(model):
    if (type(model) is not str or len(model) > 128
            or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*", model)
            or model.endswith((":cloud", "-cloud"))):
        raise ValueError("explicit local name:tag required")
    return model


def _kind(model):
    return "chat_pull_" + digest(exact_tag(model).encode())


def _version(db, model, *, live_task=None):
    from .installation import permission_history
    from .inventory_recovery import FLOW
    row = permission_history(db, _kind(model), FLOW)
    if row and (live_task is None or row[0] == live_task):
        return row[1]
    return None


def version(path, model):
    with inspection.readonly(path) as db:
        return _version(db, model)


def _accepted(db, record):
    task, model, manifest = record["task"], record["model"], record["manifest_hash"]
    row, spec = fetch(db, task)
    attempt = row["current_attempt"]
    from .inventory_recovery import EXISTING, NODE, OBSERVE, validate
    if db.execute("SELECT 1 FROM attempts WHERE id=? AND node IN (?,?,?)", (attempt, NODE, EXISTING, OBSERVE)).fetchone():
        validate(db, row, spec, model, manifest)
        if attempt != record["attempt"] or Core._artifact(db, task, row)["digest"] != record["receipt_digest"]:
            raise PermissionError("wrong recovered model receipt")
        return
    if (row["state"] != "accepted" or row["workflow"] != "ollama_install_v1"
            or spec["capability"] != "model.install.v1" or attempt != record["attempt"]
            or spec["input_hash"] != digest(json.dumps({"model": model, "digest": manifest}, sort_keys=True).encode())):
        raise PermissionError("wrong pull task")
    artifact = Core._artifact(db, task, row)
    evidence = digest(json.dumps(dict(task=task, attempt=attempt, receipt=record["receipt_digest"],
                                      model=model, expected_digest=manifest, accept=True), sort_keys=True).encode())
    verdict = db.execute("""SELECT x.node,x.pin,r.criteria_ref,r.evidence_hash FROM attempts x
                            JOIN reviews r ON r.attempt=x.id WHERE x.id=?""", (attempt,)).fetchone()
    if (tuple(verdict) != (PULL_NODE, pull_pin(model, manifest), "ollama_pull_v1", evidence)
            or artifact["artifact_ref"] != attempt or artifact["digest"] != record["receipt_digest"]
            or artifact["digest"] != digest(_pull_receipt(attempt, model, manifest))):
        raise PermissionError("independent pull review required")


def _stamp(record):
    return digest(json.dumps(record, sort_keys=True).encode())


def decide(core, engine, *, model, task, attempt, expected_digest, receipt_digest,
           previous, allowed, confirmed):
    from . import dialogue
    if (type(engine) is not OllamaBridge or core.owner != dialogue.OWNER or not dialogue.enabled(core.path)
            or type(allowed) is not bool or confirmed is not True):
        raise PermissionError("explicit isolated dialogue decision required")
    exact_tag(model)
    record = dict(task=task, attempt=attempt, model=model, manifest_hash=expected_digest,
                  receipt_digest=receipt_digest, allowed=allowed, generation=uuid4().hex,
                  endpoint=[engine.host, engine.port])
    with inspection.readonly(core.path) as db:
        if _version(db, model) != previous:
            raise PermissionError("stale decision")
        _accepted(db, record)
    if allowed:
        engine._verify_model_digest(model, expected_digest)
    with inspection.selecting(core.path):
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            if _version(db, model) != previous:
                raise PermissionError("concurrent decision")
            _accepted(db, record)
            event(db, task, _kind(model), receipt=_stamp(record))
        engine._chat_grants = {**engine._chat_grants, (core.path, model): record}
    return _stamp(record)


def live(path, engine):
    if type(engine) is not OllamaBridge or not engine._chat_grants:
        return {}
    result = {}
    with inspection.readonly(path) as db:
        for (root, model), record in engine._chat_grants.items():
            if (root == path and record["allowed"] and record["endpoint"] == [engine.host, engine.port]
                    and _version(db, model, live_task=record["task"]) == _stamp(record)):
                _accepted(db, record)
                result[model] = dict(record, endpoint=list(record["endpoint"]))
    return result
