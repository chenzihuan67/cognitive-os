"""Private durable FIFO queue. Explicit local worker; no implicit retry."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import uuid

from check_instance import check_instance
from .adapters import ADAPTERS
from .policy import check_run
from .registry import plan_project


def now():
    return datetime.now(timezone.utc).isoformat()


class JobQueue:
    def __init__(self, instance):
        self.instance = Path(instance).resolve()
        config = check_instance(self.instance)
        root = self.instance.parent
        state = root / ".cognitive-os"
        check_run({"instance_root": str(root), "workspace": str(state)})
        if state.resolve() != state:
            raise ValueError("queue state directory must not redirect")
        for group, field in (("collections", "path"), ("projects", "workspace")):
            for entry in config.get(group, {}).values():
                path = (root / entry[field].replace(chr(92), "/")).resolve()
                if path == state or state in path.parents or path in state.parents:
                    raise ValueError("queue state overlaps registered data")
        state.mkdir(exist_ok=True)
        self.database = state / "jobs.sqlite3"
        if self.database.is_symlink() or self.database.resolve() != self.database:
            raise ValueError("queue database must not redirect")
        with closing(self.connect()) as db, db:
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
        db = sqlite3.connect(self.database, timeout=15)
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
