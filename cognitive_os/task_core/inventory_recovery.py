"""Verify an existing tag before dispatch or after an owner-verified stop. No pull, deletion or implicit grant."""
import json
from uuid import uuid4

from . import Core, Request, check_hash, digest, fetch, identifier, inspection, integer
from .ollama_bridge import OllamaBridge, PULL_NODE, engine_busy, pull_pin
from .pull_permission import exact_tag

FLOW = "ollama_install_v1"
NODE = "local-ollama-inventory"
EXISTING = "local-ollama-existing"
CAPABILITY = "model.install.v1"
CRITERIA = "ollama_inventory_v1"


def _source(db, previous, model=None, manifest=None, *, historical=False):
    identifier(previous)
    old = db.execute("""SELECT a.*,s.evidence_hash,s.source,s.at FROM attempts a
                        JOIN stops s ON s.attempt=a.id WHERE a.id=?""", (previous,)).fetchone()
    if not old or old["source"] != "owner_verified_stop" or old["ended"] != old["at"]:
        raise PermissionError("owner-verified stop required")
    row, spec = fetch(db, old["task"])
    if (row["workflow"] != FLOW or spec["capability"] != CAPABILITY or old["node"] != PULL_NODE
            or old["input_hash"] != spec["input_hash"] or not old["session_ref"]
            or old["phase"] != "failed" or old["error"] != "owner_verified_stop"
            or not historical and (row["current_attempt"] != previous or row["state"] != "failed" or row["revoked"])):
        raise PermissionError("not a stopped failed pull")
    check_hash(old["evidence_hash"])
    stops = db.execute("""SELECT receipt_ref FROM events WHERE task=? AND attempt=?
                          AND kind='owner_verified_stop'""", (old["task"], previous))
    if [r[0] for r in stops] != [old["evidence_hash"]]:
        raise ValueError("missing stop receipt")
    if model is not None:
        expected = json.dumps(dict(model=exact_tag(model), digest=manifest), sort_keys=True).encode()
        if old["input_hash"] != digest(expected) or old["pin"] != pull_pin(model, manifest):
            raise PermissionError("wrong stopped model")
    return json.dumps(dict(operation=CRITERIA, previous=previous, stop=old["evidence_hash"],
                           original=old["input_hash"], pin=old["pin"]), sort_keys=True).encode()


def _pin(raw):
    return digest(b"inventory-only:"+raw)


def _receipt(raw, attempt):
    return _receipt_hash(digest(raw), attempt)


def _receipt_hash(request_hash, attempt):
    return json.dumps(dict(observation="present", request=request_hash, attempt=attempt),
                      sort_keys=True).encode()


def _evidence(task, attempt, receipt, accept):
    return digest(json.dumps([CRITERIA, task, attempt, receipt, accept]).encode())


def submit(core, request, *, previous, model, expected_digest, deadline):
    """Register only. The host must separately authorize NODE against the displayed pin."""
    with inspection.readonly(core.path) as db:
        raw = _source(db, previous, exact_tag(model), expected_digest)
    task = core.submit(core.owner, request, Request(FLOW, CAPABILITY, previous, digest(raw), deadline))
    with inspection.readonly(core.path) as db:
        row, _ = fetch(db, task)
        return dict(task=task, fingerprint=row["fingerprint"], pin=_pin(raw), previous=previous)


def _existing_pin(request_hash, previous_pin):
    check_hash(previous_pin)
    return digest(f"existing-only:{request_hash}:{previous_pin}".encode())


def _existing_input(model, manifest):
    check_hash(manifest)
    return json.dumps(dict(model=exact_tag(model), digest=manifest), sort_keys=True).encode()


def authorize_existing(core, *, task, model, expected_digest, revision, fingerprint, until, confirmed):
    """Replace an unused pull grant on the very same task. No HTTP or implicit fallback."""
    integer(revision)
    if confirmed is not True:
        raise PermissionError("explicit inventory-only decision required")
    raw = _existing_input(model, expected_digest)
    with inspection.readonly(core.path) as db:
        row, spec = fetch(db, task)
        if (row["workflow"] != FLOW or row["state"] not in ("queued", "waiting_resource")
                or row["current_attempt"] or row["revision"] != revision or row["fingerprint"] != fingerprint
                or spec["capability"] != CAPABILITY or spec["input_hash"] != digest(raw)
                or spec["max_attempts"] != 1 or spec["dependencies"] or spec["parent"]):
            raise PermissionError("unused matching pull required")
        core._grant(db, row, PULL_NODE, pull_pin(model, expected_digest))
    pin = _existing_pin(digest(raw), pull_pin(model, expected_digest))
    core.authorize(core.owner, task, EXISTING, pin, until, expected_revision=revision)
    return revision + 1


