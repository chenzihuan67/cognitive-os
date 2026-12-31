"""Qualified domain adapter bridging cognitive_os.file_parsers.worker_extract to task_core.Core (A9 + B4).

Supports three explicit retention paths (Requirement #17):
- long_term: durable personal asset; originals protected against clear_originals.
- temporary_study: owner may explicitly clear raw originals after acceptance while keeping
  a verified abstract experience record (Requirement #12).
- pure_delegation: task-only processing without promoting to long-term knowledge.
"""
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

from . import Core, Request, digest, fetch, identifier, integer
from .inspection import existing, readonly, selecting
from .. import file_parsers
from ..vault_candidate import plain, syncdir

OWNER = "owner"
FLOW = "isolated_document_extract_v1"
PROJECT = "document_lab"
GOAL = "extract_document_units"
CAPABILITY = "cpu.digest.v1"
NODE = "local-isolated-file-parser"
QUALIFIED_FORMATS = ("txt", "md", "csv")
RETENTION_MODES = ("long_term", "temporary_study", "pure_delegation")
MAX_DOC_BYTES = 262_144


def parser_pin():
    source = Path(file_parsers.__file__).read_bytes()
    return digest(b"isolated-doc-extract-v1:" + source)


def enabled(path):
    if path is None:
        return False
    root = path.parent.parent
    if root.name.casefold() in ("data", "unverified"):
        return False
    with readonly(path) as db:
        return bool(db.execute("""SELECT 1 FROM authority, workflows WHERE owner=? AND id=?
            AND project=? AND goal_ref=? AND graph_version=1 AND state='open'""",
                               (OWNER, FLOW, PROJECT, GOAL)).fetchone())


def _owner_core(path):
    if not enabled(path):
        raise PermissionError("isolated document workflow not enabled")
    with readonly(path) as db:
        slots = db.execute("SELECT slots FROM authority").fetchone()[0]
    config = path.parent.parent / "instance.toml"
    if existing(config) != path:
        raise ValueError("authority mismatch")
    return Core(config, OWNER, slots)


def _check_enabled(core):
    if not isinstance(core, Core) or core.owner != OWNER or not enabled(core.path):
        raise PermissionError("isolated document workflow not enabled")
    config = core.path.parent.parent / "instance.toml"
    if existing(config) != core.path:
        raise ValueError("authority mismatch")


def _obj_path(path, kind, ref):
    if not isinstance(ref, str) or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})", ref):
        raise ValueError("invalid document object ref")
    return path.parent / "document-v1" / kind / ref


def _store(path, target, data, *, replace=False):
    with selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        if not replace and (target.exists() or target.is_symlink()):
            if plain(target).read_bytes() != data:
                raise ValueError("document object conflict")
            return
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)


def _read(target, expected):
    checked = plain(target)
    info = checked.stat()
    if not checked.is_file() or info.st_nlink != 1:
        raise ValueError("invalid document object")
    data = checked.read_bytes()
    if digest(data) != expected:
        raise ValueError("document object changed")
    return data


