"""Traceable owner-reviewed experience; never instructions or execution grants."""
import json

from ..studio import canonical, require
from .contract import SCHEMAS, VERSION, valid
from .report_evidence import approved_report, capsule, identifier, positive, sha
from .transport import unique

MODE = "synthetic-lesson-provenance:1"


def witness(db, target, action, detail):
    rows = db.execute("SELECT seq FROM journal WHERE target=? AND action=? AND detail=?",
                      (target,action,detail)).fetchall()
    require(len(rows) == 1 and positive(rows[0][0]), "missing or ambiguous lesson witness")
    return rows[0][0]


def task_evidence(db, project, key, *, source=False):
    t = db.execute("SELECT state FROM tasks WHERE id=? AND project=?",(key,project)).fetchone()
    require(t and (t[0] == "accepted" or source and t[0] == "failed"), "lesson task state")
    if t[0] == "accepted":
        value = capsule(db,project,key)
        return dict(task_id=key,state="accepted",sample=value["sample"],revision=value["accepted_revision"],
                    spec_sha256=value["spec_sha256"],output_sha256=value["output_sha256"],
                    verification_kind=value["verification_kind"],verification_binding=value["verification_binding"],
                    verification_ref=value["verification_ref"],receipt_ref=value["receipt_ref"],
                    approval_ref=value["approval_ref"],review_revision=value["review_revision"])
    task, _, sample, _, approved, claimed, receipt, queued = approved_report(db,project,key,"failed")
    require(task["output"] is None and task["hash"] is None, "failed task has result")
    events = [tuple(r) for r in db.execute("SELECT seq,action FROM events WHERE task=? ORDER BY seq",(key,))]
    require(len(events) == 3 and events[0] == (queued,"queued")
            and events[1][1] == "running" and events[2][1] == "failed"
            and queued < events[1][0] < events[2][0], "failed task history mismatch")
    return dict(task_id=key,state="failed",sample=sample,revision=events[2][0],
                spec_sha256=task["fingerprint"],coverage="recorded_failure_only",
                approval_ref=approved,claim_ref=claimed,receipt_ref=receipt,queued_revision=queued,
                running_revision=events[1][0])


def registration(db, project, row):
    """Verify candidate text against its exact owner-approved proposal and source."""
    key = row["id"]
    identity, current_project = db.execute("SELECT identity,project FROM manager").fetchone()
    require(identifier(key) and identifier(identity) and project == current_project, "lesson identity")
    request = db.execute("SELECT * FROM requests WHERE id=? AND tool='lesson_propose' AND status='ok'",
                         (key,)).fetchone()
    require(request, "missing lesson proposal")
    args = json.loads(request["args"],object_pairs_hook=unique)
    require(valid(SCHEMAS["lesson_propose"],args) and args["request_id"] == key
            and request["args"] == canonical(args) == row["method"] and args["task_id"] == row["source"]
            and args["replaces"] == row["previous"] and args["replaces"] != key
            and identifier(request["session"]) and positive(request["expires"]), "lesson proposal mismatch")
    binding = sha([VERSION,identity,request["session"],"lesson_propose",args,request["expires"]])
    require(binding == request["binding"], "lesson approval binding mismatch")
    requested = witness(db,key,"requested",binding)
    approved = witness(db,key,"approved",binding)
    receipt = json.loads(request["receipt"],object_pairs_hook=unique)
    ref = witness(db,key,"ok","candidate")
    require(type(receipt) is dict and type(receipt.get("contract_version")) is int
            and receipt["contract_version"] == VERSION and receipt.get("request_id") == key
            and receipt.get("task_id") == row["source"] and receipt.get("outcome") == "ok"
            and receipt.get("reason") == "candidate" and type(receipt.get("evidence_refs")) is list
            and len(receipt["evidence_refs"]) == 1 and positive(receipt["evidence_refs"][0])
            and receipt["evidence_refs"] == [ref]
            and requested < approved < ref, "lesson receipt mismatch")
    source = task_evidence(db,project,row["source"],source=True)
    require(args["evidence_ref"] == source["revision"], "lesson source revision mismatch")
    return dict(mode=MODE,instance=identity,project=project,lesson_id=key,source=source,
                method_sha256=sha(args["method"]),counterexample_sha256=sha(args["counterexample"]),
                proposal_sha256=sha(args),previous=args["replaces"],receipt_ref=ref)


