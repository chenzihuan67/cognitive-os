"""Owner-reviewed source references, not an autonomous memory writer.

Disposable selected-file lab only. Reuses the knowledge revision schema; no
duplicated source passages, vectors, external services, or executable memory.
A recalled quotation is evidence, not a verified fact or an instruction.
"""
import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import sys

from . import file_cli, file_workflow as workflow
from .file_retrieval import MAX_HITS, matches, query_text, require
from .knowledge import KINDS, STATES, prepare_schema
from .vault_candidate import plain, put, raw, syncdir

SCHEMA = "file-memory:1"
APP_ID = 0x434F4D31
DB_NAME = "knowledge.sqlite3"
MAX_ENTRIES = 128
MAX_REVISIONS = 1024
MAX_SELECTED = 8
MAX_DB = 4 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
HEX = workflow.HEX
ORIGIN = "owner-reviewed-file-reference:1"
# A quotation may be self-reported, inferred or unknown. Independent truth
# verification is deliberately not a capability of this lab.
LABELS = tuple(value for value in STATES if value != "verified")


def canonical(value):
    return raw(value).decode("utf-8")


def ident(value):
    require(type(value) is str and ID.fullmatch(value) is not None, "invalid memory ID")
    return value


def count(value, maximum, minimum=0):
    require(type(value) is int and minimum <= value <= maximum, "invalid memory position/revision")
    return value


def label(kind, status):
    require(type(kind) is str and kind in KINDS and type(status) is str and status in LABELS,
            "classification is not independent verification")


def initialize(root):
    root = file_cli.checked(root)
    path = root / DB_NAME
    put(path, b"")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute(f"PRAGMA application_id={APP_ID}")
        db.execute("PRAGMA user_version=1")
        prepare_schema(db)
        db.execute("CREATE TABLE lab_identity (id INTEGER PRIMARY KEY CHECK(id=1), binding TEXT NOT NULL)")
        # A small transactional head detects accidental tail deletion or missing revisions.
        # It is not an external anti-rollback witness or another source of evidence.
        db.execute("CREATE TABLE memory_heads (entry TEXT PRIMARY KEY, revision INTEGER NOT NULL, record_sha256 TEXT NOT NULL)")
        db.execute("INSERT INTO lab_identity VALUES(1,?)", (workflow.lab_binding(root),))
    syncdir(root)
    return {"initialized": True, "mode": SCHEMA, "authority": "none"}


@contextmanager
def opened(root, *, write=False):
    root = file_cli.checked(root)
    path = workflow.local_file(root / DB_NAME, limit=MAX_DB)
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(path) + suffix)
        if side.exists() or side.is_symlink():
            workflow.local_file(side, limit=MAX_DB)
    with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                 uri=True, timeout=0)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if not write:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        require(db.execute("PRAGMA application_id").fetchone()[0] == APP_ID and
                db.execute("PRAGMA user_version").fetchone()[0] == 1 and
                [tuple(r) for r in db.execute("SELECT * FROM lab_identity")] ==
                [(1, workflow.lab_binding(root))], "foreign memory database")
        require(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] <= MAX_REVISIONS and
                db.execute("SELECT COUNT(DISTINCT entry) FROM revisions").fetchone()[0] <= MAX_ENTRIES and
                db.execute("SELECT COUNT(*) FROM sources").fetchone()[0] <= MAX_REVISIONS and
                db.execute("SELECT COUNT(*) FROM memory_heads").fetchone()[0] <= MAX_ENTRIES,
                "memory budget")
        yield root, db


def pointer_valid(pointer):
    require(type(pointer) is dict and set(pointer) == {
        "plan_id", "plan_sha256", "query_index", "hit_index", "review_sha256",
        "receipt_sha256", "hit_sha256"
    }, "invalid source pointer")
    require(type(pointer["plan_id"]) is str and workflow.IDENT.fullmatch(pointer["plan_id"]) is not None
            and all(type(pointer[k]) is str and HEX.fullmatch(pointer[k]) is not None for k in
                    ("plan_sha256", "review_sha256", "receipt_sha256", "hit_sha256")),
            "invalid source pointer identity")
    count(pointer["query_index"], workflow.MAX_QUERIES - 1)
    count(pointer["hit_index"], MAX_HITS - 1)
    return pointer


