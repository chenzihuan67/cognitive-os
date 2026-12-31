"""Review external evidence and maintain append-only private knowledge revisions."""
from contextlib import closing
import json
import re
import sqlite3

from .private_state import state_database

KINDS = ("fact", "inference", "opinion", "hypothesis", "service_constraint")
STATES = ("verified", "self_reported", "inferred", "unknown")


def field(document, name):
    value = document.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected text for {name}")
    return value


def prepare_schema(db):
    """Shared source/revision schema; caller owns the transaction and authority."""
    db.execute("""CREATE TABLE IF NOT EXISTS sources (
        id INTEGER PRIMARY KEY, origin TEXT NOT NULL, original TEXT NOT NULL,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS revisions (
        entry TEXT NOT NULL, revision INTEGER NOT NULL, source INTEGER NOT NULL REFERENCES sources,
        body TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(entry, revision))""")


def knowledge(instance, action, data):
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    database = state_database(instance, "knowledge.sqlite3")
    with closing(sqlite3.connect(database, timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        prepare_schema(db)
        if action == "source":
            cursor = db.execute("INSERT INTO sources(origin, original) VALUES(?,?)",
                                (field(data, "origin"), field(data, "original")))
            return {"source": cursor.lastrowid}
        if action == "get-source":
            row = db.execute("SELECT * FROM sources WHERE id=?", (data.get("source"),)).fetchone()
            if row is None:
                raise ValueError("unknown source")
            return dict(row)
        if action == "sources":
            return [dict(row) for row in db.execute("SELECT * FROM sources ORDER BY id")]
        entry = field(data, "entry")
        if action == "history":
            return [dict(row) | {"body": json.loads(row["body"])} for row in db.execute(
                "SELECT * FROM revisions WHERE entry=? ORDER BY revision", (entry,))]
        current = db.execute("SELECT COALESCE(MAX(revision),0) FROM revisions WHERE entry=?",
                             (entry,)).fetchone()[0]
        if type(data.get("expected_revision")) is not int or data["expected_revision"] != current:
            raise ValueError("revision conflict")
        if action == "restore":
            target = data.get("target")
            if type(target) is not int:
                raise ValueError("expected target revision")
            previous = db.execute("SELECT source, body FROM revisions WHERE entry=? AND revision=?",
                                  (entry, target)).fetchone()
            if previous is None:
                raise ValueError("unknown target revision")
            source, old_body = previous
            body = json.loads(old_body) | {"restored_from": target}
        elif action == "review":
            if data.get("kind") not in KINDS or data.get("status") not in STATES:
                raise ValueError("unknown claim kind or verification status")
            source = data.get("source")
            if type(source) is not int:
                raise ValueError("expected source ID")
            row = db.execute("SELECT original FROM sources WHERE id=?", (source,)).fetchone()
            body = {key: field(data, key) for key in
                    ("claim", "evidence", "scope", "value_premise", "kind", "status")}
            for key in ("assumptions", "external_constraints", "review_hub", "owner_revision"):
                if key in data:
                    body[key] = field(data, key)
            # Optional review provenance, never a grant or a promotion.
            if "review_hub_digest" in data:
                digest = field(data, "review_hub_digest")
                if (not {"review_hub", "owner_revision"} <= body.keys()
                        or not re.fullmatch("[0-9a-f]{64}", digest)):
                    raise ValueError("incomplete review hub provenance")
                body["review_hub_digest"] = digest
            if row is None or body["evidence"] not in row["original"]:
                raise ValueError("evidence must quote the registered original")
        else:
            raise ValueError("unknown knowledge action")
        db.execute("INSERT INTO revisions(entry,revision,source,body) VALUES(?,?,?,?)",
                   (entry, current + 1, source, json.dumps(body, ensure_ascii=False)))
        return {"entry": entry, "revision": current + 1}
