"""Pinned, attempt-bound install observations and isolated synthetic install writes.

No real download, network access, legacy queue write, or active model permission grant.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from uuid import uuid4

from . import Core, Request, check_hash, digest, event, fetch, identifier, integer
from .inspection import existing, readonly, require_prior_acceptance, selecting, workflow_enabled
from ..vault_candidate import plain, syncdir

CAPABILITY = "model.install.v1"
PHASES = ("manifest_check", "downloading", "engine_verifying", "download_complete",
          "verifying", "model_check", "authorizing")

OWNER = "owner"
FLOW = "isolated_install_v1"
PROJECT = "install_lab"
GOAL = "stage_synthetic_model"
NODE = "local-synthetic-installer"
MAX_FILES = 8
MAX_FILE_BYTES = 65536
SAFE_FILE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def observation(phase, completed, total):
    if phase not in PHASES:
        raise ValueError("unknown install phase")
    if completed is not None or total is not None:
        integer(total)
        integer(completed, 0, total)
        if phase not in ("downloading", "download_complete", "verifying"):
            raise ValueError("unexpected byte count")
    return {"phase": phase, "completed": completed, "total": total}


def reporter(core, ticket):
    """Callback for studio_install.reporting, kept outside the browser surface."""
    last = None
    tick = 0

    def record(phase, completed=None, total=None, *, flush=False):
        nonlocal last, tick
        value = observation(phase, completed, total)
        now = time.monotonic()
        if last == value:
            return
        if (not flush and last and phase == last["phase"] and now - tick < 1 and
                last["completed"] and completed != total):
            return
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec, active = core._worker(db, ticket)
            if spec["capability"] != CAPABILITY or row["state"] != "running":
                raise PermissionError("inactive installation")
            core._grant(db, row, active["node"], active["pin"])
            event(db, ticket.task, "install_progress", ticket.attempt, json.dumps(value))
        last, tick = value, now

    return record


def status(db, row):
    state = row["state"]
    records = db.execute("""SELECT e.receipt_ref FROM events e JOIN attempts a ON a.id=e.attempt
        WHERE e.task=? AND e.attempt=? AND a.task=e.task AND a.revision=? AND e.kind='install_progress'
        ORDER BY e.seq DESC""", (row["id"], row["current_attempt"], row["revision"]))
    progress, last_download = {}, None
    for raw, in records:
        value = observation(**json.loads(raw))
        if not progress:
            progress = value
        if value["phase"] == "downloading" and value["total"] is not None:
            last_download = value
            break
    phase = progress.get("phase", state) if state == "running" else state
    # Even accepted task output isn't installation history or an active model grant.
    return {"id": row["id"], "state": state, "phase": phase, "progress": progress,
            "last_download": last_download,
            "needs_review": state in ("unknown", "review", "cancel_requested"),
            "attempt": row["current_attempt"], "revision": row["revision"]}


def manifest_pin(manifest_bytes):
    if type(manifest_bytes) is not bytes:
        raise ValueError("expected manifest bytes")
    return digest(b"synthetic-installer-v1:" + manifest_bytes)


def encode_manifest(manifest):
    if type(manifest) is not dict or set(manifest) != {"model", "files"}:
        raise ValueError("unexpected manifest fields")
    model = identifier(manifest["model"])
    files = manifest["files"]
    if type(files) is not list or not 1 <= len(files) <= MAX_FILES:
        raise ValueError("invalid manifest files")
    seen = set()
    normalized = []
    for entry in files:
        if type(entry) is not dict or set(entry) != {"name", "size", "digest"}:
            raise ValueError("unexpected manifest file fields")
        name = entry["name"]
        if (not isinstance(name, str) or name in (".", "..")
                or not SAFE_FILE.fullmatch(name) or name in seen):
            raise ValueError("invalid manifest filename")
        seen.add(name)
        integer(entry["size"], 1, MAX_FILE_BYTES)
        check_hash(entry["digest"])
        normalized.append({"name": name, "size": entry["size"], "digest": entry["digest"]})
    return json.dumps({"model": model, "files": normalized},
                      sort_keys=True, separators=(",", ":")).encode()


def enabled(path):
    return workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL)


def _check_enabled(core):
    if not isinstance(core, Core) or core.owner != OWNER or not enabled(core.path):
        raise PermissionError("isolated install workflow not enabled")
    config = core.path.parent.parent / "instance.toml"
    if existing(config) != core.path:
        raise ValueError("authority mismatch")


def _object_path(path, kind, ref):
    if not isinstance(ref, str) or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})", ref):
        raise ValueError("invalid object reference")
    return path.parent / "install-v1" / kind / ref


def manifest_path(path, ref):
    return _object_path(path, "manifests", ref)


def receipt_path(path, attempt):
    return _object_path(path, "receipts", attempt)


def staged_dir(path, attempt):
    if not isinstance(attempt, str) or not re.fullmatch(r"[a-f0-9]{32}", attempt):
        raise ValueError("invalid attempt reference")
    return path.parent / "install-v1" / "staged" / attempt


def permission_path(path, model):
    return path.parent / "install-v1" / "permissions" / (identifier(model) + ".json")


def _read_plain(target, expected, limit=MAX_FILE_BYTES):
    target = plain(target)
    info = target.stat()
    if not target.is_file() or info.st_nlink != 1 or not 0 < info.st_size <= limit:
        raise ValueError("invalid install object")
    data = target.read_bytes()
    if digest(data) != expected:
        raise ValueError("install object changed")
    return data


def _store_plain(path, target, data, limit=MAX_FILE_BYTES):
    if type(data) is not bytes or not 0 < len(data) <= limit:
        raise ValueError("invalid install object size")
    with selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        if target.exists() or target.is_symlink():
            _read_plain(target, digest(data), limit=limit)
            return
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)


def _write_plain_replace(path, target, data, limit=MAX_FILE_BYTES):
    if type(data) is not bytes or not 0 < len(data) <= limit:
        raise ValueError("invalid install object size")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    plain(target.parent)
    if target.is_symlink():
        raise ValueError("unsafe install permission path")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, target)
    syncdir(target.parent)


def verify_staged(path, attempt, manifest):
    target_dir = plain(staged_dir(path, attempt))
    if not target_dir.is_dir():
        raise ValueError("missing staged directory")
    expected_names = {entry["name"] for entry in manifest["files"]}
    actual_names = {p.name for p in target_dir.iterdir()}
    if actual_names != expected_names:
        raise ValueError("staged files mismatch manifest")
    for entry in manifest["files"]:
        staged_file = plain(target_dir / entry["name"])
        if staged_file.parent != target_dir:
            raise ValueError("invalid staged file path")
        data = _read_plain(staged_file, entry["digest"], limit=entry["size"])
        if len(data) != entry["size"]:
            raise ValueError("staged file size mismatch")


def inspect(path, task):
    if not enabled(path):
        raise PermissionError("isolated install workflow not enabled")
    if not isinstance(task, str) or not re.fullmatch(r"[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    with readonly(path) as db:
        row, spec = fetch(db, task)
        return read_record(db, path, row, spec)


def read_record(db, path, row, spec):
    """Inspect the bound manifest and grant in the caller's existing snapshot."""
    task = row["id"]
    if (row["workflow"] != FLOW or spec["workflow"] != FLOW or spec["capability"] != CAPABILITY
            or spec["input_ref"] != spec["input_hash"] or spec["max_attempts"] != 1):
        raise PermissionError("outside fixed install workflow")
    data = _read_plain(manifest_path(path, spec["input_ref"]), spec["input_hash"])
    manifest = json.loads(data)
    if encode_manifest(manifest) != data:
        raise ValueError("invalid manifest")
    info = dict(task=task, state=row["state"], attempt=row["current_attempt"],
                revision=row["revision"], fingerprint=row["fingerprint"],
                deadline=spec["deadline"], manifest=manifest,
                manifest_hash=spec["input_hash"], pin=manifest_pin(data))
    if row["revision"]:
        grant = db.execute("SELECT node,pin,valid_until,fingerprint FROM grants WHERE task=? AND revision=?",
                           (task, row["revision"])).fetchone()
        if not grant or grant["node"] != NODE or grant["fingerprint"] != row["fingerprint"]:
            raise ValueError("invalid grant")
        info.update(approved_pin=grant["pin"], until=grant["valid_until"])
    if row["state"] in ("review", "accepted"):
        artifact = Core._artifact(db, task, row)
        if artifact["artifact_ref"] != info["attempt"]:
            raise ValueError("invalid install receipt")
        _read_plain(receipt_path(path, info["attempt"]), artifact["digest"])
        info.update(receipt_digest=artifact["digest"], permission_revision=_decision(db, manifest["model"]))
    return info