def evidence(root, plan_id, anchor, query_index, hit_index, cache=None):
    count(query_index, workflow.MAX_QUERIES - 1)
    count(hit_index, MAX_HITS - 1)
    if cache is None:
        cache = {}
    # Validate before using even as a dictionary key. No untrusted model-supplied paths.
    require(type(plan_id) is str and workflow.IDENT.fullmatch(plan_id) is not None and
            type(anchor) is str and HEX.fullmatch(anchor) is not None, "invalid review plan")
    key = (plan_id, anchor)
    if key not in cache:
        cache[key] = workflow.review_evidence(root, plan_id, anchor)
    result = cache[key]
    require(result["phase"] == "reviewed", "completed owner review required")
    require(query_index < len(result["evidence"]), "missing reviewed query")
    receipt = result["evidence"][query_index]
    require(hit_index < len(receipt["hits"]), "missing reviewed hit")
    hit = receipt["hits"][hit_index]
    pointer = {"plan_id": plan_id, "plan_sha256": anchor, "query_index": query_index,
               "hit_index": hit_index,
               "review_sha256": workflow.digest([SCHEMA, anchor, result["evidence_sha256"], "reviewed"]),
               "receipt_sha256": workflow.receipt_digest(receipt), "hit_sha256": workflow.digest(hit)}
    return pointer, hit


def history(db, entry):
    ident(entry)
    rows = db.execute("""SELECT r.revision,r.source,r.body,s.origin,s.original
                         FROM revisions r JOIN sources s ON r.source=s.id
                         WHERE r.entry=? ORDER BY r.revision""", (entry,)).fetchall()
    # A missing referenced source must not silently hide a revision.
    require(len(rows) == db.execute("SELECT COUNT(*) FROM revisions WHERE entry=?",
                                    (entry,)).fetchone()[0], "missing memory source")
    previous = None
    last = None
    for revision, row in enumerate(rows, 1):
        body = json.loads(row["body"])
        pointer = pointer_valid(json.loads(row["original"]))
        require(row["revision"] == revision and row["origin"] == ORIGIN and
                canonical(pointer) == row["original"] and canonical(body) == row["body"] and
                type(body) is dict and set(body) == {"schema","action","kind","status","previous","record_sha256"},
                "malformed memory record")
        label(body["kind"], body["status"])
        record = {k: v for k, v in body.items() if k != "record_sha256"}
        require(body["schema"] == SCHEMA and body["previous"] == previous and
                body["record_sha256"] == workflow.digest([entry, revision, pointer, record]),
                "memory record integrity mismatch")
        require(body["action"] in ("remembered","revoked") and
                (last is None or last["action"] == "remembered"), "invalid memory lifecycle")
        if body["action"] == "revoked":
            require(last is not None and pointer == last["pointer"] and
                    body["kind"] == last["kind"] and body["status"] == last["status"],
                    "invalid revocation record")
        previous = body["record_sha256"]
        last = body | {"entry":entry, "revision":revision, "pointer":pointer, "source":row["source"]}
    head = db.execute("SELECT revision,record_sha256 FROM memory_heads WHERE entry=?", (entry,)).fetchone()
    require((head is None and last is None) or (head is not None and last is not None and
            tuple(head) == (last["revision"],last["record_sha256"])), "memory head mismatch")
    return last


def expected(db, entry, revision):
    count(revision, MAX_REVISIONS)
    last = history(db, entry)
    require((last["revision"] if last else 0) == revision, "memory revision conflict")
    require(last is None or last["action"] == "remembered", "revoked ID cannot be resurrected")
    return last


def offer(root, db, entry, revision, plan_id, anchor, query_index, hit_index, kind, status):
    expected(db, entry, revision)
    label(kind, status)
    pointer, hit = evidence(root, plan_id, anchor, query_index, hit_index)
    binding = workflow.digest([SCHEMA, workflow.lab_binding(root), entry, revision, pointer, kind, status])
    return {"entry":entry, "expected_revision":revision, "pointer":pointer,
            "kind":kind, "status":status, "binding":binding, "evidence":hit,
            "claim_truth_verified":False, "authority":"none"}


def preview(root, entry, revision, plan_id, anchor, query_index, hit_index, kind, status):
    with opened(root) as (root, db):
        return offer(root, db, entry, revision, plan_id, anchor, query_index, hit_index, kind, status)


def append(db, entry, last, pointer, kind, status, action):
    require(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] < MAX_REVISIONS and
            (last is not None or db.execute("SELECT COUNT(DISTINCT entry) FROM revisions").fetchone()[0] < MAX_ENTRIES),
            "memory revision budget")
    original = canonical(pointer)
    rows = db.execute("SELECT id FROM sources WHERE origin=? AND original=?", (ORIGIN, original)).fetchall()
    require(len(rows) <= 1, "ambiguous source reference")
    source = rows[0][0] if rows else db.execute("INSERT INTO sources(origin,original) VALUES(?,?)",
                                               (ORIGIN,original)).lastrowid
    revision = (last["revision"] if last else 0) + 1
    record = {"schema":SCHEMA, "action":action, "kind":kind, "status":status,
              "previous":last["record_sha256"] if last else None}
    body = record | {"record_sha256":workflow.digest([entry,revision,pointer,record])}
    db.execute("INSERT INTO revisions(entry,revision,source,body) VALUES(?,?,?,?)",
               (entry,revision,source,canonical(body)))
    db.execute("""INSERT INTO memory_heads(entry,revision,record_sha256) VALUES(?,?,?)
                  ON CONFLICT(entry) DO UPDATE SET revision=excluded.revision,record_sha256=excluded.record_sha256""",
               (entry,revision,body["record_sha256"]))
    return {"entry":entry, "revision":revision, "action":action, "authority":"none",
            "claim_truth_verified":False}


