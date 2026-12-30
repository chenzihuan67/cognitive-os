"""Content-free advisory for an anchored, stopped synthetic workspace only."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import re
import sqlite3

from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain

from . import job_review, jobs, snapshots

MAX_JOBS = 256


def _identifier(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value)


@contextmanager
def _readonly(path):
    uri = plain(path).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        yield db


def _slots(marker, studio, checksum):
    # Do not acquire a lease, compare copied inodes with live ones or reopen
    # with a workspace handle. Here the anchored marker only binds the ledger.
    with plain(marker).open("rb") as stream:
        data = stream.read(1025)
    require(len(data) <= 1024 and sha256(data).hexdigest() == checksum, "标记异常")
    kind, key, identities, slots = json.loads(data)
    require(kind == "mini-rehearsal-v1" and _identifier(key) and type(identities) is list
            and len(identities) == 3 and all(type(pair) is list and len(pair) == 2
            and all(type(n) is int for n in pair) for pair in identities), "标记异常")
    require(type(slots) is list and len(slots) == 2 and all(map(_identifier, slots))
            and slots[0] != slots[1], "项目登记异常")
    with _readonly(studio) as db:
        actual = db.execute("SELECT id FROM projects WHERE closed=0 ORDER BY rowid LIMIT 3")
        require([row[0] for row in actual] == slots, "项目不符")
    return slots


def summarize(marker, studio, ledger, checksum):
    slots = _slots(marker, studio, checksum)
    scope = jobs._digest("mini-queue-v2", checksum) + ":"
    with _readonly(ledger) as db:
        tables = {name: kind for schema, name, kind, *_ in db.execute("PRAGMA table_list")
                  if schema == "main"}
        require(all(tables.get(name) == "table" for name in
                    ("mini_versions", "mini_heads", "packs")), "缺少模块表")
        if "recipe_jobs" not in tables:
            # A missing history cannot establish whether a job once existed.
            return dict(status="no_ledger")
        require(tables["recipe_jobs"] == "table", "需要登记表")
        schema, = db.execute("SELECT sql FROM sqlite_schema WHERE name='recipe_jobs'").fetchone()
        require(schema.split() == jobs.TABLE.replace(" IF NOT EXISTS", "").split(), "任务表格式不符")
        rows = db.execute("SELECT project,id FROM recipe_jobs LIMIT ?", (MAX_JOBS + 1,)).fetchall()
        require(len(rows) <= MAX_JOBS, "核对超过上限")
        if not rows:
            return dict(status="no_ledger")
        current = {p: snapshots.current(db, p) for p in slots}
        seen, saved = set(), set()
        queued = closed = 0
        for project, key in rows:
            require(project in current and _identifier(key) and key not in seen, "任务登记异常")
            seen.add(key)
            record, _ = job_review._history(db, project, scope, key, current[project])
            state = record["state"]
            if state in ("saved", "history"):
                revision = project, record["plan"]["proposed"][0]
                require(revision not in saved, "同一修订有多条保存回执")
                saved.add(revision)
            elif state == "queued":
                queued += 1
            else:
                require(state in ("cancelled", "stale", "expired"), "无法核对状态")
                closed += 1
        return dict(status="recorded", registered_queued=queued, saved=len(saved), closed=closed)
