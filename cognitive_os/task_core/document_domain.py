"""Qualified domain adapter bridging cognitive_os.file_parsers.worker_extract to task_core.Core (A9).

Only exposes deterministic, zero-external-dependency formats (txt, md, csv) executed
inside file_parsers' isolated -I Python worker with resource limits. Never promotes
unverified learning, audio, video, or experimental report artifacts as product features.
"""
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4

from . import Core, Request, digest, fetch, integer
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


def _store(path, target, data):
    with selecting(path):
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        plain(target.parent)
        if target.exists() or target.is_symlink():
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


def submit(core, request_id, *, kind, content_bytes, deadline):
    _check_enabled(core)
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("invalid request_id")
    if kind not in QUALIFIED_FORMATS:
        raise ValueError("unqualified document format")
    if type(content_bytes) is not bytes or not 0 < len(content_bytes) <= MAX_DOC_BYTES:
        raise ValueError("invalid document bytes")
    integer(deadline)
    if not time.time() < deadline <= time.time() + 86400:
        raise ValueError("deadline must be within one day")
    envelope = json.dumps({
        "kind": kind,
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
        envelope = json.loads(_read(_obj_path(path, "inputs", spec["input_ref"]), spec["input_hash"]))
        info = {
            "task": task, "state": row["state"], "attempt": row["current_attempt"],
            "revision": row["revision"], "fingerprint": row["fingerprint"],
            "deadline": spec["deadline"], "kind": envelope["kind"],
            "input_hash": spec["input_hash"], "pin": parser_pin(),
        }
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
