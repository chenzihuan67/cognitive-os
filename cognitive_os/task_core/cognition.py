"""Cognitive assets core: epistemic separation, provenance, contradiction, revision, and withdrawal (C7 + C9).

Directly implements cumulative requirements #01, #07, #09, #12, #14, #17:
- Separates raw_evidence, fact, interpretation, opinion, and abstract_experience.
- Never auto-promotes or auto-deletes long-term assets; requires explicit owner confirmation.
- Preserves provenance (optional verified link to an accepted task_core artifact digest),
  explicit contradictions, unknown markers, versioned revisions, and withdrawal/retirement.
- Stored independently under cognition-v1/ so it survives model/engine replacement and cold backups.
"""
import json
import os
import re
import tempfile
import time
from uuid import uuid4

from . import Core, check_hash, digest, identifier, inspection
from ..vault_candidate import plain, syncdir

KINDS = ("raw_evidence", "fact", "interpretation", "opinion", "abstract_experience")
STATUSES = ("active", "conflicting", "unknown", "retracted", "retired")
MAX_BODY_BYTES = 16384


def _store_dir(path):
    return path.parent / "cognition-v1"


def _record_path(path, entry_id):
    if not isinstance(entry_id, str) or not re.fullmatch(r"[a-f0-9]{32}", entry_id):
        raise ValueError("invalid cognition entry id")
    return _store_dir(path) / (entry_id + ".json")


def _write_record(path, entry_id, record):
    raw = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    target = _record_path(path, entry_id)
    with inspection.selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)
    return record


def read_entry(path, entry_id):
    target = plain(_record_path(path, entry_id))
    info = target.stat()
    if not target.is_file() or info.st_nlink != 1:
        raise ValueError("invalid cognition entry")
    record = json.loads(target.read_bytes())
    expected = record.get("entry_digest")
    body = {k: v for k, v in record.items() if k != "entry_digest"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if digest(canonical) != expected:
        raise ValueError("cognition entry tampered")
    return record


def _seal(body):
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {**body, "entry_digest": digest(canonical)}


def record_entry(path, *, kind, content, source_ref, status="active",
                 task_id=None, artifact_digest=None, contradicts=(), supersedes=None,
                 confirmed=False):
    """Record a typed cognitive entry. Promoting to fact or abstract_experience requires confirmed=True."""
    if kind not in KINDS:
        raise ValueError("unsupported cognitive kind")
    if status not in STATUSES:
        raise ValueError("unsupported cognitive status")
    if kind in ("fact", "abstract_experience") and confirmed is not True:
        raise PermissionError(f"explicit owner confirmation required for {kind}")
    if not isinstance(content, str) or not 1 <= len(content.strip()) <= MAX_BODY_BYTES:
        raise ValueError("invalid cognitive content")
    identifier(source_ref)

    if task_id is not None:
        with inspection.readonly(path) as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row or row["state"] != "accepted":
                raise PermissionError("provenance task must be accepted")
            art = Core._artifact(db, task_id, row)
            if artifact_digest is not None:
                check_hash(artifact_digest)
                if art["digest"] != artifact_digest:
                    raise ValueError("provenance artifact digest mismatch")
            artifact_digest = art["digest"]

    if supersedes is not None:
        prev = read_entry(path, supersedes)
        version = prev["version"] + 1
    else:
        version = 1

    contradict_list = list(contradicts)
    for cid in contradict_list:
        read_entry(path, cid)

    entry_id = uuid4().hex
    body = {
        "id": entry_id,
        "kind": kind,
        "status": "conflicting" if contradict_list and status == "active" else status,
        "version": version,
        "content": content.strip(),
        "source_ref": source_ref,
        "task_id": task_id,
        "artifact_digest": artifact_digest,
        "contradicts": contradict_list,
        "supersedes": supersedes,
        "created_ns": time.time_ns(),
    }
    return _write_record(path, entry_id, _seal(body))


def transition_status(path, entry_id, *, new_status, reason, confirmed):
    """Explicitly retract, retire, or mark unknown/conflicting without deleting history."""
    if confirmed is not True:
        raise PermissionError("explicit confirmation required")
    if new_status not in ("retracted", "retired", "unknown", "conflicting"):
        raise ValueError("unsupported status transition")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512:
        raise ValueError("reason required")
    cur = read_entry(path, entry_id)
    body = {k: v for k, v in cur.items() if k != "entry_digest"}
    body["status"] = new_status
    body["status_reason"] = reason.strip()
    body["updated_ns"] = time.time_ns()
    return _write_record(path, entry_id, _seal(body))


def list_entries(path, *, kind=None, status=None):
    folder = _store_dir(path)
    if not folder.exists():
        return []
    checked = plain(folder)
    items = []
    for p in sorted(checked.iterdir()):
        if p.suffix == ".json":
            rec = read_entry(path, p.stem)
            if kind is not None and rec["kind"] != kind:
                continue
            if status is not None and rec["status"] != status:
                continue
            items.append(rec)
    items.sort(key=lambda r: r["created_ns"])
    return items