def submit(core, request_id, manifest, deadline):
    _check_enabled(core)
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("expected stable request identifier")
    integer(deadline)
    if not time.time() < deadline <= time.time() + 86400:
        raise ValueError("deadline must be within one day")
    data = encode_manifest(manifest)
    ref = digest(data)
    _store_plain(core.path, manifest_path(core.path, ref), data)
    # Serialize catalog registration after staging the content-addressed
    # manifest. No lock is held over any installation or engine operation.
    with selecting(core.path):
        if manifest["model"] in dict(SYNTHETIC_CATALOG):
            if manifest != catalog_manifest(manifest["model"]):
                raise ValueError("catalog manifest mismatch")
            with readonly(core.path) as db:
                for row in db.execute("""SELECT request,spec FROM tasks WHERE workflow=?
                        AND state NOT IN ('failed','cancelled') AND request!=?""",
                                      (FLOW, "install_" + request_id)):
                    if json.loads(row["spec"])["input_hash"] == ref:
                        raise ValueError("model already registered")
        task = core.submit(OWNER, "install_" + request_id, Request(
            FLOW, CAPABILITY, ref, ref, deadline))
    return inspect(core.path, task)


def authorize(core, task, *, fingerprint, pin, until, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if (confirmed is not True or fingerprint != info["fingerprint"] or pin != info["pin"]):
        raise PermissionError("approval mismatch")
    core.authorize(OWNER, task, NODE, info["pin"], until, initial_fingerprint=info["fingerprint"])
    return inspect(core.path, task)


def execute(core, task, source_dir, *, hook=None, expected_revision=None):
    """Single-core synthetic staging from a local fixture directory.

    Enforces explicit authorization and Core resource leases; never downloads or
    grants active model permissions.
    """
    _check_enabled(core)
    source = plain(Path(source_dir))
    if not source.is_dir():
        raise ValueError("missing synthetic source directory")
    info = inspect(core.path, task)
    if info["revision"] < 1 or info["state"] in (
            "waiting_authorization", "cancelled", "cancel_requested", "unknown", "failed"):
        raise PermissionError("execution refused")
    manifest_bytes = encode_manifest(info["manifest"])
    measured = manifest_pin(manifest_bytes)
    session = uuid4().hex
    ticket = core.claim_dispatch(task, NODE, measured, data=manifest_bytes, session=session,
                                 capability=CAPABILITY,
                                 expected_revision=expected_revision)
    if ticket is None:
        return None
    try:
        report = reporter(core, ticket)
        report("manifest_check")
        files = info["manifest"]["files"]
        total = sum(entry["size"] for entry in files)
        done = 0
        target_dir = staged_dir(core.path, ticket.attempt)
        for entry in files:
            src = plain(source / entry["name"])
            if src.parent != source:
                raise ValueError("invalid source file path")
            data = _read_plain(src, entry["digest"], limit=entry["size"])
            if len(data) != entry["size"]:
                raise ValueError("source file size mismatch")
            _store_plain(core.path, target_dir / entry["name"], data, limit=entry["size"])
            done += len(data)
            report("downloading", done, total)
        if hook is not None:
            hook(ticket, session)
        report("download_complete", total, total)
        verify_staged(core.path, ticket.attempt, info["manifest"])
        report("verifying", total, total)
        receipt = json.dumps({
            "attempt": ticket.attempt,
            "model": info["manifest"]["model"],
            "manifest_hash": info["manifest_hash"],
            "files": files,
        }, sort_keys=True, separators=(",", ":")).encode()
        _store_plain(core.path, receipt_path(core.path, ticket.attempt), receipt)
        core.completed(ticket, NODE, measured, session, ticket.attempt, receipt)
        return inspect(core.path, task)
    except Exception:
        core.lost(ticket)
        raise


def _review_evidence(task, attempt, receipt_digest, accept):
    return digest(json.dumps({
        "task": task, "attempt": attempt, "receipt_digest": receipt_digest, "accept": accept,
    }, sort_keys=True, separators=(",", ":")).encode())


def _verify_decision(db, task, attempt, receipt_digest, accept):
    decision = db.execute("SELECT criteria_ref,evidence_hash FROM reviews WHERE attempt=?", (attempt,)).fetchone()
    if not decision or tuple(decision) != ("synthetic_install_v1", _review_evidence(task, attempt, receipt_digest, accept)):
        raise ValueError("inconsistent install decision")


def review(core, task, *, attempt, receipt_digest, accept, confirmed):
    """Independent owner review of staged synthetic install. Never grants model permission."""
    _check_enabled(core)
    info = inspect(core.path, task)
    if (info["state"] != "review" or confirmed is not True or type(accept) is not bool
            or attempt != info["attempt"] or receipt_digest != info["receipt_digest"]):
        raise PermissionError("review mismatch")
    receipt_bytes = _read_plain(receipt_path(core.path, attempt), receipt_digest)
    receipt = json.loads(receipt_bytes)
    expected_receipt = {
        "attempt": attempt,
        "model": info["manifest"]["model"],
        "manifest_hash": info["manifest_hash"],
        "files": info["manifest"]["files"],
    }
    if receipt != expected_receipt:
        raise ValueError("receipt content mismatch")
    if accept:
        verify_staged(core.path, attempt, info["manifest"])
    evidence = _review_evidence(task, attempt, receipt_digest, accept)
    core.review(OWNER, task, attempt, receipt_bytes,
                criteria_ref="synthetic_install_v1", evidence_hash=evidence, accept=accept)
    return inspect(core.path, task)


def permission_history(db, kind, workflow):
    """Return the last decision only after checking every installation it references."""
    checked = set()
    latest = None
    for task, stamp, attempt, seq, flow in db.execute(
            """SELECT e.task,e.receipt_ref,e.attempt,e.seq,t.workflow
               FROM events e LEFT JOIN tasks t ON t.id=e.task WHERE e.kind=? ORDER BY e.seq""", (kind,)):
        if attempt is not None or flow != workflow:
            raise ValueError("misbound installation permission")
        check_hash(stamp)
        if task not in checked:
            require_prior_acceptance(db, task, seq)
            checked.add(task)
        latest = (task, stamp)
    return latest


def _decision(db, model):
    latest = permission_history(db, _permission_kind(model), FLOW)
    return latest[1] if latest else None


_CURRENT = object()


def set_permission(core, task, *, model, receipt_digest, allowed, confirmed, expected_permission=_CURRENT):
    """Explicit owner permission toggle for an accepted synthetic model.

    Separate from task acceptance: acceptance alone never grants model permission.
    """
    _check_enabled(core)
    if confirmed is not True or type(allowed) is not bool:
        raise PermissionError("explicit permission confirmation required")
    info = inspect(core.path, task)
    if (info["state"] != "accepted" or model != info["manifest"]["model"]
            or receipt_digest != info["receipt_digest"]):
        raise PermissionError("permission requires matching accepted install")
    observed = info["permission_revision"]
    if expected_permission is not _CURRENT and expected_permission != observed:
        raise PermissionError("model decision changed")
    if allowed:
        verify_staged(core.path, info["attempt"], info["manifest"])
    record = {
        "model": model,
        "task": task,
        "attempt": info["attempt"],
        "manifest_hash": info["manifest_hash"],
        "receipt_digest": receipt_digest,
        "allowed": allowed,
        "generation": uuid4().hex,
    }
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    # Serialize with dialogue dispatch/acceptance. A crash between the two
    # writes leaves a mismatch, never an unrecorded grant.
    with selecting(core.path):
        with core._transaction() as db:
            if _decision(db, model) != observed:
                raise PermissionError("model decision changed during verification")
            if allowed:
                _verify_decision(db, task, info["attempt"], receipt_digest, True)
            if allowed and observed is not None:
                db.row_factory = sqlite3.Row
                # A recorded decision with no matching file is unresolved. Restore
                # a verified denial before considering any new grant.
                try:
                    verify_permission_file(db, core.path, permission_path(core.path, model))
                except (OSError, ValueError) as exc:
                    raise PermissionError("reconcile model permission before granting") from exc
            event(db, task, _permission_kind(model), receipt=digest(encoded))
        _write_plain_replace(core.path, permission_path(core.path, model), encoded)
    return record


def _permission_kind(model):
    return "model_permission_" + digest(model.encode())


class _HistoricalDecision(ValueError):
    """Only the catalog can show a repair action for a verified earlier record."""


def verify_permission_file(db, path, file_path):
    target = plain(file_path)
    info = target.stat()
    if not target.is_file() or info.st_nlink != 1 or not 0 < info.st_size <= MAX_FILE_BYTES:
        raise ValueError("invalid install permission file")
    data = target.read_bytes()
    record = json.loads(data)
    keys = {"model", "task", "attempt", "manifest_hash", "receipt_digest", "allowed"}
    if type(record) is not dict or set(record) not in (keys, keys | {"generation"}):
        raise ValueError("unexpected install permission fields")
    model = identifier(record["model"])
    if target.name != model + ".json" or type(record["allowed"]) is not bool:
        raise ValueError("invalid install permission identity")
    latest = permission_history(db, _permission_kind(model), FLOW)
    if latest or "generation" in record:
        if not latest or not re.fullmatch("[a-f0-9]{32}", record.get("generation", "")):
            raise ValueError("stale permission record")
        if tuple(latest) != (record["task"], digest(data)):
            if (model in dict(SYNTHETIC_CATALOG) and latest[0] == record["task"]
                    and db.execute("SELECT 1 FROM events WHERE kind=? AND task=? AND receipt_ref=?",
                                   (_permission_kind(model), record["task"], digest(data))).fetchone()):
                raise _HistoricalDecision("stale permission record")
            raise ValueError("stale permission record")
    row, spec = fetch(db, record["task"])
    if (row["workflow"] != FLOW or spec["capability"] != CAPABILITY
            or row["state"] != "accepted" or row["current_attempt"] != record["attempt"]
            or spec["input_hash"] != record["manifest_hash"]):
        raise ValueError("install permission unbound to accepted task")
    artifact = Core._artifact(db, row["id"], row)
    if artifact["digest"] != record["receipt_digest"]:
        raise ValueError("install permission receipt mismatch")
    manifest_data = _read_plain(manifest_path(path, spec["input_ref"]), spec["input_hash"])
    manifest = json.loads(manifest_data)
    if manifest["model"] != model:
        raise ValueError("install permission model mismatch")
    if record["allowed"]:
        _verify_decision(db, record["task"], record["attempt"], record["receipt_digest"], True)
        verify_staged(path, record["attempt"], manifest)
    return record


def permissions(path):
    if path is None:
        raise PermissionError("isolated install workflow not enabled")
    with readonly(path) as db:
        return permission_snapshot(path, db)


def permission_snapshot(path, db, *, catalog_recovery=False):
    if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
        raise PermissionError("isolated install workflow not enabled")
    perm_dir = path.parent / "install-v1" / "permissions"
    if not perm_dir.exists() and not perm_dir.is_symlink():
        return {}
    perm_dir = plain(perm_dir)
    if not perm_dir.is_dir():
        raise ValueError("invalid permissions directory")
    result = {}
    for entry in sorted(perm_dir.iterdir()):
        try:
            record = verify_permission_file(db, path, entry)
        except _HistoricalDecision:
            if catalog_recovery:
                continue
            raise
        result[record["model"]] = record
    return result


def _cleanup_evidence(core, db, task, attempt, node, pin, *, absent=False):
    """Bind deletion to the current stopped install, its grant and its audit trail."""
    from .archive import validate_task, validate_install
    row, spec = fetch(db, task)
    if (spec["capability"] != CAPABILITY or row["state"] not in ("failed", "cancelled")
            or not attempt or row["current_attempt"] != attempt):
        raise PermissionError("cleanup requires a failed or cancelled install")
    validate_task(db, row, core.owner, core.slots)
    if row["workflow"] == FLOW:
        validate_install(db, row, core.path)
    att = db.execute("SELECT * FROM attempts WHERE id=? AND task=?", (attempt, task)).fetchone()
    stop = db.execute("SELECT * FROM stops WHERE attempt=?", (attempt,)).fetchone()
    if (not att or not stop or att["ended"] is None or att["node"] != node or att["pin"] != pin
            or db.execute("SELECT 1 FROM leases WHERE attempt=? AND released IS NOT ?",
                          (attempt, att["ended"])).fetchone()):
        raise ValueError("inconsistent install or lease release")
    evidence = stop["evidence_hash"]
    trail = [tuple(r) for r in db.execute(
        "SELECT kind,receipt_ref FROM events WHERE task=? AND attempt=? ORDER BY seq", (task, attempt))]
    stops = [e for e in trail if e[0] in ("owner_verified_stop", "driver_completed", "not_sent")]
    if (absent and stops == [("not_sent", row["fingerprint"])] and stop["source"] == "not_sent"
            and evidence == row["fingerprint"] and not att["session_ref"]):
        return
    if stops != [(stop["source"], evidence)] or not att["session_ref"]:
        raise ValueError("inconsistent stop evidence")
    review = db.execute("SELECT * FROM reviews WHERE attempt=?", (attempt,)).fetchone()
    artifact = db.execute("SELECT * FROM artifacts WHERE attempt=?", (attempt,)).fetchone()
    if stop["source"] == "owner_verified_stop":
        if att["phase"] not in ("failed", "cancelled") or review or artifact:
            raise ValueError("invalid confirmed stop")
    elif stop["source"] == "driver_completed":
        if (att["phase"] != "review" or not artifact or artifact["task"] != task
                or artifact["origin"] != node or artifact["digest"] != evidence
                or artifact["version"] != att["revision"]):
            raise ValueError("invalid completed install")
        if review:
            if (review["verdict"] != "failed" or review["digest"] != evidence
                    or review["reviewer"] != core.owner or ("failed", evidence) not in trail):
                raise ValueError("invalid rejection")
        elif not row["revoked"] or ("revoked", None) not in trail:
            raise PermissionError("install still awaiting review")
    else:
        raise PermissionError("undispatched install cannot own staged assets")


def cleanup_attempt(core, task, attempt, *, confirmed):
    """Remove staged residue for a stopped failed/cancelled attempt without touching other files."""
    _check_enabled(core)
    if confirmed is not True:
        raise PermissionError("cleanup confirmation required")
    if not isinstance(task, str) or not re.fullmatch(r"[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    target_dir = staged_dir(core.path, attempt)
    removed = []
    with selecting(core.path), readonly(core.path) as db:
        info = inspect(core.path, task)
        absent = not target_dir.exists() and not target_dir.is_symlink()
        _cleanup_evidence(core, db, task, attempt, NODE, info["pin"], absent=absent)
        if absent:
            return {"cleaned": True, "removed_files": [], "attempt": attempt, "task": task}
        checked_dir = plain(target_dir)
        if not checked_dir.is_dir():
            raise ValueError("invalid staged attempt directory")
        manifest = info["manifest"]
        expected = {f["name"]: f for f in manifest["files"]}
        verified = []
        # Never delete an earlier entry before validating every later one.
        for item in sorted(checked_dir.iterdir()):
            entry = expected.get(item.name)
            if not entry or item.parent != checked_dir:
                raise ValueError("unregistered staged residue")
            data = _read_plain(item, entry["digest"], entry["size"])
            if len(data) != entry["size"]:
                raise ValueError("unexpected residue size")
            verified.append((item, item.lstat()))
        for item, stamp in verified:
            current = plain(item).lstat()
            if (not os.path.samestat(stamp, current) or current.st_nlink != 1
                    or current.st_ctime_ns != stamp.st_ctime_ns or current.st_mtime_ns != stamp.st_mtime_ns):
                raise ValueError("staged file changed during cleanup")
            item.unlink()
            removed.append(item.name)
        checked_dir.rmdir()
        if checked_dir.exists() or checked_dir.is_symlink():
            raise ValueError("staged directory reappeared")
        syncdir(checked_dir.parent)
    return {"cleaned": True, "removed_files": removed, "attempt": attempt, "task": task}


SYNTHETIC_CATALOG = (
    ("synthetic_qwen_tiny", "合成轻量文本模型 Qwen-Tiny"),
    ("synthetic_llama_tiny", "合成轻量文本模型 Llama-Tiny"),
    ("synthetic_gemma_tiny", "合成轻量文本模型 Gemma-Tiny"),
    ("synthetic_mistral_tiny", "合成轻量文本模型 Mistral-Tiny"),
    ("synthetic_phi_tiny", "合成轻量文本模型 Phi-Tiny"),
)


def catalog_manifest(model_id):
    valid = {mid for mid, _ in SYNTHETIC_CATALOG}
    if type(model_id) is not str or model_id not in valid:
        raise ValueError("unknown catalog model")
    payload = f"synthetic-catalog-v1:{model_id}".encode("utf-8")
    return {
        "model": model_id,
        "files": [{"name": "manifest.bin", "size": len(payload), "digest": digest(payload)}],
    }


def catalog_status(path):
    if not enabled(path):
        raise PermissionError("isolated install workflow not enabled")
    by_model = {}
    residues = {}
    with selecting(path), readonly(path) as db:
        perms = permission_snapshot(path, db, catalog_recovery=True)
        revisions = {key: _decision(db, key) for key, _ in SYNTHETIC_CATALOG}
        rows = db.execute(
            "SELECT *,rowid AS position FROM tasks WHERE workflow=? ORDER BY rowid",
            (FLOW,),
        ).fetchall()
        for row in rows:
            spec = json.loads(row["spec"])
            mdata = json.loads(_read_plain(manifest_path(path, spec["input_ref"]), spec["input_hash"]))
            model_id = mdata["model"]
            blocked = renewal = None
            if row["state"] in ("waiting_authorization", "queued", "waiting_resource"):
                if spec["deadline"] <= time.time():
                    blocked = "deadline"
                elif row["state"] != "waiting_authorization":
                    try:
                        Core._grant(db, row, NODE, manifest_pin(encode_manifest(mdata)))
                    except PermissionError:
                        blocked = "grant"
                        grant = db.execute("SELECT * FROM grants WHERE task=? AND revision=?",
                                           (row["id"], row["revision"])).fetchone()
                        if (grant and not row["revoked"] and not row["current_attempt"]
                                and grant["node"] == NODE and grant["fingerprint"] == row["fingerprint"]
                                and grant["valid_until"] <= time.time()
                                and model_id in dict(SYNTHETIC_CATALOG) and mdata == catalog_manifest(model_id)
                                and grant["pin"] == manifest_pin(encode_manifest(mdata))):
                            renewal = dict(pin=grant["pin"], previous_until=grant["valid_until"],
                                           until=spec["deadline"])
            if row["state"] in ("failed", "cancelled") and row["current_attempt"]:
                folder = staged_dir(path, row["current_attempt"])
                if folder.exists() or folder.is_symlink():
                    residues.setdefault(model_id, []).append({
                        "task": row["id"], "attempt": row["current_attempt"], "state": row["state"],
                    })
            if model_id not in revisions:
                continue
            manifest = encode_manifest(catalog_manifest(model_id))
            if digest(manifest) != spec["input_hash"]:
                raise ValueError("unexpected catalog manifest")
            by_model[model_id] = {
                "manifest_hash": spec["input_hash"],
                "files": mdata["files"],
                "pin": manifest_pin(manifest),
                "deadline": spec["deadline"],
                "blocked": blocked, "renewal": renewal,
                "position": row["position"],
                "fingerprint": row["fingerprint"],
                "progress": status(db, row)["progress"],
                "task": row["id"],
                "state": row["state"],
                "attempt": row["current_attempt"],
                "revision": row["revision"],
            }
        for entry in by_model.values():
            if entry["state"] not in ("review", "accepted"):
                continue
            row, _ = fetch(db, entry["task"])
            artifact = Core._artifact(db, entry["task"], row)
            if artifact["artifact_ref"] != entry["attempt"]:
                raise ValueError("wrong catalog receipt")
            _read_plain(receipt_path(path, entry["attempt"]), artifact["digest"])
            entry["receipt_digest"] = artifact["digest"]
    items = []
    for model_id, label in SYNTHETIC_CATALOG:
        entry = {"model": model_id, "label": label, "task": None, "state": "not_registered",
                 "permission_revision": revisions[model_id],
                 "permission_incomplete": revisions[model_id] is not None and model_id not in perms,
                 "permitted": bool(perms.get(model_id, {}).get("allowed", False))}
        entry["residues"] = residues.get(model_id, [])
        if model_id in by_model:
            entry.update(by_model[model_id])
        items.append(entry)
    return items


def locate_catalog(path, request_id, model_id, deadline):
    """Identify the registration only. A newer task for this model cannot stand in for it."""
    if type(request_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("expected stable request identifier")
    data = encode_manifest(catalog_manifest(model_id))
    ref = digest(data)
    expected = Request(FLOW, CAPABILITY, ref, ref, deadline).encode()
    with readonly(path) as db:
        if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
            raise PermissionError("isolated install workflow required")
        found = db.execute("SELECT id FROM tasks WHERE request=?", ("install_" + request_id,)).fetchone()
        if not found:
            return {"task": None}
        task = found[0]
        row, _ = fetch(db, task)
        if row["workflow"] != FLOW or row["spec"] != expected:
            raise PermissionError("different install registration")
        if _read_plain(manifest_path(path, ref), ref) != data:
            raise ValueError("catalog manifest mismatch")
        return dict(task=task, state=row["state"], model=model_id, deadline=deadline, request=request_id)


def submit_catalog(core, request_id, model_id, deadline):
    """Register one allowlisted synthetic catalog model; refuse duplicate active/accepted registration."""
    _check_enabled(core)
    manifest = catalog_manifest(model_id)
    return submit(core, request_id, manifest, deadline)


def cancel_catalog(core, task, *, model, revision, fingerprint, confirmed):
    """Only withdraw the displayed unclaimed registration, never stop a later attempt."""
    _check_enabled(core)
    core._owner(OWNER)
    integer(revision, 0)
    info = inspect(core.path, task)
    if confirmed is not True or info["manifest"] != catalog_manifest(model):
        raise PermissionError("catalog withdrawal refused")
    with core._transaction() as db:
        db.row_factory = sqlite3.Row
        row, spec = fetch(db, task)
        if (row["workflow"] != FLOW or row["revision"] != revision or row["fingerprint"] != fingerprint
                or spec["input_hash"] != info["manifest_hash"] or row["current_attempt"] is not None
                or row["state"] not in ("waiting_authorization", "queued", "waiting_resource")):
            raise PermissionError("registration already changed or claimed")
        core._cancel(db, task)
    return inspect(core.path, task)


def renew_catalog(core, task, *, model, revision, fingerprint, pin, until, confirmed):
    """Keep queue position for an unused, expired grant on the same fixed manifest."""
    _check_enabled(core)
    integer(revision)
    integer(until)
    info = inspect(core.path, task)
    if (confirmed is not True or info["state"] not in ("queued", "waiting_resource")
            or info["attempt"] is not None or info["manifest"] != catalog_manifest(model)
            or info["revision"] != revision or info["fingerprint"] != fingerprint
            or info.get("approved_pin") != pin or info["pin"] != pin
            or info["until"] > time.time() or until != info["deadline"]):
        raise PermissionError("catalog renewal refused")
    core.authorize(OWNER, task, NODE, pin, until, expected_revision=revision)
    return inspect(core.path, task)


def run_catalog(core, tasks, *, confirmed):
    """Run one explicitly selected snapshot in registration order. Never replay
    interrupted work, grant permission or accept an artifact on behalf of the owner.
    """
    _check_enabled(core)
    if confirmed is not True or type(tasks) is not list or not 1 <= len(tasks) <= len(SYNTHETIC_CATALOG):
        raise PermissionError("explicit bounded queue required")
    # Freeze all scalar selections before inspecting any task or entering the driver.
    tasks = [item.copy() if type(item) is dict else None for item in tasks]
    entries = []
    for item in tasks:
        if type(item) is not dict or set(item) != {"task", "revision", "fingerprint"}:
            raise ValueError("unexpected catalog entry")
        integer(item["revision"])
        info = inspect(core.path, item["task"])
        model = info["manifest"]["model"]
        if (info["manifest"] != catalog_manifest(model) or info["state"] not in ("queued", "waiting_resource")
                or info["revision"] != item["revision"] or info["fingerprint"] != item["fingerprint"]):
            raise PermissionError("not an authorized catalog entry")
        entries.append((item["task"], model))
    with readonly(core.path) as db:
        # Validate the full batch in one snapshot before the first side effect.
        # Each claim still independently checks its revision and expiry.
        previous = 0
        for (task, model), item in zip(entries, tasks):
            row = db.execute("SELECT *, rowid AS position FROM tasks WHERE id=? AND workflow=?",
                             (task, FLOW)).fetchone()
            if not row or row["position"] <= previous:
                raise ValueError("stale, duplicate or reordered queue")
            if (row["state"] not in ("queued", "waiting_resource") or row["revision"] != item["revision"]
                    or row["fingerprint"] != item["fingerprint"]):
                raise PermissionError("catalog changed")
            Core._grant(db, row, NODE, manifest_pin(encode_manifest(catalog_manifest(model))))
            previous = row["position"]
    completed = []
    for (task, model), item in zip(entries, tasks):
        # A disposable source, derived entirely from the pinned synthetic catalog.
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp).resolve()
            (source / "manifest.bin").write_bytes(f"synthetic-catalog-v1:{model}".encode())
            result = execute(core, task, source, expected_revision=item["revision"])
        if result is None:
            break
        completed.append(result["task"])
    return {"review": completed}
