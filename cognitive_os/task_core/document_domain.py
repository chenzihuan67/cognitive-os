"""Qualified domain adapter bridging cognitive_os.file_parsers.worker_extract to task_core.Core (A9 + B4).

Supports three explicit retention paths (Requirement #17):
- long_term: durable personal asset; originals protected against clear_originals.
- temporary_study: owner may explicitly clear raw originals after acceptance while keeping
  a verified abstract experience record (Requirement #12).
- pure_delegation: owner may clear accepted input and output without retaining a learning note.
"""
import base64
from collections import Counter
import csv
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from uuid import uuid4

from . import Core, Request, digest, event, fetch, identifier, integer
from .inspection import PageStamp, existing, readonly, selecting, workflow_enabled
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


OFFICE = ("xlsx", "docx")
BINARY = ("pdf", "png", *OFFICE)


def _reader(kind):
    if kind == "png":
        from . import png_text
        return png_text
    from . import docx_text, pdf_text, xlsx_text
    return {"pdf": pdf_text, "docx": docx_text, "xlsx": xlsx_text}[kind]


def parser_pin(kind=None):
    if kind in BINARY:
        return _reader(kind).pin()
    source = Path(file_parsers.__file__).read_bytes()
    return digest(b"isolated-doc-extract-v1:" + source)


def enabled(path):
    return workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL)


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


def _store(path, target, data):
    with selecting(path):
        _write(target, data)


def _write(target, data):
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    plain(target.parent)
    if target.exists() or target.is_symlink():
        if _read(target, digest(data)) != data:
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


def original_bytes(envelope):
    if envelope["kind"] == "png":
        if "text" in envelope or envelope["retention"] != "long_term":
            raise ValueError("invalid PNG retention")
        data = base64.b64decode(envelope["png_base64"], validate=True)
        reader = _reader("png")
        reader.dimensions(data)
        reader.checked_reference(envelope["ocr_reference"])
        return data
    if envelope["kind"] in OFFICE:
        if "text" in envelope or envelope["retention"] != "long_term":
            raise ValueError("invalid Office envelope")
        data = base64.b64decode(envelope[envelope["kind"]+"_base64"], validate=True)
        if len(data) > MAX_DOC_BYTES or not data.startswith(b"PK\x03\x04"):
            raise ValueError("invalid Office data")
        return data
    if envelope["kind"] != "pdf":
        return envelope["text"].encode()
    if "text" in envelope or envelope["retention"] != "long_term":
        raise ValueError("invalid PDF envelope")
    data = base64.b64decode(envelope["pdf_base64"], validate=True)
    if len(data) > MAX_DOC_BYTES or not data.startswith(b"%PDF-"):
        raise ValueError("invalid PDF data")
    return data


def submit_pdf(core, request_id, *, content_bytes, deadline, source_label, version, trusted):
    """Host-only import. Never pass documents of unknown origin to lab parsers."""
    from . import pdf_text
    if trusted is not True or not pdf_text.available():
        raise PermissionError("trusted PDF and qualified isolated environment required")
    return _submit(core, request_id, kind="pdf", content_bytes=content_bytes, deadline=deadline,
                   retention="long_term", source_label=source_label, version=version)


def submit(core, request_id, *, kind, content_bytes, deadline,
           retention="long_term", source_label="inline_sample", version="v1"):
    if kind not in QUALIFIED_FORMATS:
        raise ValueError("unqualified document format")
    return _submit(core, request_id, kind=kind, content_bytes=content_bytes, deadline=deadline,
                   retention=retention, source_label=source_label, version=version)


