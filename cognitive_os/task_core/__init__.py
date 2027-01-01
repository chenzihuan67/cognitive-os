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
    "cpu.difference.v1": (),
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
    if row["state"] == "accepted":
        # Dependencies must never unlock on an unsubstantiated acceptance.
        Core._artifact(db, task, row)
    return row, json.loads(row["spec"])


def initialize_schema(db, owner, slots):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
        for statement in SCHEMA.strip().rstrip(";").split(";"):
            db.execute(statement)
        db.execute("INSERT INTO authority VALUES(?,?)", (owner, slots))
        db.execute("PRAGMA user_version=1")
        version = 1
    if version not in (1, 2, 3) or db.execute("SELECT * FROM authority").fetchall() != [(owner, slots)]:
        raise PermissionError("authority mismatch")
    if version == 1:
        db.execute("""CREATE TABLE stops(
            attempt TEXT PRIMARY KEY REFERENCES attempts, source TEXT NOT NULL,
            evidence_hash TEXT NOT NULL, at INTEGER NOT NULL)""")
        version = 2
    if version == 2:
        db.execute("""CREATE TABLE artifacts(
            attempt TEXT PRIMARY KEY REFERENCES attempts, task TEXT NOT NULL REFERENCES tasks,
            project TEXT NOT NULL, origin TEXT NOT NULL, digest TEXT NOT NULL,
            version INTEGER NOT NULL, artifact_ref TEXT UNIQUE NOT NULL, at INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE reviews(
            attempt TEXT PRIMARY KEY REFERENCES artifacts, reviewer TEXT NOT NULL,
            digest TEXT NOT NULL, criteria_ref TEXT NOT NULL, evidence_hash TEXT NOT NULL,
            verdict TEXT NOT NULL, at INTEGER NOT NULL)""")
        db.execute("PRAGMA user_version=3")