def submit(core, request_id, *, kind, content_bytes, deadline,
           retention="long_term", source_label="inline_sample", version="v1"):
    _check_enabled(core)
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("invalid request_id")
    if kind not in QUALIFIED_FORMATS:
        raise ValueError("unqualified document format")
    if retention not in RETENTION_MODES:
        raise ValueError("invalid retention mode")
    identifier(source_label)
    identifier(version)
    if type(content_bytes) is not bytes or not 0 < len(content_bytes) <= MAX_DOC_BYTES:
        raise ValueError("invalid document bytes")
    integer(deadline)
    if not time.time() < deadline <= time.time() + 86400:
        raise ValueError("deadline must be within one day")
    envelope = json.dumps({
        "kind": kind,
        "retention": retention,
        "source_label": source_label,
        "version": version,
        "text": content_bytes.decode("utf-8"),
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ref = digest(envelope)
    _store(core.path, _obj_path(core.path, "inputs", ref), envelope)
    task = core.submit(OWNER, "doc_" + request_id, Request(FLOW, CAPABILITY, ref, ref, deadline))
    return inspect(core.path, task)


def inspect(path, task):
    if not enabled(path):
        raise PermissionError("isolated document workflow not enabled")
    if not isinstance(task, str) or not re.fullmatch(r"[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    with readonly(path) as db:
        row, spec = fetch(db, task)
        if row["workflow"] != FLOW or spec["capability"] != CAPABILITY:
            raise PermissionError("outside document workflow")
        abstract_file = _obj_path(path, "abstracts", task)
        originals_cleared = abstract_file.exists()
        if originals_cleared:
            abs_rec = json.loads(plain(abstract_file).read_bytes())
            kind = abs_rec["kind"]
            retention = abs_rec["retention"]
            source_label = abs_rec["source_label"]
            version = abs_rec["version"]
        else:
            envelope = json.loads(_read(_obj_path(path, "inputs", spec["input_ref"]), spec["input_hash"]))
            kind = envelope["kind"]
            retention = envelope.get("retention", "long_term")
            source_label = envelope.get("source_label", "inline_sample")
            version = envelope.get("version", "v1")
        info = {
            "task": task, "state": row["state"], "attempt": row["current_attempt"],
            "revision": row["revision"], "fingerprint": row["fingerprint"],
            "deadline": spec["deadline"], "kind": kind, "retention": retention,
            "source_label": source_label, "version": version,
            "originals_cleared": originals_cleared,
            "input_hash": spec["input_hash"], "pin": parser_pin(),
        }
        if originals_cleared:
            info["abstract_note"] = abs_rec["abstract_note"]
        if row["state"] in ("review", "accepted"):
            art = Core._artifact(db, task, row)
            out_bytes = _read(_obj_path(path, "outputs", art["artifact_ref"]), art["digest"])
            out_obj = json.loads(out_bytes)
            info.update(artifact_digest=art["digest"], unit_count=len(out_obj["units"]), units=out_obj["units"])
        return info


def authorize(core, task, *, fingerprint, pin, until, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if confirmed is not True or fingerprint != info["fingerprint"] or pin != info["pin"]:
        raise PermissionError("approval mismatch")
    core.authorize(OWNER, task, NODE, info["pin"], until, initial_fingerprint=info["fingerprint"])
    return inspect(core.path, task)


def execute(core, task):
    _check_enabled(core)
    info = inspect(core.path, task)
    if info["revision"] < 1 or info["state"] not in ("queued", "waiting_resource"):
        raise PermissionError("execution refused")
    raw_env = _read(_obj_path(core.path, "inputs", info["input_hash"]), info["input_hash"])
    pin = parser_pin()
    ticket = core.claim(task, NODE, pin, capability=CAPABILITY)
    if ticket is None:
        return None
    session = uuid4().hex
    if not core.dispatch(ticket, NODE, pin, raw_env, session):
        return None
    try:
        envelope = json.loads(raw_env)
        units = file_parsers.worker_extract(envelope["kind"], envelope["text"].encode("utf-8"))
        output = json.dumps({
            "kind": envelope["kind"],
            "retention": envelope.get("retention", "long_term"),
            "source_label": envelope.get("source_label", "inline_sample"),
            "version": envelope.get("version", "v1"),
            "input_hash": info["input_hash"],
            "units": units,
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        _store(core.path, _obj_path(core.path, "outputs", ticket.attempt), output)
        core.completed(ticket, NODE, pin, session, ticket.attempt, output)
        return inspect(core.path, task)
    except Exception:
        core.lost(ticket)
        raise


def review(core, task, *, attempt, artifact_digest, expected_units, accept, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if (info["state"] != "review" or confirmed is not True or type(accept) is not bool
            or attempt != info["attempt"] or artifact_digest != info["artifact_digest"]):
        raise PermissionError("review mismatch")
    if accept and expected_units != info["unit_count"]:
        raise ValueError("independent unit count mismatch")
    output = _read(_obj_path(core.path, "outputs", attempt), artifact_digest)
    evidence = digest(json.dumps({
        "task": task, "attempt": attempt, "artifact_digest": artifact_digest,
        "expected_units": expected_units, "accept": accept,
    }, sort_keys=True).encode())
    core.review(OWNER, task, attempt, output,
                criteria_ref="document_extract_v1", evidence_hash=evidence, accept=accept)
    return inspect(core.path, task)


def clear_originals(core, task, *, abstract_note, confirmed):
    """Explicit owner clearance of temporary_study originals, keeping only abstract experience."""
    _check_enabled(core)
    if confirmed is not True:
        raise PermissionError("explicit clearance confirmation required")
    if not isinstance(abstract_note, str) or not 1 <= len(abstract_note.strip()) <= 2048:
        raise ValueError("abstract_note required")
    info = inspect(core.path, task)
    if info["state"] != "accepted":
        raise PermissionError("only accepted temporary_study assets can be cleared")
    if info["retention"] != "temporary_study":
        raise PermissionError("originals clearance only allowed for temporary_study retention")
    rec = {
        "task": task,
        "kind": info["kind"],
        "retention": info["retention"],
        "source_label": info["source_label"],
        "version": info["version"],
        "input_hash": info["input_hash"],
        "artifact_digest": info["artifact_digest"],
        "abstract_note": abstract_note.strip(),
    }
    _store(core.path, _obj_path(core.path, "abstracts", task),
           json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
           replace=True)
    inp_path = _obj_path(core.path, "inputs", info["input_hash"])
    with selecting(core.path):
        if inp_path.exists():
            plain(inp_path).unlink()
            syncdir(inp_path.parent)
    return inspect(core.path, task)


def list_documents(path):
    if not enabled(path):
        raise PermissionError("isolated document workflow not enabled")
    with readonly(path) as db:
        ids = [r[0] for r in db.execute("SELECT id FROM tasks WHERE workflow=? ORDER BY rowid", (FLOW,)).fetchall()]
    return [inspect(path, tid) for tid in ids]


def search(path, query, *, limit=20):
    if not enabled(path):
        raise PermissionError("isolated document workflow not enabled")
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
        raise ValueError("invalid search query")
    integer(limit, 1, 100)
    needle = query.strip().casefold()
    matches = []
    for doc in list_documents(path):
        if doc["state"] != "accepted":
            continue
        for unit in doc.get("units", ()):
            if needle in unit["text"].casefold():
                matches.append({
                    "task": doc["task"],
                    "source_label": doc["source_label"],
                    "version": doc["version"],
                    "retention": doc["retention"],
                    "location": unit["location"],
                    "text": unit["text"],
                    "artifact_digest": doc["artifact_digest"],
                })
                if len(matches) >= limit:
                    return matches
    return matches


def command(path, args):
    if type(args) is not dict:
        raise ValueError("invalid command")
    core = _owner_core(path)
    op = args.get("operation")
    if op == "list":
        return {"documents": list_documents(path)}
    if op == "search":
        return {"matches": search(path, args["query"], limit=args.get("limit", 20))}
    if op == "submit":
        return submit(
            core, args["request"],
            kind=args["kind"],
            content_bytes=args["text"].encode("utf-8"),
            deadline=args["deadline"],
            retention=args.get("retention", "long_term"),
            source_label=args.get("source_label", "inline_sample"),
            version=args.get("version", "v1"),
        )
    if op == "inspect":
        return inspect(path, args["task"])
    if op == "authorize":
        return authorize(
            core, args["task"],
            fingerprint=args["fingerprint"], pin=args["pin"],
            until=args["until"], confirmed=args["confirmed"],
        )
    if op == "execute":
        return execute(core, args["task"])
    if op == "review":
        return review(
            core, args["task"],
            attempt=args["attempt"], artifact_digest=args["artifact_digest"],
            expected_units=args["expected_units"], accept=args["accept"], confirmed=args["confirmed"],
        )
    if op == "clear_originals":
        return clear_originals(core, args["task"], abstract_note=args["abstract_note"], confirmed=args["confirmed"])
    raise ValueError("unsupported documentTask operation")
