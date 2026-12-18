"""Portable, read-only evidence for accepted synthetic CPU reports.

An independently retained SHA-256 anchor identifies the capsule bytes. This is
not a signature, a live-state assertion, a grant, or a restorable runtime.
"""
import json
from pathlib import Path
import re

from ..studio import canonical, check, digest, fetch, require
from ..instance_archive import location
from ..vault_candidate import plain, put
from ..vault_cli import disjoint
from .contract import SCHEMAS, VERSION, valid
from .transport import unique

SAMPLES = {
    "totals": b"id,amount\na,7\na,-2\n",
    "missing": b"id,amount\na,\na,4\n",
    "invalid": b"id,amount\na,bad\n",
}
EXPECTED = {"totals": dict(known_sum=5, missing=0, rows=2),
            "missing": dict(known_sum=4, missing=1, rows=2)}
MAX_BYTES = 16384
MODE = "synthetic-report-evidence-only"


def sha(value):
    return digest(canonical(value).encode())


def identifier(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def checksum(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def positive(value):
    return type(value) is int and value > 0


def report_output(sample, output):
    """Compare strict JSON semantics independently of the report executor."""
    require(sample in EXPECTED and type(output) is bytes and 0 < len(output) <= 4096,
            "unexpected report")
    value = json.loads(output.decode("utf8"), object_pairs_hook=unique)
    # Canonical JSON distinguishes true/false and 1.0 from integer counts.
    require(canonical(value) == canonical({"a": EXPECTED[sample]}), "unexpected result")
    return digest(output)


def report_spec(spec, project, ident, sample):
    expected = dict(project=project, request=ident, kind="report",
                    input_hash=digest(SAMPLES[sample]), name="", owner=spec.get("owner"),
                    source="", license_note="", minimum=0, lane="cpu", adapter=1, pin="")
    require(canonical(spec) == canonical(expected)
            and (spec["owner"] is None or checksum(spec["owner"])), "unexpected report spec")


def event(db, ident, action, note):
    rows = db.execute("SELECT seq FROM events WHERE task=? AND action=? AND note=?",
                      (ident, action, note)).fetchall()
    require(len(rows) == 1, "missing or ambiguous Studio event")
    return rows[0][0]


def journal(db, ident, action, detail):
    row = db.execute("SELECT max(seq) FROM journal WHERE target=? AND action=? AND detail=?",
                     (ident, action, detail)).fetchone()
    require(row and positive(row[0]), "missing owner evidence")
    return row[0]


def approved_report(db, project, ident, state):
    """Read one coherent approval and Studio registration; never executes."""
    identity, current_project = db.execute("SELECT identity,project FROM manager").fetchone()
    require(identifier(identity) and project == current_project and identifier(project)
            and identifier(ident) and state in ("queued", "review", "accepted", "failed"), "outside scope")
    t = fetch(db, ident)
    require(t["project"] == project and t["state"] == state and not t["revoked"], "unexpected task state")
    spec = check(t)
    require(t["spec"] == canonical(spec), "noncanonical report spec")
    row = db.execute("SELECT * FROM requests WHERE id=? AND tool='task_propose' AND status='ok'",
                     (ident,)).fetchone()
    require(row, "unapproved result")
    args = json.loads(row["args"], object_pairs_hook=unique)
    require(valid(SCHEMAS["task_propose"], args) and args["request_id"] == ident
            and args["project_id"] == project and row["args"] == canonical(args)
            and identifier(row["session"]) and positive(row["expires"]), "invalid proposal binding")
    sample = args["typed_payload"]["sample"]
    report_spec(spec, project, ident, sample)
    require(t["input"] == SAMPLES[sample], "input does not match approved sample")
    binding = sha([VERSION, identity, row["session"], row["tool"], args, row["expires"]])
    require(row["binding"] == binding, "approval binding mismatch")
    approved = journal(db, ident, "approved", binding)
    claimed = journal(db, ident, "claim", "")
    receipt = json.loads(row["receipt"], object_pairs_hook=unique)
    require(type(receipt) is dict, "invalid receipt")
    refs = receipt.get("evidence_refs")
    require(type(receipt.get("contract_version")) is int and receipt.get("contract_version") == VERSION
            and receipt.get("request_id") == ident
            and receipt.get("task_id") == ident and receipt.get("outcome") == "ok"
            and receipt.get("reason") in ("queued", "reconciled") and type(refs) is list
            and len(refs) == 1 and positive(refs[0]) and approved < claimed < refs[0],
            "invalid receipt binding")
    require(db.execute("SELECT 1 FROM journal WHERE seq=? AND target=? AND action='ok' AND detail=?",
                       (refs[0], ident, receipt["reason"])).fetchone(), "missing owner receipt")
    queued = event(db, ident, "queued", t["fingerprint"])
    if state == "queued":
        require(db.execute("SELECT max(seq) FROM events WHERE task=?", (ident,)).fetchone()[0] == queued,
                "unexpected queued history")
    return t, spec, sample, identity, approved, claimed, refs[0], queued


def context(db, project, ident, state):
    """Validate the independent source, after-effect evidence and fixed output."""
    require(state in ("review", "accepted"), "result not available")
    t, spec, sample, identity, approved, claimed, receipt_ref, queued = approved_report(
        db, project, ident, state)
    output_hash = report_output(sample, t["output"])
    require(output_hash == t["hash"], "output changed")
    reviewed = event(db, ident, "review", output_hash)
    accepted = event(db, ident, "accept", output_hash) if state == "accepted" else None
    revision = db.execute("SELECT max(seq) FROM events WHERE task=?", (ident,)).fetchone()[0]
    require(queued < reviewed and (accepted is None or reviewed < accepted)
            and revision == (accepted if accepted is not None else reviewed), "unexpected task history")
    return dict(format=1, mode=MODE, verifier="synthetic-report:1", instance=identity,
                project=project, task=ident, sample=sample, spec=spec,
                spec_sha256=t["fingerprint"], input_csv=t["input"].decode("utf8"),
                input_sha256=spec["input_hash"], output_json=t["output"].decode("utf8"),
                output_sha256=output_hash, queued_revision=queued, review_revision=reviewed,
                accepted_revision=accepted, approval_ref=approved, claim_ref=claimed,
                receipt_ref=receipt_ref, state=state)


def verification_binding(value):
    # Accepted state is a later event; the verification binds the review it authorized.
    return sha({key:value[key] for key in ("verifier", "instance", "project", "task", "sample",
                                          "spec_sha256", "input_sha256", "output_sha256",
                                          "review_revision", "approval_ref", "claim_ref", "receipt_ref")})


def capsule(db, project, ident):
    value = context(db, project, ident, "accepted")
    bound = db.execute("SELECT max(seq) FROM journal WHERE target=? AND action='verified_context' AND detail=?",
                       (ident, verification_binding(value))).fetchone()[0]
    if bound is not None:
        kind, witness = "context_bound", bound
    else:
        require(not db.execute("SELECT 1 FROM journal WHERE target=? AND action='verified_context'",
                               (ident,)).fetchone(), "context witness mismatch")
        # Previously accepted v1 results may have only a digest witness.
        # The portable inspector still rechecks the exact synthetic semantics.
        kind, witness = "legacy_digest_rechecked", journal(db, ident, "verified", value["output_sha256"])
    require(value["receipt_ref"] < witness, "verification precedes receipt")
    value.update(verification_kind=kind, verification_ref=witness, verification_binding=verification_binding(value))
    validate(value)
    return value


def validate(value):
    """Verify a bounded portable capsule; cannot establish origin without its anchor."""
    fields = {"format", "mode", "verifier", "instance", "project", "task", "sample", "spec",
              "spec_sha256", "input_csv", "input_sha256", "output_json", "output_sha256",
              "queued_revision", "review_revision", "accepted_revision", "approval_ref", "claim_ref",
              "receipt_ref", "state", "verification_kind", "verification_ref", "verification_binding"}
    require(type(value) is dict and value.keys() == fields and type(value["format"]) is int
            and value["format"] == 1 and value["mode"] == MODE and value["verifier"] == "synthetic-report:1"
            and value["state"] == "accepted", "unsupported capsule")
    require(all(identifier(value[k]) for k in ("instance", "project", "task"))
            and type(value["sample"]) is str and value["sample"] in EXPECTED
            and type(value["spec"]) is dict, "invalid report identity")
    for names in (("queued_revision", "review_revision", "accepted_revision"),
                  ("approval_ref", "claim_ref", "receipt_ref", "verification_ref")):
        seq = [value[k] for k in names]
        require(all(positive(x) for x in seq) and all(a < b for a,b in zip(seq, seq[1:])),
                "invalid evidence order")
    sample = value["sample"]
    spec = value["spec"]
    report_spec(spec, value["project"], value["task"], sample)
    require(value["spec_sha256"] == sha(spec) and type(value["input_csv"]) is str
            and value["input_csv"].encode("utf8") == SAMPLES[sample]
            and value["input_sha256"] == spec["input_hash"]
            and type(value["output_json"]) is str
            and value["output_sha256"] == report_output(sample, value["output_json"].encode("utf8"))
            and value["verification_kind"] in ("context_bound", "legacy_digest_rechecked")
            and value["verification_binding"] == verification_binding(value), "capsule binding mismatch")
    return dict(task=value["task"], project=value["project"], instance=value["instance"],
                state="accepted_at_export", semantic_verified=True, activated=False, authority="none",
                verification_kind=value["verification_kind"], output_sha256=value["output_sha256"],
                output=json.loads(value["output_json"], object_pairs_hook=unique))


def write(owner, ident, filename):
    destination = location(filename)
    require(disjoint(destination, owner.app.root), "keep evidence outside active lab")
    with owner.lock, owner.app.transaction(False) as db:
        require(not owner.closed, "closed")
        value = capsule(db, owner.project, ident)
    body = canonical(value).encode("utf8")
    require(len(body) <= MAX_BYTES, "evidence too large")
    put(destination, body)
    return dict(sha256=digest(body), task=ident, authority="none", activated=False)


def inspect(filename, anchor):
    require(checksum(anchor), "independent SHA-256 required")
    path = plain(location(filename))
    require(path.is_file() and path.stat().st_nlink == 1, "invalid capsule file")
    with path.open("rb") as stream:
        body = stream.read(MAX_BYTES+1)
    require(0 < len(body) <= MAX_BYTES and digest(body) == anchor, "capsule anchor mismatch")
    try:
        value = json.loads(body.decode("utf8"), object_pairs_hook=unique)
        require(canonical(value).encode("utf8") == body, "noncanonical evidence")
        return dict(validate(value), sha256=anchor)
    except (KeyError, TypeError, AttributeError, RecursionError, UnicodeError) as exc:
        raise ValueError("invalid capsule") from exc