class Core:
    """One owner and fixed CPU capacity per new, isolated instance."""

    def __init__(self, instance, owner, slots=1):
        self.path = state_database(instance, "tasks.sqlite3")
        self.owner = identifier(owner)
        integer(slots, 1, 64)
        self.slots = slots
        from .inspection import selecting
        with selecting(self.path), self._transaction(initializing=True):
            pass

    @contextmanager
    def _transaction(self, write=True, *, initializing=False):
        from .inspection import check_mode, present, verify
        check_mode(self.path)
        if not present(self.path) and not initializing:
            raise ValueError("missing authority")
        mode = "rwc" if initializing else ("rw" if write else "ro")
        uri = self.path.as_uri() + "?mode=" + mode
        with closing(sqlite3.connect(uri, uri=True, timeout=15, isolation_level=None)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if initializing:
                initialize_schema(db, self.owner, self.slots)
            if verify(db) != (self.owner, self.slots):
                raise PermissionError("authority mismatch")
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
                if not db.execute("SELECT 1 FROM tasks WHERE id=? AND workflow=? AND revoked=0",
                                  (identifier(ref), request.workflow)).fetchone():
                    raise ValueError("foreign task")
            task = uuid4().hex
            db.execute("""INSERT INTO tasks(id,request,workflow,spec,fingerprint,state)
                          VALUES(?,?,?,?,?,'waiting_authorization')""",
                       (task, request_id, request.workflow, spec, fingerprint))
            event(db, task, "submitted", receipt=fingerprint)
            return task

    def authorize(self, actor, task, node, pin, valid_until, *, initial_fingerprint=None, expected_revision=None):
        self._owner(actor)
        identifier(node)
        check_hash(pin)
        integer(valid_until)
        if node == actor:
            raise ValueError("reviewer must be independent")
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec = fetch(db, task)
            if row["state"] == "failed":
                from .inspection import cleanup_pending
                if cleanup_pending(db) == (task, row["current_attempt"]):
                    raise PermissionError("cleanup still pending")
            if expected_revision is not None:
                integer(expected_revision)
                if row["revision"] != expected_revision or row["state"] not in ("queued", "waiting_resource"):
                    raise PermissionError("stale renewal")
            if initial_fingerprint is not None and (
                    row["fingerprint"] != initial_fingerprint or row["revision"] != 0
                    or row["state"] != "waiting_authorization"):
                raise PermissionError("stale initial approval")
            count = db.execute("SELECT count(*) FROM attempts WHERE task=?", (task,)).fetchone()[0]
            if (row["state"] not in ("waiting_authorization", "failed", "queued", "waiting_resource") or row["revoked"]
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

    def claim(self, task, node, pin, *, capability=None, expected_revision=None,
              node_capabilities=None, node_limit=None):
        """Trusted host supplies the measured worker and software/model pin."""
        with self._transaction() as db:
            return self._claim(db, task, node, pin, capability=capability, expected_revision=expected_revision,
                               node_capabilities=node_capabilities, node_limit=node_limit)

    def claim_dispatch(self, task, node, pin, *, data, session, capability, expected_revision=None,
                       node_capabilities=None, node_limit=None, remeasure_pin=None, before_commit=None):
        """Only for prepared input. Optional host pin recheck, no driver I/O before commit."""
        with self._transaction() as db:
            ticket = self._claim(db, task, node, pin, capability=capability, expected_revision=expected_revision,
                                 node_capabilities=node_capabilities, node_limit=node_limit)
            if ticket and remeasure_pin is not None:
                pin = remeasure_pin()
            if ticket and self._dispatch(db, ticket, node, pin, data, session):
                if before_commit is not None:
                    before_commit()
                return ticket
            return None

    def _held(self, db, only=None):
        """An incomplete lease set is not evidence of a free slot."""
        from .inspection import ACTIVE
        held = set()
        groups = {}
        args = (only,) if only is not None else ()
        leases = "SELECT attempt,resource,generation FROM leases WHERE released IS NULL"
        for attempt, key, generation in db.execute(leases + (" AND attempt=?" if args else ""), args):
            integer(generation)
            held.add(key)
            groups.setdefault(attempt, set()).add(key)
        active = """SELECT a.id,a.phase,a.revision,t.state,t.current_attempt,t.revision,t.spec,t.fingerprint
                    FROM attempts a LEFT JOIN tasks t ON t.id=a.task WHERE a.ended IS NULL"""
        for attempt, phase, revision, state, current, grant, body, fingerprint in db.execute(
                active + (" AND a.id=?" if args else ""), args):
            if (phase not in ACTIVE or phase != state or attempt != current or revision != grant
                    or not isinstance(body, str) or digest(body.encode()) != fingerprint):
                raise ValueError("unbound active attempt")
            required = RESOURCES.get(json.loads(body).get("capability"))
            keys = groups.pop(attempt, set())
            if required == ():
                if len(keys) != 1 or not keys <= {f"cpu:{n}" for n in range(self.slots)}:
                    raise ValueError("invalid CPU slot")
            elif not required or keys != set(required):
                raise ValueError("incomplete active lease group")
        if groups or (only is not None and not held):
            raise ValueError("unbound active lease")
        return held

    def _claim(self, db, task, node, pin, *, capability=None, expected_revision=None,
               node_capabilities=None, node_limit=None):
        db.row_factory = sqlite3.Row
        row, spec = fetch(db, task)
        if row["state"] not in ("queued", "waiting_resource"):
            return None
        if (not db.execute("SELECT 1 FROM workflows WHERE id=? AND state='open'",
                           (row["workflow"],)).fetchone()
                or db.execute("SELECT 1 FROM events WHERE task=? AND kind='project_closed'", (task,)).fetchone()):
            raise PermissionError("workflow is not open for admission")
        if expected_revision is not None:
            integer(expected_revision)
            if expected_revision != row["revision"]:
                raise PermissionError("stale grant revision")
        # A batch changes its own checkpoint on the first dispatch. Verify
        # each selected task again under the admission lock before reserving
        # resources or charging any subsequent attempt.
        from .archive import validate_task
        validate_task(db, row, self.owner, self.slots)
        self._grant(db, row, node, pin)
        if capability is not None and capability != spec["capability"]:
            raise PermissionError("capability mismatch")
        if node_capabilities is not None and spec["capability"] not in node_capabilities:
            raise PermissionError("capability not registered for this node")
        if node_limit is not None:
            integer(node_limit, 1, 64)
            active = db.execute("SELECT COUNT(*) FROM attempts WHERE node=? AND ended IS NULL",
                                (node,)).fetchone()[0]
            if active >= node_limit:
                return None
        dependencies = list(spec["dependencies"])
        if spec["parent"] and spec["parent"] not in dependencies:
            dependencies.append(spec["parent"])
        if any(fetch(db, dep)[0]["state"] != "accepted" for dep in dependencies):
            return None
        resources = RESOURCES[spec["capability"]]
        held = self._held(db)
        if not resources:
            free = [f"cpu:{n}" for n in range(self.slots) if f"cpu:{n}" not in held]
            resources = free[:1]
        if "gpu:0" in resources:
            from .inspection import cleanup_pending
            if cleanup_pending(db):
                held.add("gpu:0")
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

    @staticmethod
    def _active(db, task, attempt):
        row, spec = fetch(db, task)
        active = db.execute("SELECT * FROM attempts WHERE task=? AND id=? AND ended IS NULL",
                            (task, attempt)).fetchone()
        if not active or row["current_attempt"] != attempt or row["revision"] != active["revision"]:
            raise ValueError("stale attempt")
        return row, spec, active

    def _worker(self, db, ticket):
        row, spec, active = self._active(db, ticket.task, ticket.attempt)
        if not secrets.compare_digest(active["worker_hash"], digest(ticket.secret.encode())):
            raise PermissionError("invalid ticket")
        return row, spec, active

    @staticmethod
    def _transition(db, task, attempt, state):
        db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task))
        db.execute("UPDATE attempts SET phase=? WHERE id=?", (state, attempt))
        event(db, task, state, attempt)

    @staticmethod
    def _lease_clock_ok(db, attempt, now):
        from .inspection import valid_heartbeat
        rows = db.execute("""SELECT a.started,l.heartbeat,l.released FROM attempts a
                             JOIN leases l ON a.id=l.attempt WHERE a.id=?""", (attempt,)).fetchall()
        return bool(rows) and all(released is None and valid_heartbeat(started, stamp, now)
                                  for started, stamp, released in rows)

    def _end(self, db, task, attempt, state, source, evidence_hash):
        self._held(db, attempt)
        now = time.time_ns()
        if not Core._lease_clock_ok(db, attempt, now):
            raise ValueError("lease clock or release changed before stop")
        db.execute("INSERT INTO stops VALUES(?,?,?,?)", (attempt, source, evidence_hash, now))
        db.execute("UPDATE attempts SET phase=?,ended=?,error=? WHERE id=?",
                   (state, now, source if state == "failed" else None, attempt))
        released = db.execute("UPDATE leases SET released=? WHERE attempt=? AND released IS NULL",
                              (now, attempt))
        if not released.rowcount:
            raise ValueError("missing leases")
        db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task))
        event(db, task, source, attempt, evidence_hash)
        event(db, task, state, attempt)

    def dispatch(self, ticket, node, pin, data, session):
        """Commit the possible-send boundary before the trusted driver does I/O."""
        with self._transaction() as db:
            return self._dispatch(db, ticket, node, pin, data, session)

    def _dispatch(self, db, ticket, node, pin, data, session):
        db.row_factory = sqlite3.Row
        row, spec, active = self._worker(db, ticket)
        self._held(db, ticket.attempt)
        if row["state"] != "admitted":
            raise ValueError("already dispatched or stopped")
        try:
            self._grant(db, row, node, pin)
            if type(data) is not bytes or digest(data) != active["input_hash"]:
                raise PermissionError("wrong input")
            identifier(session)
        except (ValueError, PermissionError):
            self._end(db, ticket.task, ticket.attempt, "failed", "not_sent", row["fingerprint"])
            return False
        db.execute("UPDATE attempts SET session_ref=? WHERE id=?", (session, ticket.attempt))
        self._transition(db, ticket.task, ticket.attempt, "running")
        return True

    def dispatch_current(self, ticket, node, pin):
        """Check the same running attempt before handing its input to a peer."""
        with self._transaction(False) as db:
            db.row_factory = sqlite3.Row
            row, _, active = self._worker(db, ticket)
            self._held(db, ticket.attempt)
            if row["state"] != "running" or (active["node"], active["pin"]) != (node, pin):
                return False
            try:
                self._grant(db, row, node, pin)
            except PermissionError:
                return False
            return True

    def heartbeat(self, ticket):
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, _, _ = self._worker(db, ticket)
            if row["state"] not in ("running", "admitted"):
                return False
            self._held(db, ticket.attempt)
            now = time.time_ns()
            if not self._lease_clock_ok(db, ticket.attempt, now):
                return False
            db.execute("UPDATE leases SET heartbeat=? WHERE attempt=? AND released IS NULL",
                       (now, ticket.attempt))
            return True

    def lost(self, ticket):
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, _, _ = self._worker(db, ticket)
            if row["state"] == "running":
                self._transition(db, ticket.task, ticket.attempt, "unknown")

    def recover(self, actor, stale_before_ns):
        """Explicit sweep. Opening another client alone must not interrupt live work."""
        self._owner(actor)
        integer(stale_before_ns)
        with self._transaction() as db:
            rows = db.execute("""SELECT t.id,t.current_attempt,t.state,t.fingerprint FROM tasks t
                JOIN leases l ON t.current_attempt=l.attempt WHERE l.released IS NULL
                AND t.state IN ('admitted','running') GROUP BY t.id HAVING max(l.heartbeat)<?""",
                              (stale_before_ns,)).fetchall()
            for task, attempt, state, fingerprint in rows:
                self._recover_attempt(db, task, attempt, state, fingerprint)
            return len(rows)

    def _recover_attempt(self, db, task, attempt, state, fingerprint):
        if state == "admitted":
            # Dispatch hasn't committed; any racing dispatch now fails.
            self._end(db, task, attempt, "failed", "not_sent", fingerprint)
        elif state == "running":
            self._transition(db, task, attempt, "unknown")
        else:
            raise ValueError("not an active attempt")

    def cancel(self, actor, task):
        self._owner(actor)
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            self._cancel(db, task)

    def _cancel(self, db, task):
        """Apply within the caller's write transaction, including a cascade."""
        row, _ = fetch(db, task)
        if row["state"] == "accepted":
            raise ValueError("accepted result is immutable")
        if row["revoked"]:
            return
        attempt = row["current_attempt"]
        db.execute("UPDATE tasks SET revoked=1 WHERE id=?", (task,))
        event(db, task, "revoked", attempt)
        if row["state"] == "admitted":
            self._end(db, task, attempt, "cancelled", "not_sent", row["fingerprint"])
        elif row["state"] in ("running", "unknown"):
            self._transition(db, task, attempt, "cancel_requested")
        else:
            db.execute("UPDATE tasks SET state='cancelled' WHERE id=?", (task,))
            event(db, task, "cancelled", attempt)

    def confirm_stopped(self, actor, task, attempt, *, session, evidence_hash, verified_stopped):
        """Explicit owner attestation after checking the exact execution externally.

        A driver callback, elapsed timeout or model output cannot call this as owner.
        """
        self._owner(actor)
        check_hash(evidence_hash)
        if verified_stopped is not True:
            raise PermissionError("owner verification required")
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, _, active = self._active(db, task, attempt)
            if row["state"] not in ("unknown", "cancel_requested") or session != active["session_ref"]:
                raise ValueError("wrong stop evidence")
            self._end(db, task, attempt, "cancelled" if row["revoked"] else "failed",
                      "owner_verified_stop", evidence_hash)

    def completed(self, ticket, node, pin, session, artifact_ref, output):
        """Trusted synchronous driver only, after observing actual completion.

        Never map raw model responses or unauthenticated callbacks to this API.
        Output remains in the caller's private store. Receipt identity is the
        attempt, not a provider-controlled message ID.
        """
        identifier(artifact_ref)
        if type(output) is not bytes:
            raise ValueError("expected bytes")
        fingerprint = digest(output)
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec = fetch(db, ticket.task)
            attempt = db.execute("SELECT * FROM attempts WHERE task=? AND id=?",
                                 (ticket.task, ticket.attempt)).fetchone()
            if (not attempt or not secrets.compare_digest(attempt["worker_hash"], digest(ticket.secret.encode()))
                    or (node, pin, session) != (attempt["node"], attempt["pin"], attempt["session_ref"])):
                raise PermissionError("unbound receipt")
            previous = db.execute("SELECT artifact_ref,digest FROM artifacts WHERE attempt=?",
                                  (ticket.attempt,)).fetchone()
            if previous:
                if tuple(previous) != (artifact_ref, fingerprint):
                    raise ValueError("conflicting receipt")
                return fingerprint
            if row["state"] != "running":
                raise ValueError("late receipt")
            self._active(db, ticket.task, ticket.attempt)
            self._grant(db, row, node, pin)
            project = db.execute("SELECT project FROM workflows WHERE id=?", (spec["workflow"],)).fetchone()[0]
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?)",
                       (ticket.attempt, ticket.task, project, node, fingerprint, row["revision"],
                        artifact_ref, time.time_ns()))
            self._end(db, ticket.task, ticket.attempt, "review", "driver_completed", fingerprint)
            return fingerprint

    @staticmethod
    def _artifact(db, task, row):
        if row["revoked"] or row["state"] not in ("review", "accepted"):
            raise PermissionError("result unavailable")
        artifact = db.execute("""SELECT a.* FROM artifacts a JOIN attempts x ON x.id=a.attempt
            JOIN stops s ON s.attempt=x.id JOIN grants g ON g.task=x.task AND g.revision=x.revision
            WHERE a.task=? AND x.task=a.task AND x.id=? AND x.phase='review' AND x.ended IS NOT NULL
            AND x.node=a.origin AND g.node=x.node AND g.pin=x.pin AND g.fingerprint=?
            AND s.source='driver_completed' AND a.digest=s.evidence_hash AND a.version=?""",
                              (task, row["current_attempt"], row["fingerprint"], row["revision"])).fetchone()
        trail = db.execute("SELECT kind,receipt_ref FROM events WHERE task=? AND attempt=? ORDER BY seq",
                           (task, row["current_attempt"])).fetchall()
        actions = [tuple(e) for e in trail]
        if json.loads(row["spec"])["capability"] == "model.install.v1":
            # Progress can only sit between dispatch and the completion receipt.
            stop = 2
            while stop < len(actions) and actions[stop][0] == "install_progress":
                stop += 1
            del actions[2:stop]
        if not artifact or actions != [
                ("admitted", None), ("running", None), ("driver_completed", artifact["digest"]),
                ("review", None)] + ([("accepted", artifact["digest"])] if row["state"] == "accepted" else []):
            raise ValueError("incomplete receipt trail")
        check_hash(artifact["digest"])
        review = db.execute("SELECT * FROM reviews WHERE attempt=?", (row["current_attempt"],)).fetchone()
        if row["state"] == "accepted":
            owner = db.execute("SELECT owner FROM authority").fetchone()[0]
            if (not review or review["reviewer"] != owner or owner == artifact["origin"]
                    or review["verdict"] != "accepted" or review["digest"] != artifact["digest"]):
                raise ValueError("missing independent review")
            check_hash(review["evidence_hash"])
            identifier(review["criteria_ref"])
        elif review:
            raise ValueError("unexpected review")
        return dict(artifact)

    def result(self, actor, task):
        self._owner(actor)
        with self._transaction(False) as db:
            db.row_factory = sqlite3.Row
            row, _ = fetch(db, task)
            return self._artifact(db, task, row)

    def review(self, actor, task, attempt, output, *, criteria_ref, evidence_hash, accept):
        """Rehash the independently retrieved bytes before recording a verdict."""
        self._owner(actor)
        identifier(criteria_ref)
        check_hash(evidence_hash)
        if type(accept) is not bool or type(output) is not bytes:
            raise ValueError("invalid decision")
        fingerprint = digest(output)
        with self._transaction() as db:
            db.row_factory = sqlite3.Row
            row, _ = fetch(db, task)
            if row["state"] != "review" or row["current_attempt"] != attempt:
                raise ValueError("not pending review")
            artifact = self._artifact(db, task, row)
            if actor == artifact["origin"] or fingerprint != artifact["digest"]:
                raise PermissionError("independent matching review required")
            state = "accepted" if accept else "failed"
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?)",
                       (attempt, actor, fingerprint, criteria_ref, evidence_hash, state, time.time_ns()))
            db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task))
            event(db, task, state, attempt, fingerprint)

    def attempt_record(self, actor, task, attempt):
        """Owner inspection after restart, without ticket material or private bytes."""
        self._owner(actor)
        with self._transaction(False) as db:
            db.row_factory = sqlite3.Row
            record = db.execute("""SELECT x.id,x.task,x.node,x.pin,x.input_hash,x.workspace_ref,
                x.session_ref,x.phase,x.started,x.ended,x.error,x.revision,g.valid_until,
                s.source AS stop_source,s.evidence_hash AS stop_digest,
                r.reviewer,r.criteria_ref,r.evidence_hash AS review_digest,r.verdict
                FROM attempts x JOIN grants g ON g.task=x.task AND g.revision=x.revision
                LEFT JOIN stops s ON s.attempt=x.id LEFT JOIN reviews r ON r.attempt=x.id
                WHERE x.task=? AND x.id=?""", (task, attempt)).fetchone()
            if not record:
                raise ValueError("unknown attempt")
            return dict(record)
