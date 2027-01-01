"""Isolated owner projects using only existing workflows, tasks and artifact receipts."""
import json
import re
import sqlite3

from . import Core, digest, event, fetch
from .inspection import readonly

GOAL = "owner_difference_project_v1"


def flow(project):
    if not isinstance(project, str) or not re.fullmatch("[a-f0-9]{32}", project):
        raise ValueError("invalid project id")
    return "difference_" + project


def check(db, project):
    row = db.execute("""SELECT state FROM workflows WHERE id=? AND project=?
        AND goal_ref=? AND graph_version=1""", (flow(project), project, GOAL)).fetchone()
    if not row or row[0] not in ("open", "closed"):
        raise PermissionError("unknown owner project")
    return row[0]


def summary(db, project):
    state = check(db, project)
    receipts = []
    blocked = []
    for row in db.execute("SELECT * FROM tasks WHERE workflow=? ORDER BY rowid", (flow(project),)):
        task = row["id"]
        _, spec = fetch(db, task)
        if spec["workflow"] != flow(project) or spec["capability"] != "cpu.difference.v1":
            raise ValueError("inconsistent project")
        receipt = None
        if row["state"] == "accepted":
            art = Core._artifact(db, task, row)
            if art["project"] != project:
                raise ValueError("wrong artifact project")
            receipt = art["digest"]
        elif row["state"] != "cancelled":
            blocked.append(task)
        receipts.append([task, row["state"], row["fingerprint"], row["current_attempt"], receipt])
    for held in db.execute("""SELECT DISTINCT t.id FROM attempts a JOIN tasks t ON a.task=t.id
            LEFT JOIN leases l ON l.attempt=a.id LEFT JOIN stops s ON s.attempt=a.id
            WHERE t.workflow=? AND (a.ended IS NULL OR s.at IS NULL OR s.at!=a.ended
            OR l.released IS NULL)""", (flow(project),)):
        if held[0] not in blocked:
            blocked.append(held[0])
    if state == "closed" and blocked:
        raise ValueError("closed project has unresolved work")
    seal = digest(json.dumps([project, receipts], separators=(",", ":")).encode())
    return dict(project=project, state=state, tasks=len(receipts),
                accepted=sum(r[1] == "accepted" for r in receipts), blocked=blocked, seal=seal)


def listing(path):
    with readonly(path) as db:
        return listing_snapshot(db)


def listing_snapshot(db):
    return [summary(db, row[0]) for row in db.execute(
        "SELECT project FROM workflows WHERE goal_ref=? ORDER BY rowid", (GOAL,))]


def verify_seals(db, current):
    closed = current["state"] == "closed"
    first_seal = last_decision = None
    for task, state, attempt in db.execute("SELECT id,state,current_attempt FROM tasks WHERE workflow=?",
                                           (flow(current["project"]),)):
        seals = db.execute("""SELECT seq,receipt_ref,attempt FROM events
                              WHERE task=? AND kind='project_closed' LIMIT 2""", (task,)).fetchall()
        if len(seals) != int(closed):
            raise ValueError("inconsistent project closure")
        if not closed:
            continue
        seq, stamp, bound = seals[0]
        if bound is not None or stamp != current["seal"] or state not in ("accepted", "cancelled"):
            raise ValueError("inconsistent project closure")
        decisions = db.execute("""SELECT seq FROM events WHERE task=? AND attempt IS ?
                                  AND kind=? LIMIT 2""", (task, attempt, state)).fetchall()
        if len(decisions) != 1:
            raise ValueError("missing or repeated project closure decision")
        first_seal = seq if first_seal is None else min(first_seal, seq)
        decision = decisions[0][0]
        last_decision = decision if last_decision is None else max(last_decision, decision)
    # Closing the project is one transaction, not a series of per-task approvals.
    if first_seal is not None and first_seal <= last_decision:
        raise ValueError("project closure precedes final decision")