def validation_context(db, project, row, validation):
    value = registration(db,project,row)
    verified = task_evidence(db,project,validation)
    require(value["source"]["task_id"] != validation
            and value["source"]["sample"] != verified["sample"], "need another verified context")
    return dict(value,validation=verified)


def inspect_row(db, project, row):
    status, rev, validation = row["status"],row["revision"],row["validation"]
    require((validation is None or identifier(validation)) and type(rev) is int and (status,rev,bool(validation)) in {
        ("candidate",1,False),("validated",2,True),("retracted",2,False),("retracted",3,True)},
        "invalid lesson lifecycle")
    value = registration(db,project,row)
    key = row["id"]
    kind = "proposal_only"
    latest = value["receipt_ref"]
    if validation:
        value = validation_context(db,project,row,validation)
        ref = witness(db,key,"validated",validation)
        require(ref > value["receipt_ref"], "validation before proposal")
        latest = ref
        bound = db.execute("SELECT seq,detail FROM journal WHERE action='lesson_validated_context' AND target=?",
                           (key,)).fetchall()
        if bound:
            require(len(bound) == 1 and bound[0][0] > ref and bound[0][1] == sha(value),
                    "lesson validation context mismatch")
            latest = bound[0][0]
            kind = "context_bound"
        else:
            kind = "legacy_association_rechecked"
    else:
        require(not db.execute("SELECT 1 FROM journal WHERE target=? AND action IN "
                               "('validated','lesson_validated_context')",(key,)).fetchone(),
                "unexpected validation witness")
    if status == "retracted":
        revoked = db.execute("SELECT seq,detail FROM journal WHERE target=? AND action='retracted'",(key,)).fetchall()
        require(len(revoked) == 1 and revoked[0][0] > latest,
                "retraction witness mismatch")
        if revoked[0][1]:
            next_row = db.execute("SELECT previous,validation,status FROM lessons WHERE id=?",
                                  (revoked[0][1],)).fetchone()
            require(next_row and next_row["previous"] == key and next_row["validation"]
                    and next_row["status"] in ("validated","retracted"), "replacement witness mismatch")
    else:
        require(not db.execute("SELECT 1 FROM journal WHERE target=? AND action='retracted'",(key,)).fetchone(),
                "missing tombstone")
    if validation and value["previous"] != "none":
        previous = db.execute("SELECT status FROM lessons WHERE id=?",(value["previous"],)).fetchone()
        require(previous and previous[0] == "retracted"
                and witness(db,value["previous"],"retracted",key) < ref, "replacement not retracted")
    return dict(value,revision=rev,status=status,coverage=kind,authority="none",
                activated=False,claim_truth_verified=False,automatic_application=False)


def inspect_all(db, project):
    rows = db.execute("SELECT * FROM lessons ORDER BY id").fetchall()
    values = [inspect_row(db,project,row) for row in rows]
    ids = {r["lesson_id"] for r in values}
    require(all(r[0] in ids for r in db.execute(
        "SELECT id FROM requests WHERE tool='lesson_propose' AND status='ok'")),
        "missing approved lesson")
    return values


def inspect_owner(owner, key):
    require(identifier(key), "invalid lesson id")
    with owner.lock, owner.app.transaction(False) as db:
        require(not owner.closed, "closed")
        row = db.execute("SELECT * FROM lessons WHERE id=?",(key,)).fetchone()
        require(row, "lesson not found")
        return inspect_row(db,owner.project,row)