def _existing_origin(db, row, spec, model=None, manifest=None):
    previous = db.execute("SELECT node,pin,fingerprint FROM grants WHERE task=? AND revision=?",
                          (row["id"], row["revision"]-1)).fetchone()
    if (not previous or previous[0] != PULL_NODE or previous[2] != row["fingerprint"]
            or spec["max_attempts"] != 1 or spec["dependencies"] or spec["parent"]
            or (model is not None and (pull_pin(model, manifest) != previous[1]
                                       or digest(_existing_input(model, manifest)) != spec["input_hash"]))):
        raise ValueError("missing original pull selection")
    pin = _existing_pin(spec["input_hash"], previous[1])
    current = db.execute("SELECT node,pin,fingerprint FROM grants WHERE task=? AND revision=?",
                         (row["id"], row["revision"])).fetchone()
    if not current or tuple(current) != (EXISTING, pin, row["fingerprint"]):
        raise ValueError("changed inventory-only grant")
    return pin


def _bound(db, task, model, manifest):
    row, spec = fetch(db, task)
    grant = db.execute("SELECT node FROM grants WHERE task=? AND revision=?", (task, row["revision"])).fetchone()
    if grant and grant[0] == EXISTING:
        node, pin = EXISTING, _existing_origin(db, row, spec, model, manifest)
        raw = _existing_input(model, manifest)
    else:
        raw = _source(db, spec["input_ref"], exact_tag(model), manifest)
        node, pin = NODE, _pin(raw)
    if (row["workflow"] != FLOW or spec["capability"] != CAPABILITY or spec["input_hash"] != digest(raw)
            or spec["max_attempts"] != 1 or spec["dependencies"] or spec["parent"]):
        raise PermissionError("wrong recovery task")
    return row, raw, node, pin


def execute(core, bridge, *, task, model, expected_digest, revision, confirmed):
    integer(revision)
    if confirmed is not True or type(bridge) is not OllamaBridge:
        raise PermissionError("explicit local inventory check required")
    with inspection.readonly(core.path) as db:
        row, raw, node, pin = _bound(db, task, model, expected_digest)
        if row["state"] not in ("queued", "waiting_resource") or row["revision"] != revision:
            raise PermissionError("inactive inventory task")
        core._grant(db, row, node, pin)
    if engine_busy(core.path):
        return None
    # Missing or changed tags leave the grant unused. Never fall back to a POST.
    bridge._verify_model_digest(model, expected_digest)
    ticket = core.claim(task, node, pin, capability=CAPABILITY, expected_revision=revision)
    if not ticket or not core.dispatch(ticket, node, pin, raw, session := uuid4().hex):
        return None
    try:
        bridge._verify_model_digest(model, expected_digest)
        core.completed(ticket, node, pin, session, ticket.attempt, _receipt(raw, ticket.attempt))
    except Exception:
        core.lost(ticket)
        raise
    return core.status(core.owner, task)


def review(core, bridge, *, task, attempt, model, expected_digest, receipt_digest, accept, confirmed):
    if type(bridge) is not OllamaBridge or confirmed is not True or type(accept) is not bool:
        raise PermissionError("explicit verdict required")
    with inspection.readonly(core.path) as db:
        row, raw, node, pin = _bound(db, task, model, expected_digest)
        identity = db.execute("SELECT node,pin FROM attempts WHERE task=? AND id=?", (task, attempt)).fetchone()
        if not identity or tuple(identity) != (node, pin):
            raise PermissionError("wrong inventory attempt")
        receipt = _receipt(raw, attempt)
        if (row["state"] != "review" or row["current_attempt"] != attempt
                or digest(receipt) != receipt_digest or Core._artifact(db, task, row)["digest"] != receipt_digest):
            raise PermissionError("wrong inventory receipt")
    if accept:
        bridge._verify_model_digest(model, expected_digest)
    core.review(core.owner, task, attempt, receipt, criteria_ref=CRITERIA,
                evidence_hash=_evidence(task, attempt, receipt_digest, accept), accept=accept)
    return core.status(core.owner, task)


def validate(db, row, spec, model=None, manifest=None):
    # A later cancellation of the failed predecessor must not corrupt accepted history.
    attempt = row["current_attempt"]
    verdict = db.execute("""SELECT a.node,a.pin,r.criteria_ref,r.evidence_hash FROM attempts a
                            JOIN reviews r ON r.attempt=a.id WHERE a.id=?""", (attempt,)).fetchone()
    if verdict and verdict[0] == EXISTING:
        node, pin = EXISTING, _existing_origin(db, row, spec, model, manifest)
    else:
        raw = _source(db, spec["input_ref"], model, manifest, historical=True)
        if digest(raw) != spec["input_hash"]:
            raise ValueError("wrong recovery request")
        node, pin = NODE, _pin(raw)
    receipt = digest(_receipt_hash(spec["input_hash"], attempt))
    evidence = _evidence(row["id"], attempt, receipt, True)
    artifact = Core._artifact(db, row["id"], row)
    if (row["workflow"] != FLOW or spec["capability"] != CAPABILITY
            or row["state"] != "accepted" or artifact["digest"] != receipt or artifact["artifact_ref"] != attempt
            or not verdict or tuple(verdict) != (node, pin, CRITERIA, evidence)):
        raise ValueError("unverified inventory receipt")