def verified_flows(db):
    """Validate project journals within the caller's archive or handoff snapshot."""
    if db.execute("""SELECT 1 FROM events e LEFT JOIN tasks t ON t.id=e.task
                   LEFT JOIN workflows w ON w.id=t.workflow WHERE e.kind='project_closed'
                   AND (w.goal_ref IS NOT ? OR w.state IS NOT 'closed') LIMIT 1""", (GOAL,)).fetchone():
        raise ValueError("unexpected project closure")
    flows = set()
    for workflow, project in db.execute("SELECT id,project FROM workflows WHERE goal_ref=?", (GOAL,)):
        if workflow != flow(project):
            raise ValueError("invalid project workflow")
        flows.add(workflow)
        current = summary(db, project)
        if current["state"] == "closed":
            verify_seals(db, current)
    return flows


def checked_summary(db, path, project, seal):
    from .archive import validate_difference, validate_task
    current = summary(db, project)
    if current["blocked"] or current["seal"] != seal:
        raise PermissionError("stale or incomplete project")
    verify_seals(db, current)
    owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
    for row in db.execute("SELECT * FROM tasks WHERE workflow=?", (flow(project),)):
        validate_task(db, row, owner, slots)
        validate_difference(db, row, path)
    return current


RESULTS_PER_PAGE = 200


def export_results(db, path, args):
    """Revalidate the closed project, then export accepted calculations only."""
    from . import cpu, integer
    if args["confirmed"] is not True:
        raise PermissionError("explicit export required")
    project, page = args["project"], args["page"]
    integer(page)
    current = checked_summary(db, path, project, args["seal"])
    count = current["accepted"]
    pages = (count + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE
    if current["state"] != "closed" or not 1 <= page <= pages:
        raise PermissionError("select a closed project results page")
    offset = (page - 1) * RESULTS_PER_PAGE
    tasks = db.execute("""SELECT id FROM tasks WHERE workflow=? AND state='accepted'
                          ORDER BY rowid LIMIT ? OFFSET ?""", (flow(project), RESULTS_PER_PAGE, offset))
    rows = []
    for task, in tasks:
        info = cpu.inspect(path, task, project=project, db=db)
        rows.append(dict(task=task, values=info["values"], result=info["result"],
                         artifact_digest=info["artifact_digest"]))
    if len(rows) != min(RESULTS_PER_PAGE, count - offset):
        raise ValueError("inconsistent accepted results")
    body = dict(schema="closed-difference-results:1", project=project, seal=current["seal"],
                accepted=count, page=page, pages=pages, first=offset+1, results=rows)
    payload = json.dumps(body, sort_keys=True, indent=2)
    return dict(payload=payload, digest=digest(payload.encode()))


def command(core, args):
    from . import cpu
    if core.owner != cpu.OWNER or not cpu.enabled(core.path):
        raise PermissionError("isolated owner workflow required")
    operation = args["operation"]
    if operation == "projects":
        cpu.fields(args)
        return {"projects": listing(core.path)}
    project = args.get("project")
    workflow = flow(project)
    if args.get("confirmed") is not True:
        raise PermissionError("explicit project confirmation required")
    with core._transaction() as db:
        db.row_factory = sqlite3.Row
        if operation == "create_project":
            cpu.fields(args, "project", "confirmed")
            db.execute("INSERT OR IGNORE INTO workflows VALUES(?,?,?,1,'open')", (workflow, project, GOAL))
            return summary(db, project)
        cpu.fields(args, "project", "seal", "confirmed")
        if operation != "close_project":
            raise PermissionError("invalid project operation")
        current = checked_summary(db, core.path, project, args["seal"])
        if current["state"] == "closed":
            return current
        for task, in db.execute("SELECT id FROM tasks WHERE workflow=?", (workflow,)):
            event(db, task, "project_closed", receipt=current["seal"])
        db.execute("UPDATE workflows SET state='closed' WHERE id=?", (workflow,))
        return summary(db, project)
