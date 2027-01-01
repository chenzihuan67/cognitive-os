"""Private durable FIFO queue. Explicit local worker; no implicit retry."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import uuid

from .private_state import state_database
from .adapters import ADAPTERS
from .policy import check_run
from .registry import plan_project


def now():
    return datetime.now(timezone.utc).isoformat()


class JobQueue:
    def __init__(self, instance):
        self.instance = Path(instance).resolve()
        self.database = state_database(self.instance, "jobs.sqlite3")
        from .task_core.inspection import reopen_legacy, selecting
        with selecting(self.database), closing(
                reopen_legacy(self.database, timeout=15, initializing=True)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError("unsupported queue schema")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, argv TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN
                    ('pending','running','succeeded','failed','cancelled','interrupted')),
                created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
                exit_code INTEGER, error TEXT
            )""")
            if version == 0:
                db.execute("PRAGMA user_version = 1")

    def connect(self):
        from .task_core.inspection import reopen_legacy
        db = reopen_legacy(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def enqueue(self, project, argv, identifier=None):
        plan = plan_project(self.instance, project)
        check_run(plan)
        if not argv or any(not isinstance(v, str) for v in argv) or not argv[0]:
            raise ValueError("provide an explicit executable and arguments")
        executable = shutil.which(argv[0])
        if not executable:
            raise ValueError("executable not found; use an absolute path or PATH")
        argv = [str(Path(executable).resolve()), *argv[1:]]
        if identifier is None:
            identifier = uuid.uuid4().hex
        elif not isinstance(identifier, str) or len(identifier) != 32 or any(c not in "0123456789abcdef" for c in identifier):
            raise ValueError("invalid job identifier")
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO jobs(id, project, argv, state, created_at) VALUES(?,?,?,'pending',?)",
                       (identifier, project, json.dumps(argv), now()))
        return identifier

    def jobs(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT id, project, state, created_at, started_at, finished_at, exit_code, error "
                "FROM jobs ORDER BY rowid")]

    def receipt_page(self, project, direction, anchor, limit):
        """Read one page in enqueue order, never the arguments or error log."""
        if project not in ("llm_chat", "llm_sample") or direction not in ("latest", "older", "newer"):
            raise ValueError("unknown receipt list")
        if (direction == "latest") != (anchor is None) or not 1 <= limit <= 30:
            raise ValueError("invalid receipt page")
        with closing(self.connect()) as db:
            # Resolve the full ID and its neighbours in one snapshot. A new
            # arrival must not shift the next page, even for tied timestamps.
            db.execute("BEGIN")
            query = "SELECT id, state, created_at FROM jobs WHERE project=?"
            args = [project]
            newer = direction == "newer"
            if anchor is not None:
                row = db.execute("SELECT rowid FROM jobs WHERE project=? AND id=?", (project, anchor)).fetchone()
                if row is None:
                    raise ValueError("unknown receipt")
                query += " AND rowid>?" if newer else " AND rowid<?"
                args.append(row[0])
            query += " ORDER BY rowid ASC LIMIT ?" if newer else " ORDER BY rowid DESC LIMIT ?"
            rows = [dict(row) for row in db.execute(query, (*args, limit + 1))]
        if anchor is not None and not rows:
            raise ValueError("empty receipt page")
        page = rows[:limit]
        more = len(rows) > limit
        if newer:
            return page[::-1], more, True
        return page, anchor is not None, more

    def review(self, identifier, data=None):
        """Keep operator assessments separate from process exit status."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT state, exit_code, error FROM jobs WHERE id=?", (identifier,)).fetchone()
            if job is None:
                raise ValueError("unknown job")
            db.execute("""CREATE TABLE IF NOT EXISTS task_reviews (
                job TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(job, revision))""")
            history = [json.loads(row[0]) for row in db.execute(
                "SELECT body FROM task_reviews WHERE job=? ORDER BY revision", (identifier,))]
            if data is None:
                return history
            if job["state"] in ("pending", "running"):
                raise ValueError("task is still active")
            if not isinstance(data, dict) or data.get("outcome") not in (
                    "completed", "partial", "failed", "refused"):
                raise ValueError("invalid reviewed outcome")
            if type(data.get("expected_revision")) is not int or data["expected_revision"] != len(history):
                raise ValueError("review revision conflict")
            constraints = data.get("constraints")
            if not isinstance(constraints, list) or not all(isinstance(v, str) for v in constraints):
                raise ValueError("expected explicit constraints as a list")
            evidence = data.get("evidence")
            if not isinstance(evidence, str) or not evidence.strip():
                raise ValueError("expected review evidence")
            record = {"revision": len(history) + 1, "outcome": data["outcome"],
                      "evidence": evidence, "constraints": constraints, "job": identifier,
                      "execution": dict(job), "reviewed_at": now(), "author": "operator"}
            db.execute("INSERT INTO task_reviews VALUES(?,?,?)",
                       (identifier, record["revision"], json.dumps(record)))
            return record

    def claim(self, expected_id=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone():
                return None
            row = db.execute("SELECT * FROM jobs WHERE state='pending' ORDER BY rowid LIMIT 1").fetchone()
            if row is None or (expected_id is not None and row["id"] != expected_id):
                return None
            db.execute("UPDATE jobs SET state='running', started_at=? WHERE id=?", (now(), row["id"]))
            return dict(row)

    def finish(self, identifier, state, exit_code=None, error=None):
        if state not in ("succeeded", "failed", "interrupted"):
            raise ValueError("invalid terminal state")
        with closing(self.connect()) as db, db:
            result = db.execute(
                "UPDATE jobs SET state=?, finished_at=?, exit_code=?, error=? WHERE id=? AND state='running'",
                (state, now(), exit_code, error, identifier))
            if result.rowcount != 1:
                raise ValueError("job is not running")

    def confirm_stopped(self, identifier):
        """Only the local operator may attest that a worker and its children have stopped.

        An old interrupted row alone does not attest to quiescence. Keep its
        execution status and any operator reviews intact, including on repeat.
        """
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET state='interrupted', finished_at=? WHERE id=? AND state='running'",
                       (now(), identifier))
            row = db.execute("SELECT started_at,finished_at FROM jobs WHERE id=? AND state='interrupted'",
                             (identifier,)).fetchone()
            if not row or not all(row):
                raise ValueError("expected an interrupted or running job")
            db.execute("""CREATE TABLE IF NOT EXISTS stopped_workers (
                          job TEXT PRIMARY KEY, started TEXT NOT NULL, finished TEXT NOT NULL,
                          confirmed TEXT NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO stopped_workers VALUES(?,?,?,?)", (identifier,*row,now()))
            if not db.execute("SELECT 1 FROM stopped_workers WHERE job=? AND started=? AND finished=?",
                              (identifier,*row)).fetchone():
                raise ValueError("worker confirmation mismatch")

    def cancel(self, identifier):
        with closing(self.connect()) as db, db:
            result = db.execute(
                "UPDATE jobs SET state='cancelled', finished_at=? WHERE id=? AND state='pending'",
                (now(), identifier))
            if result.rowcount != 1:
                raise ValueError("only pending jobs can be cancelled")

    def work_once(self, expected_id=None):
        job = self.claim(expected_id)
        if job is None:
            return None
        return self.execute_claimed(job)

    def execute_claimed(self, job):
        """Execute a job already atomically claimed by this worker."""
        identifier = job["id"]
        try:
            plan = plan_project(self.instance, job["project"])
            check_run(plan)
            adapter = ADAPTERS.get(plan["runtime"])
            if adapter is None:
                raise ValueError("no adapter for this runtime")
            code = adapter(plan, json.loads(job["argv"]))
        except KeyboardInterrupt:
            # A child may still be alive. Preserve the running claim until manual review.
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            self.finish(identifier, "failed", error=str(exc))
        else:
            self.finish(identifier, "succeeded" if code == 0 else "failed", code)
        return next(row for row in self.jobs() if row["id"] == identifier)
