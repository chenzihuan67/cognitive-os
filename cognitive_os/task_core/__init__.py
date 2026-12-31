"""Private task authority. Trusted local service only; no startup side effects.

Actor identities come from the host, never from a submitted request. The owner
issues exact per-task grants. No API here parses commands, paths or model text.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
import secrets
import sqlite3
import time
from uuid import uuid4

from ..private_state import state_database

# The requester cannot choose resource names or omit inconvenient locks.
RESOURCES = {
    "cpu.digest.v1": (),
    "gpu.text.v1": ("gpu:0", "engine:ollama"),
    "model.install.v1": ("gpu:0", "engine:ollama", "installer:0"),
    "gpu.image.v1": ("gpu:0", "engine:comfy"),
}

SCHEMA = """
CREATE TABLE authority(owner TEXT PRIMARY KEY, slots INTEGER NOT NULL);
CREATE TABLE workflows(id TEXT PRIMARY KEY, project TEXT NOT NULL, goal_ref TEXT NOT NULL,
                        graph_version INTEGER NOT NULL, state TEXT NOT NULL);
CREATE TABLE tasks(
    id TEXT PRIMARY KEY, request TEXT UNIQUE NOT NULL, workflow TEXT NOT NULL REFERENCES workflows,
    spec TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
    current_attempt TEXT, revoked INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE grants(
    task TEXT REFERENCES tasks, revision INTEGER, node TEXT NOT NULL, pin TEXT NOT NULL,
    valid_until INTEGER NOT NULL, fingerprint TEXT NOT NULL, PRIMARY KEY(task,revision));
CREATE TABLE attempts(
    id TEXT PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks, revision INTEGER NOT NULL,
    node TEXT NOT NULL, pin TEXT NOT NULL, input_hash TEXT NOT NULL, worker_hash TEXT NOT NULL,
    workspace_ref TEXT NOT NULL, session_ref TEXT, phase TEXT NOT NULL, started INTEGER NOT NULL,
    ended INTEGER, error TEXT, FOREIGN KEY(task,revision) REFERENCES grants);
CREATE UNIQUE INDEX one_active ON attempts(task) WHERE ended IS NULL;
CREATE TABLE leases(
    resource TEXT, generation INTEGER, attempt TEXT NOT NULL REFERENCES attempts,
    heartbeat INTEGER NOT NULL, released INTEGER, PRIMARY KEY(resource,generation));
CREATE UNIQUE INDEX one_holder ON leases(resource) WHERE released IS NULL;
CREATE TABLE events(
    seq INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks, attempt TEXT REFERENCES attempts,
    at INTEGER NOT NULL, kind TEXT NOT NULL, receipt_ref TEXT);
CREATE INDEX by_task ON events(task,seq);
"""


def digest(data):
    return sha256(data).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ValueError("expected opaque identifier")
    return value


def check_hash(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid digest")


def integer(value, lower=1, upper=2**63 - 1):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError("invalid integer")


@dataclass(frozen=True)
class Request:
    workflow: str
    capability: str
    input_ref: str
    input_hash: str
    deadline: int
    max_attempts: int = 1
    budget_unit: str = "local_attempts"
    priority: int = 0
    dependencies: tuple = ()
    parent: str | None = None

    def encode(self):
        identifier(self.workflow)
        identifier(self.input_ref)
        check_hash(self.input_hash)
        integer(self.deadline)
        integer(self.max_attempts, 1, 10)
        integer(self.priority, 0, 100)
        if self.capability not in RESOURCES or self.budget_unit != "local_attempts":
            raise ValueError("unsupported capability or budget")
        if type(self.dependencies) is not tuple or len(self.dependencies) > 32:
            raise ValueError("invalid dependencies")
        return json.dumps(asdict(self), sort_keys=True)


@dataclass(frozen=True)
class Ticket:
    task: str
    attempt: str
    secret: str

    def __repr__(self):
        return f"Ticket({self.task}, {self.attempt})"


def event(db, task, kind, attempt=None, receipt=None):
    db.execute("INSERT INTO events(task,attempt,at,kind,receipt_ref) VALUES(?,?,?,?,?)",
               (task, attempt, time.time_ns(), kind, receipt))


def fetch(db, task):
    row = db.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone()
    if not row or digest(row["spec"].encode()) != row["fingerprint"]:
        raise ValueError("missing or damaged task")
    return row, json.loads(row["spec"])


class Core:
    """One owner and fixed CPU capacity per new, isolated instance."""

    def __init__(self, instance, owner, slots=1):
        self.path = state_database(instance, "tasks.sqlite3")
        self.owner = identifier(owner)
        integer(slots, 1, 64)
        self.slots = slots
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                for statement in SCHEMA.strip().rstrip(";").split(";"):
                    db.execute(statement)
                db.execute("INSERT INTO authority VALUES(?,?)", (owner, slots))
                db.execute("PRAGMA user_version=1")
            elif version != 1 or db.execute("SELECT * FROM authority").fetchall() != [(owner, slots)]:
                raise PermissionError("authority mismatch")

    @contextmanager
    def _transaction(self, write=True):
        for name in ("jobs.sqlite3", "studio.sqlite3", "remote-access.sqlite3"):
            if self.path.with_name(name).exists():
                raise ValueError("isolated instance required")
        with closing(sqlite3.connect(self.path, timeout=15, isolation_level=None)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def _owner(self, actor):
        if actor != self.owner:
            raise PermissionError("owner only")

    def workflow(self, actor, workflow, project, goal):
        self._owner(actor)
        with self._transaction() as db:
            db.execute("INSERT INTO workflows VALUES(?,?,?,1,'open')",
                       (identifier(workflow), identifier(project), identifier(goal)))

    def submit(self, actor, request_id, request):
        self._owner(actor)
        identifier(request_id)
        spec = request.encode()
        fingerprint = digest(spec.encode())
        with self._transaction() as db:
            prior = db.execute("SELECT id,spec FROM tasks WHERE request=?", (request_id,)).fetchone()
            if prior:
                if prior[1] != spec:
                    raise ValueError("conflicting request")
                return prior[0]
            if not db.execute("SELECT 1 FROM workflows WHERE id=? AND state='open'",
                              (request.workflow,)).fetchone():
                raise ValueError("workflow not open")
            refs = request.dependencies + (() if request.parent is None else (request.parent,))
            for ref in refs:
                if not db.execute("SELECT 1 FROM tasks WHERE id=? AND workflow=?",
                                  (identifier(ref), request.workflow)).fetchone():
                    raise ValueError("foreign task")
            task = uuid4().hex
            db.execute("""INSERT INTO tasks(id,request,workflow,spec,fingerprint,state)
                          VALUES(?,?,?,?,?,'waiting_authorization')""",
                       (task, request_id, request.workflow, spec, fingerprint))
            event(db, task, "submitted", receipt=fingerprint)
            return task

    def authorize(self, actor, task, node, pin, valid_until):
        self._owner(actor)
        identifier(node)
        check_hash(pin)
        integer(valid_until)
        if node == actor:
            raise ValueError("reviewer must be independent")
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec = fetch(db, task)
            count = db.execute("SELECT count(*) FROM attempts WHERE task=?", (task,)).fetchone()[0]
            if (row["state"] not in ("waiting_authorization", "failed") or row["revoked"]
                    or count >= spec["max_attempts"] or not time.time() < valid_until <= spec["deadline"]):
                raise PermissionError("no authority or budget")
            revision = row["revision"] + 1
            db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?)",
                       (task, revision, node, pin, valid_until, row["fingerprint"]))
            db.execute("UPDATE tasks SET state='queued',revision=? WHERE id=?", (revision, task))
            event(db, task, "authorized", receipt=str(revision))

    @staticmethod
    def _grant(db, row, node, pin):
        grant = db.execute("SELECT * FROM grants WHERE task=? AND revision=?",
                           (row["id"], row["revision"])).fetchone()
        if (not grant or row["revoked"] or grant["node"] != node or grant["pin"] != pin
                or grant["valid_until"] <= time.time() or grant["fingerprint"] != row["fingerprint"]):
            raise PermissionError("grant invalid")

    def claim(self, task, node, pin):
        """Trusted host supplies the measured worker and software/model pin."""
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec = fetch(db, task)
            if row["state"] not in ("queued", "waiting_resource"):
                return None
            self._grant(db, row, node, pin)
            if any(fetch(db, dep)[0]["state"] != "accepted" for dep in spec["dependencies"]):
                return None
            resources = RESOURCES[spec["capability"]]
            held = {r[0] for r in db.execute("SELECT resource FROM leases WHERE released IS NULL")}
            if not resources:
                free = [f"cpu:{n}" for n in range(self.slots) if f"cpu:{n}" not in held]
                resources = free[:1]
            if not resources or held.intersection(resources):
                if row["state"] != "waiting_resource":
                    db.execute("UPDATE tasks SET state='waiting_resource' WHERE id=?", (task,))
                    event(db, task, "waiting_resource")
                return None
            attempt = uuid4().hex
            secret = secrets.token_hex(32)
            now = time.time_ns()
            db.execute("""INSERT INTO attempts(id,task,revision,node,pin,input_hash,worker_hash,
                          workspace_ref,phase,started) VALUES(?,?,?,?,?,?,?,?,'admitted',?)""",
                       (attempt, task, row["revision"], node, pin, spec["input_hash"],
                        digest(secret.encode()), uuid4().hex, now))
            for key in resources:
                db.execute("""INSERT INTO leases(resource,generation,attempt,heartbeat)
                              SELECT ?,coalesce(max(generation),0)+1,?,? FROM leases WHERE resource=?""",
                           (key, attempt, now, key))
            db.execute("UPDATE tasks SET state='admitted',current_attempt=? WHERE id=?", (attempt, task))
            event(db, task, "admitted", attempt)
            return Ticket(task, attempt, secret)

    def status(self, actor, task):
        self._owner(actor)
        with self._transaction(False) as db:
            db.row_factory = sqlite3.Row
            row, _ = fetch(db, task)
            return {key: row[key] for key in ("id", "state", "current_attempt", "revision", "revoked")}

    def resources(self, actor):
        self._owner(actor)
        with self._transaction(False) as db:
            return db.execute("""SELECT resource,generation,attempt,heartbeat FROM leases
                                 WHERE released IS NULL ORDER BY resource""").fetchall()

    def events(self, actor, task, cursor=0, limit=50):
        self._owner(actor)
        integer(cursor, 0)
        integer(limit, 1, 100)
        with self._transaction(False) as db:
            return db.execute("""SELECT seq,at,kind,attempt,receipt_ref FROM events
                                 WHERE task=? AND seq>? ORDER BY seq LIMIT ?""",
                              (task, cursor, limit)).fetchall()