def _submit(core, request_id, *, kind, content_bytes, deadline, retention, source_label, version,
            ocr_reference=None):
    _check_enabled(core)
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("invalid request_id")
    if retention not in RETENTION_MODES:
        raise ValueError("invalid retention mode")
    identifier(source_label)
    identifier(version)
    if type(content_bytes) is not bytes or not 0 < len(content_bytes) <= MAX_DOC_BYTES:
        raise ValueError("invalid document bytes")
    integer(deadline)
    if not time.time() < deadline <= time.time() + 86400:
        raise ValueError("deadline must be within one day")
    if kind == "pdf" and not content_bytes.startswith(b"%PDF-"):
        raise ValueError("invalid PDF header")
    envelope = json.dumps({
        "kind": kind,
        "retention": retention,
        "source_label": source_label,
        "version": version,
        **({"ocr_reference": ocr_reference} if kind == "png" else {}),
        **({kind+"_base64": base64.b64encode(content_bytes).decode("ascii")} if kind in BINARY
           else {"text": content_bytes.decode("utf-8")}),
        **({"temporary_request": request_id} if retention == "temporary_study" else {}),
        **({"delegation_request": request_id} if retention == "pure_delegation" else {}),
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ref = digest(envelope)
    with selecting(core.path):
        key = "doc_" + request_id
        with readonly(core.path) as db:
            prior = db.execute("SELECT spec FROM tasks WHERE request=?", (key,)).fetchone()
        if prior and retention == "pure_delegation":
            # Older task-only inputs were shared. Preserve exact replay without
            # recreating the original, including after a later clearance.
            legacy = json.loads(envelope)
            del legacy["delegation_request"]
            old_ref = digest(json.dumps(legacy, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
            if json.loads(prior[0])["input_hash"] == old_ref:
                ref = old_ref
        if not prior:
            _write(_obj_path(core.path, "inputs", ref), envelope)
        task = core.submit(OWNER, key, Request(FLOW, CAPABILITY, ref, ref, deadline))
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
        return read_record(db, path, row, spec)


def _review_evidence(task, attempt, artifact_digest, expected_units, accept):
    return digest(json.dumps({
        "task": task, "attempt": attempt, "artifact_digest": artifact_digest,
        "expected_units": expected_units, "accept": accept,
    }, sort_keys=True).encode())


def _check_acceptance(db, task, attempt, artifact_digest, output, count):
    decision = db.execute("SELECT criteria_ref,evidence_hash FROM reviews WHERE attempt=?", (attempt,)).fetchone()
    if not decision or decision[0] != "document_extract_v1":
        raise ValueError("missing document acceptance")
    if count is None:
        # A partial clearance can hide an output which is still present.
        # Once it has been cleared, do not reconstruct or retain its unit count.
        if not output.exists() and not output.is_symlink():
            return
        count = len(json.loads(_read(output, artifact_digest))["units"])
    if decision[1] != _review_evidence(task, attempt, artifact_digest, count, True):
        raise ValueError("unbound document acceptance")


def read_record(db, path, row, spec):
    """Shared by live inspection and cold validation, never run a parser here."""
    task = row["id"]
    if (spec["input_hash"] != spec["input_ref"] or spec["capability"] != CAPABILITY
            or spec["workflow"] != FLOW):
        raise ValueError("wrong document binding")
    inp = _obj_path(path, "inputs", spec["input_ref"])
    marker = _obj_path(path, "abstracts", task)
    proof = db.execute("""SELECT receipt_ref,kind,attempt,seq FROM events WHERE task=?
                          AND kind IN ('study_clearance','delegation_clearance','refusal_clearance')""", (task,)).fetchall()
    # Revoking after a terminal failure changes only the task state. An
    # in-flight cancellation has no prior failed attempt to clear.
    failed = row["state"] == "failed" or (
        row["state"] == "cancelled" and db.execute(
            "SELECT 1 FROM events WHERE task=? AND attempt=? AND kind='failed'",
            (task, row["current_attempt"])).fetchone() is not None)
    if proof:
        decision = "failed" if proof[0][1] == "refusal_clearance" else "accepted"
        if (len(proof) != 1 or proof[0][2] is not None
                or (decision == "failed" and not failed)
                or (decision == "accepted" and row["state"] != decision)
                or not db.execute("""SELECT 1 FROM events WHERE task=? AND attempt=?
                                  AND kind=? AND seq<?""",
                                  (task, row["current_attempt"], decision, proof[0][3])).fetchone()):
            raise ValueError("clearance requires prior review or parser refusal")
    retired = db.execute("""SELECT receipt_ref,attempt,seq FROM events
                            WHERE task=? AND kind='study_retired'""", (task,)).fetchall()
    if retired:
        if (len(retired) != 1 or len(proof) != 1 or proof[0][1] != "study_clearance"
                or retired[0][0] != proof[0][0] or retired[0][1] is not None
                or retired[0][2] <= proof[0][3]):
            raise ValueError("invalid study retirement")
    if failed:
        rejected = db.execute("SELECT evidence_hash FROM stops WHERE attempt=? AND source='parser_rejected'",
                              (row["current_attempt"],)).fetchone()
        if rejected or db.execute("SELECT 1 FROM reviews WHERE attempt=? AND verdict='failed'",
                                  (row["current_attempt"],)).fetchone():
            return _refused_result(db, path, row, spec, proof, rejected)
    if any(p[1] == "refusal_clearance" for p in proof):
        raise ValueError("refusal clearance without refusal")
    artifact = None
    if row["state"] in ("review", "accepted"):
        artifact = Core._artifact(db, task, row)
        if artifact["artifact_ref"] != row["current_attempt"]:
            raise ValueError("wrong document receipt")
        output = _obj_path(path, "outputs", artifact["artifact_ref"])
    legacy = not proof and marker.exists() and not inp.exists()
    if legacy:
        # B4 removed only the input. The surviving receipt must independently
        # corroborate the metadata. Never trust a sidecar to authorize a deletion.
        if row["state"] != "accepted" or inp.is_symlink():
            raise ValueError("unbound legacy abstract")
        extracted = json.loads(_read(output, artifact["digest"]))
        checked = plain(marker)
        if checked.stat().st_nlink != 1 or not checked.is_file() or checked.stat().st_size > 16384:
            raise ValueError("invalid legacy abstract")
        body = json.loads(checked.read_bytes())
        if (body["task"] != task or body["retention"] != "temporary_study"
                or body["input_hash"] != spec["input_hash"] or body["artifact_digest"] != artifact["digest"]
                or any(body[k] != extracted[k] for k in ("input_hash", "source_label", "kind", "retention", "version"))):
            raise ValueError("inconsistent legacy abstract")
        pending = True
    elif proof:
        if len(proof) != 1 or row["state"] != "accepted":
            raise ValueError("invalid clearance proof")
        payload = _read(marker, proof[0][0])
        body = json.loads(payload)
        mode = "pure_delegation" if proof[0][1] == "delegation_clearance" else "temporary_study"
        if mode == "temporary_study" and _study_record(body, body["abstract_note"]) != payload:
            raise ValueError("invalid study record")
        if mode == "pure_delegation" and _delegation_record(body) != payload:
            raise ValueError("unexpected delegated content")
        if (body["task"] != task or body["retention"] != mode
                or body["input_hash"] != spec["input_hash"] or body["artifact_digest"] != artifact["digest"]):
            raise ValueError("unbound clearance")
        pending = any(f.exists() or f.is_symlink() for f in (inp, output))
    else:
        body = json.loads(_read(inp, spec["input_hash"]))
        pending = marker.exists() or marker.is_symlink()
    info = dict(task=task, state=row["state"], attempt=row["current_attempt"], revision=row["revision"],
                fingerprint=row["fingerprint"], deadline=spec["deadline"], kind=body["kind"],
                retention=body.get("retention", "long_term"), source_label=body.get("source_label", "inline_sample"),
                version=body.get("version", "v1"), originals_cleared=bool(proof) and not pending,
                clearance_pending=pending, input_hash=spec["input_hash"], pin=parser_pin(body["kind"]))
    if info["kind"] == "png":
        info["ocr_reference"] = _reader("png").checked_reference(body["ocr_reference"])
    if row["state"] in ("queued", "waiting_resource"):
        grant = db.execute("SELECT node,pin,valid_until,fingerprint FROM grants WHERE task=? AND revision=?",
                           (task, row["revision"])).fetchone()
        if not grant or grant["node"] != NODE or grant["fingerprint"] != row["fingerprint"]:
            raise ValueError("parser grant mismatch")
        info.update(approved_pin=grant["pin"], until=grant["valid_until"])
    if info["retention"] == "temporary_study":
        info["clearance_revision"] = _clearance_revision(db, task)
        info["discardable"] = pending and not proof and not legacy and artifact is not None
    if artifact:
        info["artifact_digest"] = artifact["digest"]
        if proof or legacy:
            if retired:
                if pending:
                    raise ValueError("retired study has surviving originals")
                info["study_retired"] = True
            elif info["retention"] == "temporary_study":
                info["abstract_note"] = body["abstract_note"]
        elif not pending:
            extracted = json.loads(_read(output, artifact["digest"]))
            if extracted["input_hash"] != info["input_hash"] or extracted["kind"] != info["kind"]:
                raise ValueError("document source mismatch")
            info.update(unit_count=len(extracted["units"]), units=extracted["units"])
            if info["kind"] in BINARY:
                key = info["kind"] + "_evidence"
                info[key] = extracted[key]
                if row["state"] == "accepted":
                    _verify_binary(body, info["units"], info[key])
        if row["state"] == "accepted":
            _check_acceptance(db, task, info["attempt"], artifact["digest"], output, info.get("unit_count"))
    return info


def authorize(core, task, *, fingerprint, pin, until, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if confirmed is not True or fingerprint != info["fingerprint"] or pin != info["pin"]:
        raise PermissionError("approval mismatch")
    core.authorize(OWNER, task, NODE, info["pin"], until, initial_fingerprint=info["fingerprint"])
    return inspect(core.path, task)


def rejection_digest(task, attempt, pin, session, input_hash):
    """Only the fixed local parser driver can attest an observed process exit."""
    return digest(json.dumps([NODE, task, attempt, pin, session, input_hash, 1],
                             separators=(",", ":")).encode())


def _record_rejection(core, ticket, pin, session):
    with core._transaction() as db:
        db.row_factory = sqlite3.Row
        row, spec, active = core._worker(db, ticket)
        if (row["workflow"] != FLOW or spec["capability"] != CAPABILITY
                or row["state"] not in ("running", "cancel_requested")
                or (active["node"], active["pin"], active["session_ref"]) != (NODE, pin, session)):
            raise PermissionError("unbound parser exit")
        receipt = rejection_digest(ticket.task, ticket.attempt, pin, session, active["input_hash"])
        core._end(db, ticket.task, ticket.attempt, "cancelled" if row["revoked"] else "failed",
                  "parser_rejected", receipt)


def execute(core, task, *, trusted_pdfs=None, trusted_docx=frozenset(), trusted_xlsx=frozenset(),
            trusted_png=None, expected_revision=None):
    _check_enabled(core)
    info = inspect(core.path, task)
    if info["revision"] < 1 or info["state"] not in ("queued", "waiting_resource"):
        raise PermissionError("execution refused")
    raw_env = _read(_obj_path(core.path, "inputs", info["input_hash"]), info["input_hash"])
    pin = parser_pin(info["kind"])
    if info["kind"] == "png":
        source = json.loads(raw_env)
        if not _reader("png").matches(trusted_png, original_bytes(source), source["ocr_reference"]):
            raise PermissionError("PNG or reference no longer offered")
    if info["kind"] in OFFICE:
        reader = _reader(info["kind"])
        offered = trusted_xlsx if info["kind"] == "xlsx" else trusted_docx
        if digest(original_bytes(json.loads(raw_env))) not in offered or not reader.available():
            raise PermissionError("trusted Office file and pinned lab required")
    if info["kind"] == "pdf":
        from . import pdf_text
        if trusted_pdfs is not None and digest(original_bytes(json.loads(raw_env))) not in trusted_pdfs:
            raise PermissionError("host no longer offers this PDF")
        if not pdf_text.available():
            raise PermissionError("missing PDF worker dependencies")
    session = uuid4().hex
    ticket = core.claim_dispatch(task, NODE, pin, data=raw_env, session=session,
                                 capability=CAPABILITY,
                                 expected_revision=info["revision"] if expected_revision is None else expected_revision)
    if ticket is None:
        return None
    try:
        envelope = json.loads(raw_env)
        data = original_bytes(envelope)
        try:
            extra = {}
            if envelope["kind"] == "png":
                if not core.dispatch_current(ticket, NODE, pin):
                    raise PermissionError("OCR attempt no longer authorized")
                units, extra["png_evidence"] = _reader("png").observe(
                    data, envelope["ocr_reference"], trusted_png.directory)
            else:
                units = file_parsers.worker_extract(envelope["kind"], data)
            if envelope["kind"] in OFFICE:
                if not core.dispatch_current(ticket, NODE, pin):
                    raise PermissionError("Office attempt no longer authorized")
                extra[envelope["kind"]+"_evidence"] = reader.observe(data)
            if envelope["kind"] == "pdf":
                extra["pdf_evidence"] = pdf_text.observe(data, lambda: core.dispatch_current(ticket, NODE, pin))
        except file_parsers.ParserRejected:
            _record_rejection(core, ticket, pin, session)
            return inspect(core.path, task)
        output = json.dumps({
            "kind": envelope["kind"],
            "retention": envelope.get("retention", "long_term"),
            "source_label": envelope.get("source_label", "inline_sample"),
            "version": envelope.get("version", "v1"),
            "input_hash": info["input_hash"],
            "units": units, **extra,
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        _store(core.path, _obj_path(core.path, "outputs", ticket.attempt), output)
        core.completed(ticket, NODE, pin, session, ticket.attempt, output)
        return inspect(core.path, task)
    except Exception:
        core.lost(ticket)
        raise


def _verify_binary(body, units, evidence):
    kind = body["kind"]
    expected = (body["ocr_reference"],) if kind == "png" else ()
    _reader(kind).verify(original_bytes(body), units, evidence, *expected)


def _verify_original_units(path, info):
    """Check logical units against the original text or independent extraction receipt."""
    raw = _read(_obj_path(path, "inputs", info["input_hash"]), info["input_hash"])
    if info["kind"] in BINARY:
        kind = info["kind"]
        return _verify_binary(json.loads(raw), info["units"], info[kind+"_evidence"])
    text = json.loads(raw)["text"].removeprefix("\ufeff")
    if info["kind"] in ("txt", "md"):
        key = "line"
        originals = ((n, line) for n, line in enumerate(text.splitlines(), 1) if line.strip())
    elif info["kind"] == "csv":
        key = "record"
        originals = enumerate(csv.reader(io.StringIO(text, newline=""), strict=True), 1)
    else:
        raise ValueError("no independent check for this document format")
    units = iter(info["units"])
    try:
        for position, value in originals:
            unit = next(units, None)
            if (not unit or set(unit["location"]) != {key}
                    or type(unit["location"][key]) is not int or unit["location"][key] != position):
                raise ValueError("document location mismatch")
            observed = json.loads(unit["text"]) if key == "record" else unit["text"]
            if observed != value:
                raise ValueError("document content mismatch")
    except csv.Error as exc:
        raise ValueError("invalid original record") from exc
    if next(units, None) is not None:
        raise ValueError("unexpected document unit")


def review(core, task, *, attempt, artifact_digest, expected_units, accept, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if (info["state"] != "review" or confirmed is not True or type(accept) is not bool
            or attempt != info["attempt"] or artifact_digest != info["artifact_digest"]):
        raise PermissionError("review mismatch")
    integer(expected_units, 0)
    if accept and expected_units != info["unit_count"]:
        raise ValueError("independent unit count mismatch")
    if accept:
        _verify_original_units(core.path, info)
    output = _read(_obj_path(core.path, "outputs", attempt), artifact_digest)
    evidence = _review_evidence(task, attempt, artifact_digest, expected_units, accept)
    core.review(OWNER, task, attempt, output,
                criteria_ref="document_extract_v1", evidence_hash=evidence, accept=accept)
    return inspect(core.path, task)


def _check_abstract(original, note, *, kind):
    """Bound literal reuse, not semantic similarity. Index only the short owner note."""
    import unicodedata

    def compact(text):
        return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                       if not c.isspace() and unicodedata.category(c) != "Cf")

    source, abstract = compact(original), compact(note)
    if source and source in abstract:
        raise ValueError("abstract contains the full original")
    width = 32
    if len(abstract) >= width:
        chunks = {abstract[i:i+width] for i in range(len(abstract)-width+1)}

        def reject_excerpt(text):
            if any(text[i:i+width] in chunks for i in range(len(text)-width+1)):
                raise ValueError("abstract contains a long original excerpt")

        reject_excerpt(source)
        if kind == "csv":
            # Quoted fields differ from both the decoded cells and the parser's JSON rows.
            # Rebuild from the bound input even during interrupted clearance recovery.
            for row in csv.reader(io.StringIO(original, newline=""), strict=True):
                reject_excerpt(compact(json.dumps(row, ensure_ascii=False)))
                for cell in row:
                    reject_excerpt(compact(cell))


def _study_record(info, note):
    if type(note) is not str or not 1 <= len(note.strip()) <= 2048:
        raise ValueError("abstract_note required")
    record = {k: info[k] for k in ("task", "kind", "retention", "source_label", "version",
                                   "input_hash", "artifact_digest")}
    record["abstract_note"] = note.strip()
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def find_study_notes(path, query, *, page=1, snapshot=None):
    """Search only committed, fully cleared study abstracts. Do not open unrelated sources."""
    if type(query) is not str or not 1 <= len(query.strip()) <= 200:
        raise ValueError("study search phrase required")
    return _study_page(path, query.strip().casefold(), page, snapshot)


def _study_page(path, needle, page, snapshot):
    """A null needle is reserved for the explicit clearance index."""
    integer(page)
    size, total = 10, 0
    matches = []
    stamp = PageStamp(needle, size, flat=True)
    with selecting(path), readonly(path) as db:
        if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
            raise PermissionError("isolated document workflow not enabled")
        for task, receipt, stamp_ns in db.execute(
                "SELECT task, receipt_ref, at FROM events WHERE kind='study_clearance' ORDER BY seq DESC"):
            info = read_record(db, path, *fetch(db, task))
            if info["retention"] != "temporary_study" or not info["originals_cleared"] or info.get("study_retired"):
                continue
            note = info["abstract_note"]
            if digest(_study_record(info, note)) != receipt:
                raise ValueError("study note receipt mismatch")
            if needle is not None and needle not in note.casefold():
                continue
            stamp.add((task, receipt) if needle is not None else (task, receipt, stamp_ns))
            if total // size == page - 1:
                matches.append({k: info[k] for k in ("task", "source_label", "version",
                                                      "input_hash", "artifact_digest")})
                if needle is None:
                    matches[-1]["recorded_ms"] = stamp_ns // 1_000_000
            total += 1
    token = stamp.finish()
    if (page != 1 or snapshot is not None) and snapshot != token:
        raise PermissionError("study results changed")
    pages = max(1, (total + size - 1) // size)
    if page > pages:
        raise ValueError("invalid study page")
    return dict(matches=matches, total=total, page=page, pages=pages, snapshot=token)


def _compare_studies(path, refs):
    """Resolve two explicit, committed experiences together. Never open an original."""
    if type(refs) is not list or len(refs) != 2:
        raise ValueError("two study references required")
    for ref in refs:
        if type(ref) is not dict or set(ref) != {"task", "input_hash", "artifact_digest"}:
            raise ValueError("invalid study reference")
        identifier(ref["task"])
    if refs[0]["task"] == refs[1]["task"]:
        raise ValueError("different studies required")
    notes = []
    with selecting(path), readonly(path) as db:
        if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
            raise PermissionError("isolated document workflow required")
        for ref in refs:
            task = ref["task"]
            if not db.execute("SELECT 1 FROM events WHERE task=? AND kind='study_clearance'", (task,)).fetchone():
                raise PermissionError("committed study required")
            info = read_record(db, path, *fetch(db, task))
            if (not info["originals_cleared"] or info.get("study_retired")
                    or info["retention"] != "temporary_study"
                    or any(info[key] != ref[key] for key in ref)):
                raise PermissionError("study unavailable")
            notes.append(dict(task=task, note=info["abstract_note"]))
    return dict(items=notes, read_only=True)


def study_note(path, task, *, input_hash, artifact_digest):
    """Return only the chosen abstract. An orphan marker is never a deletion permit."""
    with selecting(path):
        info = inspect(path, task)
        if (info["state"] != "accepted" or info["retention"] != "temporary_study"
                or info["input_hash"] != input_hash or info["artifact_digest"] != artifact_digest
                or info.get("study_retired") or not (info["originals_cleared"] or info["clearance_pending"])):
            raise PermissionError("no retained study note")
        marker = plain(_obj_path(path, "abstracts", task))
        if not marker.is_file() or marker.stat().st_nlink != 1 or marker.stat().st_size > 16384:
            raise ValueError("invalid study marker")
        payload = marker.read_bytes()
        note = json.loads(payload)["abstract_note"]
        if _study_record(info, note) != payload:
            raise ValueError("mismatched study marker")
        with readonly(path) as db:
            proof = db.execute("SELECT receipt_ref FROM events WHERE task=? AND kind='study_clearance'",
                               (task,)).fetchone()
        if proof and proof[0] != digest(payload):
            raise ValueError("clearance receipt mismatch")
        return dict(note=note, recorded=bool(proof), cleared=info["originals_cleared"])


def _clearance_revision(db, task):
    return db.execute("SELECT count(*) FROM events WHERE task=? AND kind='study_discard'", (task,)).fetchone()[0]


def discard_pending(core, task, *, abstract_note, revision, confirmed):
    """Withdraw only an uncommitted draft while both accepted originals still verify."""
    _check_enabled(core)
    integer(revision, 0)
    if confirmed is not True:
        raise PermissionError("explicit owner decision required")
    with selecting(core.path):
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec = fetch(db, task)
            if row["workflow"] != FLOW or row["state"] != "accepted":
                raise PermissionError("accepted document required")
            info = read_record(db, core.path, row, spec)
            if (info["retention"] != "temporary_study" or not info["clearance_pending"]
                    or info["clearance_revision"] != revision or "abstract_note" in info):
                raise PermissionError("only an uncommitted draft can be withdrawn")
            marker = _obj_path(core.path, "abstracts", task)
            receipt = digest(_study_record(info, abstract_note))
            _read(marker, receipt)
            raw = _read(_obj_path(core.path, "outputs", info["attempt"]), info["artifact_digest"])
            extracted = json.loads(raw)
            if extracted["input_hash"] != info["input_hash"] or extracted["kind"] != info["kind"]:
                raise ValueError("source mismatch")
            _verify_original_units(core.path, dict(info, units=extracted["units"]))
            event(db, task, "study_discard", receipt=receipt)
        # Commit the new revision first so stale continue requests cannot clear the originals.
        _read(marker, receipt)
        marker.unlink()
        syncdir(marker.parent)
    return inspect(core.path, task)


def _delegation_record(info):
    record = {k: info[k] for k in ("task", "kind", "retention", "source_label", "version",
                                   "input_hash", "artifact_digest")}
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _refusal_record(info, parser):
    if not parser:
        return _delegation_record(info)
    keys = ("task", "kind", "retention", "source_label", "version", "input_hash", "parser_exit")
    return json.dumps({k: info[k] for k in keys}, sort_keys=True, separators=(",", ":")).encode()


def _refused_result(db, path, row, spec, proof, rejected):
    """A verified parser exit has no output. An owner refusal has an artifact."""
    from .archive import validate_task
    task, attempt = row["id"], row["current_attempt"]
    owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
    reviews = validate_task(db, row, owner, slots)
    if owner != OWNER or spec["max_attempts"] != 1:
        raise ValueError("unverified refusal scope")
    inp = _obj_path(path, "inputs", spec["input_ref"])
    output = _obj_path(path, "outputs", attempt)
    marker = _obj_path(path, "abstracts", task)
    hold = _obj_path(path, "clearance-holds", task)
    if rejected:
        if reviews or output.exists() or output.is_symlink():
            raise ValueError("unexpected parser result")
        result = rejected[0]
    else:
        if (len(reviews) != 1 or reviews[0]["verdict"] != "failed" or reviews[0]["attempt"] != attempt
                or reviews[0]["criteria_ref"] != "document_extract_v1"):
            raise ValueError("unverified document refusal")
        result = reviews[0]["digest"]
        art = db.execute("SELECT artifact_ref,origin FROM artifacts WHERE attempt=?", (attempt,)).fetchone()
        if not art or tuple(art) != (attempt, NODE):
            raise ValueError("unbound refused artifact")
    if proof:
        if len(proof) != 1 or proof[0][1] != "refusal_clearance":
            raise ValueError("unexpected refusal proof")
        raw = _read(marker, proof[0][0])
        body = json.loads(raw)
        if (body["retention"] not in ("temporary_study", "pure_delegation")
                or body["task"] != task or body["input_hash"] != spec["input_hash"]
                or body["parser_exit" if rejected else "artifact_digest"] != result
                or _refusal_record(body, rejected) != raw):
            raise ValueError("incorrect refusal marker")
        pending = any(f.exists() or f.is_symlink() for f in (inp, output))
    else:
        body = json.loads(_read(inp, spec["input_hash"]))
        pending = marker.exists() or marker.is_symlink()
    pending = pending or hold.exists() or hold.is_symlink()
    return dict(task=task, state=row["state"], attempt=attempt, revision=row["revision"],
                fingerprint=row["fingerprint"], deadline=spec["deadline"], kind=body["kind"],
                retention=body.get("retention", "long_term"), source_label=body.get("source_label", "inline_sample"),
                version=body.get("version", "v1"), originals_cleared=bool(proof) and not pending,
                clearance_pending=pending, input_hash=spec["input_hash"], pin=parser_pin(body["kind"]),
                refused_digest=result, parser_rejected=bool(rejected))


def clear_refused(core, task, *, attempt, input_hash, refused_digest, confirmed):
    _check_enabled(core)
    info = inspect(core.path, task)
    if (confirmed is not True or info["state"] not in ("failed", "cancelled")
            or info["retention"] not in ("temporary_study", "pure_delegation")
            or not info.get("refused_digest") or info["refused_digest"] != refused_digest
            or info["attempt"] != attempt or info["input_hash"] != input_hash):
        raise PermissionError("explicit matching refusal required")
    parser = info["parser_rejected"]
    record = _refusal_record(dict(info, parser_exit=refused_digest, artifact_digest=refused_digest), parser)
    return _clear(core, info, record, "refusal_clearance")


def clear_delegation(core, task, *, input_hash, artifact_digest, confirmed):
    """No learning note. Bind the owner's clearance to one accepted input and output."""
    _check_enabled(core)
    info = inspect(core.path, task)
    if (confirmed is not True or info["state"] != "accepted" or info["retention"] != "pure_delegation"
            or info["input_hash"] != input_hash or info["artifact_digest"] != artifact_digest):
        raise PermissionError("accepted delegated input and result required")
    return _clear(core, info, _delegation_record(info), "delegation_clearance")


def clear_originals(core, task, *, abstract_note, confirmed, revision=0):
    """Explicit owner clearance of temporary_study originals, keeping only abstract experience."""
    _check_enabled(core)
    if confirmed is not True:
        raise PermissionError("explicit clearance confirmation required")
    integer(revision, 0)
    info = inspect(core.path, task)
    if info["state"] != "accepted":
        raise PermissionError("only accepted temporary_study assets can be cleared")
    if info["retention"] != "temporary_study":
        raise PermissionError("originals clearance only allowed for temporary_study retention")
    encoded = _study_record(info, abstract_note)
    return _clear(core, info, encoded, "study_clearance", revision=revision, abstract_note=abstract_note)


def _clear(core, info, encoded, decision, *, revision=None, abstract_note=None):
    task = info["task"]
    marker = _obj_path(core.path, "abstracts", task)
    originals = [(_obj_path(core.path, "inputs", info["input_hash"]), info["input_hash"])]
    # Without an output file the update gate needs a separate metadata-only hold.
    hold = _obj_path(core.path, "clearance-holds", task) if info.get("parser_rejected") else None
    if hold is None:
        originals.append((_obj_path(core.path, "outputs", info["attempt"]),
                          info.get("artifact_digest") or info["refused_digest"]))
    with selecting(core.path):
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            current = read_record(db, core.path, *fetch(db, task))
            if current != info or (decision == "refusal_clearance" and not current.get("refused_digest")):
                raise PermissionError("document changed before clearance")
            if revision is not None and _clearance_revision(db, task) != revision:
                raise PermissionError("stale clearance decision")
            proof = db.execute("SELECT receipt_ref FROM events WHERE task=? AND kind=?",
                               (task, decision)).fetchone()
            if proof and proof[0] != digest(encoded):
                raise PermissionError("cannot replace retained abstract")
            if any(json.loads(spec)["input_hash"] == info["input_hash"] for spec, in
                   db.execute("SELECT spec FROM tasks WHERE workflow=? AND id!=?", (FLOW, task))):
                raise PermissionError("shared document requires independent review")
            for item, expected in originals:
                missing_legacy_input = info["clearance_pending"] and "abstract_note" in info and item == originals[0][0]
                if (not proof and not missing_legacy_input) or item.exists() or item.is_symlink():
                    raw = _read(item, expected)
                    if not proof and abstract_note is not None and item == originals[0][0]:
                        original = json.loads(raw)["text"].removeprefix("\ufeff")
                        _check_abstract(original, abstract_note, kind=info["kind"])
            if hold is not None and not info["originals_cleared"]:
                _write(hold, b"pending")
            _write(marker, encoded)
            if not proof:
                # Commit the exact owner decision before either unlink. Any
                # surviving original keeps backup blocked and search disabled.
                event(db, task, decision, receipt=digest(encoded))
        for item, expected in originals:
            if item.exists() or item.is_symlink():
                _read(item, expected)
                item.unlink()
                syncdir(item.parent)
        if hold is not None and (hold.exists() or hold.is_symlink()):
            _read(hold, digest(b"pending"))
            hold.unlink()
            syncdir(hold.parent)
    return inspect(core.path, task)


def list_documents(path):
    return list(_records(path))


def _records(path):
    """Stream fully validated records within one read transaction. Exhaust before returning a projection."""
    if path is None:
        raise PermissionError("isolated document workflow not enabled")
    with readonly(path) as db:
        if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
            raise PermissionError("isolated document workflow not enabled")
        for tid, in db.execute("SELECT id FROM tasks WHERE workflow=? ORDER BY rowid", (FLOW,)):
            if not isinstance(tid, str) or not re.fullmatch(r"[a-f0-9]{32}", tid):
                raise ValueError("invalid task")
            yield read_record(db, path, *fetch(db, tid))


def table_cells(kind, unit):
    if kind not in ("csv", "xlsx") and not (
            kind == "docx" and unit["location"].get("kind") == "table_row"):
        return None
    cells = json.loads(unit["text"])
    if not isinstance(cells, list) or any(type(cell) is not str for cell in cells):
        raise ValueError("invalid stored row")
    return cells


def _matches(path, query, *, document=None):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
        raise ValueError("invalid search query")
    needle = query.strip().casefold()
    for doc in (_records(path) if document is None else (document,)):
        if doc["state"] != "accepted" or doc["retention"] == "pure_delegation":
            continue
        for index, unit in enumerate(doc.get("units", ())):
            cells = table_cells(doc["kind"], unit)
            if cells is not None:
                columns = [n for n, cell in enumerate(cells, 1) if needle in cell.casefold()]
                if not columns:
                    continue
            elif needle not in unit["text"].casefold():
                continue
            yield {
                "task": doc["task"],
                "index": index,
                **({"matched_columns": columns} if cells is not None else {}),
                "input_hash": doc["input_hash"],
                "source_label": doc["source_label"],
                "version": doc["version"],
                "retention": doc["retention"],
                "location": unit["location"],
                "text": unit["text"],
                "artifact_digest": doc["artifact_digest"],
            }


def search(path, query, *, limit=20):
    integer(limit, 1, 100)
    # Keep validating records beyond the limit. A damaged later source
    # must invalidate the projection even when the first page is full.
    hits = []
    for hit in _matches(path, query):
        if len(hits) < limit:
            hits.append(hit)
    return hits


def search_page(path, query, *, page=1, snapshot=None):
    return _match_page(path, query, page, snapshot, None)


def _match_page(path, query, page, snapshot, document):
    """Stable page boundaries without caching search text or retaining cleared hits."""
    integer(page)
    size = 20
    start = (page-1)*size
    matches = []
    binding = PageStamp(query, size)
    previous = None
    count = 0
    for hit in _matches(path, query, document=document):
        if hit["task"] != previous:
            previous = hit["task"]
            binding.add((previous, hit["input_hash"], hit["artifact_digest"]))
        if start <= count < start+size:
            matches.append(hit)
        count += 1
    scope = () if document is None else ("single", document["task"], document["input_hash"], document["artifact_digest"])
    stamp = binding.finish(count, *scope)
    if (snapshot is not None or page != 1) and snapshot != stamp:
        raise PermissionError("search results changed")
    pages = max(1, (count+size-1)//size)
    if page > pages:
        raise ValueError("invalid search page")
    return dict(matches=matches, page=page, pages=pages, total=count, snapshot=stamp)


def cite(path, task, *, index, input_hash, artifact_digest):
    """Resolve an accepted result back to its original logical line or CSV record."""
    integer(index, 0)
    with selecting(path):
        doc = inspect(path, task)
        if (doc["state"] != "accepted" or doc["retention"] == "pure_delegation"
                or doc["input_hash"] != input_hash or doc["artifact_digest"] != artifact_digest
                or index >= len(doc.get("units", ()))):
            raise PermissionError("citation is stale or unavailable")
        raw = _read(_obj_path(path, "inputs", input_hash), input_hash)
        content = original_bytes(json.loads(raw))
        text = content.decode("utf-8-sig") if doc["kind"] not in BINARY else None
        unit = doc["units"][index]
        if doc["kind"] == "xlsx":
            original = json.loads(unit["text"])
        elif doc["kind"] == "docx":
            original = json.loads(unit["text"]) if unit["location"]["kind"] == "table_row" else unit["text"]
        elif doc["kind"] in ("pdf", "png"):
            original = unit["text"]
        elif doc["kind"] == "csv":
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            position = unit["location"]["record"]
            integer(position)
            try:
                original = next((row for i, row in enumerate(reader, 1) if i == position), None)
            except csv.Error as exc:
                raise ValueError("invalid CSV") from exc
            if original is None or original != json.loads(unit["text"]):
                raise ValueError("record mismatch")
        else:
            lines = text.splitlines()
            position = unit["location"]["line"]
            integer(position, 1, len(lines))
            original = lines[position - 1]
            if original != unit["text"]:
                raise ValueError("line mismatch")
        raw_ocr = {}
        if doc["kind"] == "png" and "spacing" in unit["location"]:
            raw_ocr["ocr_raw"] = doc["png_evidence"]["result"]["lines"][index]["text"]
        return dict(task=task, location=unit["location"], source_label=doc["source_label"], **raw_ocr,
                    version=doc["version"], original=original, content_digest=digest(content),
                    input_hash=input_hash, artifact_digest=artifact_digest)


def _long_term_csv(path, task, input_hash, artifact_digest):
    return _long_term_table(path, task, input_hash, artifact_digest, "csv")


def _long_term_table(path, task, input_hash, artifact_digest, kind):
    with selecting(path):
        doc = inspect(path, task)
        if (doc["state"] != "accepted" or doc["kind"] != kind or doc["retention"] != "long_term"
                or doc["input_hash"] != input_hash or doc["artifact_digest"] != artifact_digest
                or not doc.get("units")):
            raise PermissionError("accepted long-term table required")
        raw = _read(_obj_path(path, "inputs", input_hash), input_hash)
    return doc, raw


def csv_totals(path, task, *, input_hash, artifact_digest):
    """Read-only grouped view of verified long-term CSV records, not a new approval."""
    return _totals(*_long_term_csv(path, task, input_hash, artifact_digest))


def _totals(doc, raw):
    from ..studio_tools import report
    task, input_hash, artifact_digest = doc["task"], doc["input_hash"], doc["artifact_digest"]
    content = json.loads(raw)["text"].encode()
    # The original Studio calculator reads raw bytes. Independently group the
    # accepted parser's logical records, including missing values and signed sums.
    calculated = json.loads(report(content))
    grouped = {}
    for number, unit in enumerate(doc["units"], 1):
        cells = json.loads(unit["text"])
        if unit["location"] != {"record": number} or type(cells) is not list or len(cells) != 2:
            raise ValueError("invalid record location or shape")
        if number == 1:
            if cells != ["id", "amount"]:
                raise ValueError("expected id,amount")
            continue
        name, value = cells
        if (type(name) is not str or not name.strip() or type(value) is not str
                or (value and not re.fullmatch("-?[0-9]{1,18}", value))):
            raise ValueError("invalid accepted amount")
        amounts, records = grouped.setdefault(name, ([], []))
        records.append(number)
        if value:
            amounts.append(int(value))
    rows = []
    for name, (amounts, records) in sorted(grouped.items()):
        total = sum(amounts) if amounts else None
        counts = dict(rows=len(records), missing=len(records) - len(amounts))
        expected = dict(known_sum=total, **counts)
        if json.dumps(calculated.get(name), sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError("calculation disagrees with accepted records")
        # Decimal text preserves full precision in browsers and downstream JSON readers.
        rows.append(dict(id=name, known_sum=str(total) if total is not None else None,
                         records=records, **counts))
    if not rows or len(rows) != len(calculated):
        raise ValueError("mismatched report groups")
    view = dict(schema="csv-totals:1", task=task, input_hash=input_hash, artifact_digest=artifact_digest,
                source_label=doc["source_label"], version=doc["version"], content_digest=digest(content),
                rows=rows)
    payload = json.dumps(view, ensure_ascii=False, sort_keys=True, indent=2)
    return dict(payload=payload, digest=digest(payload.encode()))


def _offered(path, doc, offers):
    kind = doc["kind"]
    if kind not in BINARY:
        return True
    if not offers[kind] or not _reader(kind).available():
        return False
    ref = doc["input_hash"]
    envelope = json.loads(_read(_obj_path(path, "inputs", ref), ref))
    if kind == "png":
        return _reader(kind).matches(offers[kind], original_bytes(envelope), envelope["ocr_reference"])
    return digest(original_bytes(envelope)) in offers[kind]


def command(path, args, *, trusted_pdfs=frozenset(), trusted_docx=frozenset(), trusted_xlsx=frozenset(),
            trusted_png=None):
    if type(args) is not dict:
        raise ValueError("invalid command")
    op = args.get("operation")
    from .control import _fields
    if op in ("find_study_notes", "study_index", "study_note", "recall_study", "compare_studies"):
        if path is None or existing(path.parent.parent / "instance.toml") != path:
            raise PermissionError("isolated authority required")
        if op == "compare_studies":
            _fields(args, "refs")
            return _compare_studies(path, args["refs"])
        if op == "study_index":
            _fields(args, optional=("page", "snapshot"))
            return _study_page(path, None, args.get("page", 1), args.get("snapshot"))
        if op == "find_study_notes":
            _fields(args, "query", optional=("page", "snapshot"))
            return find_study_notes(path, args["query"], page=args.get("page", 1), snapshot=args.get("snapshot"))
        _fields(args, "task", "input_hash", "artifact_digest")
        result = study_note(path, args["task"], input_hash=args["input_hash"],
                            artifact_digest=args["artifact_digest"])
        if op == "recall_study" and not (result["recorded"] and result["cleared"]):
            raise PermissionError("committed clearance required for reuse")
        return result
    if op == "search_document":
        _fields(args, "task", "input_hash", "artifact_digest", "query", optional=("page", "snapshot"))
        if path is None or existing(path.parent.parent / "instance.toml") != path:
            raise PermissionError("isolated authority required")
        with selecting(path):
            doc = inspect(path, args["task"])
            if (doc["state"] != "accepted" or doc["retention"] == "pure_delegation"
                    or doc["originals_cleared"] or doc["clearance_pending"]
                    or doc["input_hash"] != args["input_hash"] or doc["artifact_digest"] != args["artifact_digest"]):
                raise PermissionError("selected document unavailable")
            return _match_page(path, args["query"], args.get("page", 1), args.get("snapshot"), doc)
    if op == "result_compare":
        from .results import compare
        _fields(args, "left", "right", optional=("page",))
        if path is None or existing(path.parent.parent / "instance.toml") != path:
            raise PermissionError("isolated authority required")
        with selecting(path), readonly(path) as db:
            if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
                raise PermissionError("document workflow required")
            return compare(db, path, args["left"], args["right"], args.get("page", 1))
    if op in ("check_retirement", "check_study_clearance"):
        clearing = op == "check_study_clearance"
        fields = ("revision",) if clearing else ()
        _fields(args, "task", "input_hash", "artifact_digest", "note_digest", *fields)
        task = identifier(args["task"])
        if path is None or existing(path.parent.parent / "instance.toml") != path:
            raise PermissionError("isolated authority required")
        with selecting(path), readonly(path) as db:
            if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
                raise PermissionError("document workflow required")
            info = read_record(db, path, *fetch(db, task))
            if clearing:
                integer(args["revision"], 0)
                if (info["retention"] != "temporary_study" or info["state"] != "accepted"
                        or not info["originals_cleared"] or info.get("study_retired")
                        or info["clearance_revision"] != args["revision"]
                        or info["input_hash"] != args["input_hash"]
                        or info["artifact_digest"] != args["artifact_digest"]
                        or digest(info["abstract_note"].encode()) != args["note_digest"]):
                    raise PermissionError("study clearance not verified")
                return dict(task=task, revision=args["revision"], cleared=True)
            if (not info.get("study_retired") or info["input_hash"] != args["input_hash"]
                    or info["artifact_digest"] != args["artifact_digest"]):
                raise PermissionError("retirement not verified")
            receipt = db.execute("SELECT receipt_ref FROM events WHERE task=? AND kind='study_retired'",
                                 (task,)).fetchone()[0]
            marker = json.loads(_read(_obj_path(path, "abstracts", task), receipt))
            if digest(marker["abstract_note"].encode()) != args["note_digest"]:
                raise PermissionError("wrong study note")
            return dict(task=task, retired=True)
    core = _owner_core(path)
    if op in ("result_list", "result_save", "result_withdraw", "result_restore", "result_download"):
        from . import results
        return results.command(core, args)
    if op in ("submit_xlsx", "submit_docx"):
        kind = op.removeprefix("submit_")
        offered = trusted_xlsx if kind == "xlsx" else trusted_docx
        _fields(args, "request", "source_label", "version", "deadline", kind+"_base64")
        encoded = args[kind+"_base64"]
        if (not offered or not _reader(kind).available() or type(encoded) is not str
                or len(encoded) > 4*((MAX_DOC_BYTES+2)//3)):
            raise PermissionError("no qualified Office offer")
        data = base64.b64decode(encoded, validate=True)
        if digest(data) not in offered or not data.startswith(b"PK\x03\x04"):
            raise PermissionError("Office file not offered by host")
        return _submit(core, args["request"], kind=kind, content_bytes=data, deadline=args["deadline"],
                       source_label=args["source_label"], version=args["version"], retention="long_term")
    offers = {"pdf": trusted_pdfs, "docx": trusted_docx, "xlsx": trusted_xlsx, "png": trusted_png}
    if op == "submit_png":
        _fields(args, "request", "source_label", "version", "deadline", "png_base64")
        encoded = args["png_base64"]
        if not trusted_png or type(encoded) is not str or len(encoded) > 4*((MAX_DOC_BYTES+2)//3):
            raise PermissionError("PNG not offered")
        data = base64.b64decode(encoded, validate=True)
        reader = _reader("png")
        reader.dimensions(data)
        ref = trusted_png.expected()
        if not reader.matches(trusted_png, data, ref):
            raise PermissionError("different PNG")
        return _submit(core, args["request"], kind="png", content_bytes=data, deadline=args["deadline"],
                       source_label=args["source_label"], version=args["version"], retention="long_term",
                       ocr_reference=ref)
    if op == "submit_pdf":
        _fields(args, "request", "source_label", "version", "deadline", "pdf_base64")
        encoded = args["pdf_base64"]
        if not trusted_pdfs or type(encoded) is not str or len(encoded) > 4*((MAX_DOC_BYTES+2)//3):
            raise PermissionError("no matching host PDF offer")
        data = base64.b64decode(encoded, validate=True)
        return submit_pdf(core, args["request"], content_bytes=data, deadline=args["deadline"],
                          source_label=args["source_label"], version=args["version"],
                          trusted=digest(data) in trusted_pdfs)
    if op == "original":
        _fields(args, "task", "input_hash", "artifact_digest", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("explicit original export required")
        with selecting(path):
            doc = inspect(path, args["task"])
            if (doc["state"] != "accepted" or doc["retention"] != "long_term"
                    or doc["kind"] not in (*QUALIFIED_FORMATS, *BINARY) or "units" not in doc
                    or doc["input_hash"] != args["input_hash"]
                    or doc["artifact_digest"] != args["artifact_digest"]):
                raise PermissionError("original not available for export")
            raw = _read(_obj_path(path, "inputs", doc["input_hash"]), doc["input_hash"])
            content = original_bytes(json.loads(raw))
            return dict(envelope=raw.decode("utf-8"), content_digest=digest(content), size=len(content))
    if op in ("csv_lookup", "xlsx_lookup"):
        from ..file_retrieval import lookup_rows
        kind = op.removesuffix("_lookup")
        extra = ("sheet",) if kind == "xlsx" else ()
        _fields(args, "task", "input_hash", "artifact_digest", "key_column", "key_value", "value_column", *extra)
        doc, raw = _long_term_table(path, args["task"], args["input_hash"], args["artifact_digest"], kind)
        _verify_original_units(path, doc)
        rows = doc["units"]
        if kind == "xlsx":
            rows = [unit for unit in rows if unit["location"]["sheet"] == args["sheet"]]
            if not rows:
                raise ValueError("unknown or empty worksheet")
        result = lookup_rows(rows, "row" if kind == "xlsx" else "record",
                             args["key_column"], args["key_value"], args["value_column"])
        return dict(result, task=doc["task"], artifact_digest=doc["artifact_digest"],
                    input_hash=doc["input_hash"], content_digest=digest(original_bytes(json.loads(raw))))
    if op == "csv_totals":
        _fields(args, "task", "input_hash", "artifact_digest")
        return csv_totals(path, args["task"], input_hash=args["input_hash"], artifact_digest=args["artifact_digest"])
    if op == "cite":
        _fields(args, "task", "index", "input_hash", "artifact_digest")
        return cite(path, args["task"], index=args["index"], input_hash=args["input_hash"],
                    artifact_digest=args["artifact_digest"])
    if op == "list":
        _fields(args, optional=("summary",))
        if "summary" in args:
            if args["summary"] is not True:
                raise ValueError("expected summary")
            extras = {}
            if trusted_png:
                extras["png_offered"] = _reader("png").available()
            if trusted_xlsx:
                from . import xlsx_text
                extras["xlsx_offered"] = xlsx_text.available()
            if trusted_docx:
                from . import docx_text
                extras["docx_offered"] = docx_text.available()
            if trusted_pdfs:
                from . import pdf_text
                extras["pdf_offered"] = pdf_text.available()
            documents = []
            references = Counter()
            for doc in _records(path):
                if doc["kind"] in BINARY and doc["state"] in ("waiting_authorization", "queued", "waiting_resource"):
                    doc["host_offered"] = _offered(path, doc, offers)
                for key in ("units", "abstract_note", "pdf_evidence", "docx_evidence", "xlsx_evidence", "png_evidence"):
                    doc.pop(key, None)
                references[doc["input_hash"]] += 1
                documents.append(doc)
            for doc in documents:
                count = references[doc["input_hash"]]
                if count > 1 and doc["retention"] in ("temporary_study", "pure_delegation"):
                    doc["shared_input_count"] = count
            return {**extras, "documents": documents}
        return {"documents": list_documents(path)}
    if op == "search_page":
        _fields(args, "query", optional=("page", "snapshot"))
        return search_page(path, args["query"], page=args.get("page", 1), snapshot=args.get("snapshot"))
    if op == "search":
        _fields(args, "query", optional=("limit",))
        return {"matches": search(path, args["query"], limit=args.get("limit", 20))}
    if op == "submit":
        _fields(args, "request", "kind", "text", "deadline", optional=("retention", "source_label", "version"))
        if type(args["text"]) is not str:
            raise ValueError("expected UTF-8 text")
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
        _fields(args, "task")
        return inspect(path, args["task"])
    if op == "authorize":
        _fields(args, "task", "fingerprint", "pin", "until", "confirmed")
        if not _offered(path, inspect(path, args["task"]), offers):
            raise PermissionError("host does not offer this source")
        return authorize(
            core, args["task"],
            fingerprint=args["fingerprint"], pin=args["pin"],
            until=args["until"], confirmed=args["confirmed"],
        )
    if op == "renew":
        _fields(args, "task", "fingerprint", "previous_pin", "pin", "until", "revision", "confirmed")
        info = inspect(path, args["task"])
        integer(args["revision"])
        if not _offered(path, info, offers):
            raise PermissionError("host does not offer this source")
        if (args["confirmed"] is not True or info["state"] not in ("queued", "waiting_resource")
                or info["attempt"] is not None or args["previous_pin"] != info["approved_pin"]
                or info["approved_pin"] == info["pin"] and info["until"] > time.time()
                or info["pin"] != args["pin"] or info["fingerprint"] != args["fingerprint"]
                or info["revision"] != args["revision"]):
            raise PermissionError("parser renewal refused")
        core.authorize(OWNER, info["task"], NODE, info["pin"], args["until"],
                       expected_revision=args["revision"])
        return inspect(path, info["task"])
    if op == "execute":
        _fields(args, "task", optional=("revision",))
        expected = args.get("revision", 1)
        integer(expected)
        return execute(core, args["task"], trusted_pdfs=trusted_pdfs, trusted_docx=trusted_docx, trusted_xlsx=trusted_xlsx,
                       trusted_png=trusted_png, expected_revision=expected)
    if op == "review":
        _fields(args, "task", "attempt", "artifact_digest", "expected_units", "accept", "confirmed")
        return review(
            core, args["task"],
            attempt=args["attempt"], artifact_digest=args["artifact_digest"],
            expected_units=args["expected_units"], accept=args["accept"], confirmed=args["confirmed"],
        )
    if op == "clear_refused":
        _fields(args, "task", "attempt", "input_hash", "refused_digest", "confirmed")
        return clear_refused(core, args["task"], attempt=args["attempt"], input_hash=args["input_hash"],
                             refused_digest=args["refused_digest"], confirmed=args["confirmed"])
    if op == "clear_delegation":
        _fields(args, "task", "input_hash", "artifact_digest", "confirmed")
        return clear_delegation(core, args["task"], input_hash=args["input_hash"],
                                artifact_digest=args["artifact_digest"], confirmed=args["confirmed"])
    if op == "retire_study":
        _fields(args, "task", "input_hash", "artifact_digest", "note_digest", "confirmed")
        task = identifier(args["task"])
        with selecting(path), core._transaction() as db:
            db.row_factory = sqlite3.Row
            info = read_record(db, path, *fetch(db, task))
            if (args["confirmed"] is not True or info["state"] != "accepted" or not info["originals_cleared"]
                    or "abstract_note" not in info or info["input_hash"] != args["input_hash"]
                    or info["artifact_digest"] != args["artifact_digest"]
                    or digest(info["abstract_note"].encode()) != args["note_digest"]):
                raise PermissionError("confirmed active study required")
            event(db, task, "study_retired", receipt=digest(_study_record(info, info["abstract_note"])))
        return dict(task=task, retired=True)
    if op in ("clear_originals", "discard_pending"):
        _fields(args, "task", "abstract_note", "confirmed", optional=("revision",))
        action = clear_originals if op == "clear_originals" else discard_pending
        return action(core, args["task"], abstract_note=args["abstract_note"], confirmed=args["confirmed"],
                      revision=args.get("revision", 0))
    raise ValueError("unsupported documentTask operation")