def remember(root, entry, revision, plan_id, anchor, query_index, hit_index, kind, status, binding):
    with opened(root, write=True) as (root, db):
        result = offer(root, db, entry, revision, plan_id, anchor, query_index, hit_index, kind, status)
        require(type(binding) is str and result["binding"] == binding, "stale or wrong memory review binding")
        return append(db, entry, expected(db, entry, revision), result["pointer"], kind, status, "remembered")


def revoke(root, entry, revision):
    with opened(root, write=True) as (_, db):
        last = expected(db, entry, revision)
        require(last is not None, "unknown memory")
        # Revocation needs no access to the original source or checkpoint.
        return append(db, entry, last, last["pointer"], last["kind"], last["status"], "revoked")


def listing(root):
    """Owner-only metadata; no implicit source read or model-facing enumeration."""
    with opened(root) as (_, db):
        entries = [row[0] for row in db.execute("SELECT entry FROM memory_heads UNION SELECT entry FROM revisions ORDER BY entry")]
        values = [history(db, entry) for entry in entries]
        return {"entries":[{k:v[k] for k in ("entry","revision","action","kind","status")} for v in values],
                "authority":"none","source_availability":"not_checked"}


def selected(values):
    require(type(values) is list and 1 <= len(values) <= MAX_SELECTED, "explicit memory selection required")
    pairs = []
    for value in values:
        require(type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}:[1-9][0-9]{0,3}",value) is not None,
                "invalid memory selection")
        entry, revision = value.rsplit(":",1)
        pairs.append((ident(entry), count(int(revision), MAX_REVISIONS, 1)))
    require(len({entry for entry,_ in pairs}) == len(pairs), "duplicate memory selection")
    return pairs


@contextmanager
def checked_units(root, selections):
    """Rebuild all explicitly selected live reviewed quotes; no partial results."""
    pairs = selected(selections)
    with opened(root) as (root, db):
        units, cache = [], {}
        # First validate ALL explicitly pinned entries, even if the query matches nothing.
        # A broken, superseded or revoked reference never produces partial results.
        for entry,revision in pairs:
            last = expected(db, entry,revision)
            require(last is not None, "unknown memory")
            p = last["pointer"]
            fresh,hit = evidence(root,p["plan_id"],p["plan_sha256"],p["query_index"],p["hit_index"],cache)
            require(fresh == p,"reviewed evidence changed")
            units.append({"text":hit["excerpt"],"record":{"entry":entry,"revision":revision,"kind":last["kind"],
                         "status":last["status"],"evidence":hit,"pointer":p}})
        yield units


def recall(root, selections, query, *, backend="auto"):
    query = query_text(query)
    with checked_units(root,selections) as units:
        indexes,used = matches(units,query,backend)
        return {"query":query, "hits":[units[i]["record"] for i in indexes[:MAX_HITS]],
            "matched_units":len(indexes),"truncated":len(indexes)>MAX_HITS,"backend":used,
            "authority":"none","claim_truth_verified":False,"automatic_application":False}


def main():
    workflow.block_parent_network()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    for name in ("init","list","preview","remember","revoke","recall"):
        cmd = sub.add_parser(name)
        cmd.add_argument("root",type=Path)
        if name in ("preview","remember","revoke"):
            cmd.add_argument("entry")
            cmd.add_argument("revision",type=int)
        if name in ("preview","remember"):
            cmd.add_argument("plan_id")
            cmd.add_argument("plan_sha256")
            cmd.add_argument("query_index",type=int)
            cmd.add_argument("hit_index",type=int)
            cmd.add_argument("kind",choices=KINDS)
            cmd.add_argument("status",choices=LABELS)
        if name == "remember":
            cmd.add_argument("binding")
        if name == "recall":
            cmd.add_argument("--select",action="append",required=True)
            cmd.add_argument("--query",required=True)
    args=parser.parse_args()
    try:
        match args.action:
            case "init": result=initialize(args.root)
            case "list": result=listing(args.root)
            case "preview" | "remember":
                call=(args.root,args.entry,args.revision,args.plan_id,args.plan_sha256,
                      args.query_index,args.hit_index,args.kind,args.status)
                result=preview(*call) if args.action=="preview" else remember(*call,args.binding)
            case "revoke": result=revoke(args.root,args.entry,args.revision)
            case "recall": result=recall(args.root,args.select,args.query)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,sqlite3.Error) as exc:
        print(f"Memory lab rejected: {type(exc).__name__}",file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
