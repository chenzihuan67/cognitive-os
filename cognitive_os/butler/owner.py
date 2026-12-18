"""Exclusive synthetic Studio session. No agent credentials or network calls here."""
from contextlib import contextmanager, closing
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import threading
import time

from init_instance import initialize
from ..studio import Studio, canonical, digest, require, now
from ..model_assets import Assets
from ..vault_candidate import plain
from .contract import MUTATIONS, SCHEMAS, VERSION, valid
from .lesson_evidence import validation_context, inspect_row

from .report_evidence import SAMPLES, EXPECTED, approved_report, context as report_context, verification_binding

SCHEMA = """
CREATE TABLE manager(identity TEXT PRIMARY KEY, project TEXT REFERENCES projects(id),
 goal TEXT, stopped INTEGER DEFAULT 0, slot INTEGER DEFAULT -1);
CREATE TABLE requests(id TEXT PRIMARY KEY, tool TEXT, args TEXT, binding TEXT,
 expires INTEGER, status TEXT, receipt TEXT, session TEXT);
CREATE TABLE lessons(id TEXT PRIMARY KEY, revision INTEGER, source TEXT, method TEXT,
 status TEXT, validation TEXT, previous TEXT);
CREATE TABLE journal(seq INTEGER PRIMARY KEY, stamp TEXT, action TEXT, target TEXT, detail TEXT);
CREATE TRIGGER no_edit BEFORE UPDATE ON journal BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER no_delete BEFORE DELETE ON journal BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TABLE health(slot INTEGER PRIMARY KEY, report TEXT);
"""


def uid():
    return secrets.token_hex(16)


def sha(value):
    return digest(canonical(value).encode())


def log(db, action, target, detail=""):
    return db.execute("INSERT INTO journal(stamp,action,target,detail) VALUES(?,?,?,?)",
                      (now(), action, target, detail)).lastrowid


def result(request, outcome, reason, task=None, evidence=(), **data):
    return dict(contract_version=VERSION, request_id=request, observed_at=now(),
                outcome=outcome, reason=reason, task_id=task, evidence_refs=list(evidence), **data)


def create(root, goal="Verify synthetic reports"):
    root = Path(root).absolute()
    plain(root.parent)
    require(root.name.startswith("butler-lab-") and goal.isprintable() and 0 < len(goal) <= 160,
            "new butler-lab-* directory and bounded goal required")
    require(not any((ancestor/"instance.toml").exists() or ancestor.name.lower()=="cognitiveos-studio-v1"
                    for ancestor in root.parents), "cannot nest inside an existing instance")
    root.mkdir(mode=0o700)
    app = Studio(initialize(root))
    project = app.project("Synthetic")
    identity = uid()
    with app.transaction() as db:
        db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
        db.execute("INSERT INTO manager(identity,project,goal) VALUES(?,?,?)", (identity, project, goal))
    (root / "butler.lab").write_text(canonical([str(root.resolve()), identity]), encoding="utf8")
    return root


@contextmanager
def session(root):
    root = plain(Path(root).absolute())
    require(root.name.startswith("butler-lab-"), "lab only")
    marker = plain(root / "butler.lab")
    path, identity = json.loads(marker.read_text(encoding="utf8"))
    require(path == str(root.resolve()) and marker.stat().st_nlink == 1, "foreign lab")
    config = plain(root / "instance.toml")
    require(config.read_bytes() == b"schema_version = 1\n", "unexpected instance")
    state = plain(root / ".cognitive-os")
    store = plain(state / "studio.sqlite3")
    with closing(sqlite3.connect(store.as_uri()+"?mode=ro", uri=True)) as db:
        require(db.execute("SELECT identity FROM manager").fetchall() == [(identity,)], "wrong identity")
    lock = state / "studio-session.sqlite3"
    if lock.exists():
        require(plain(lock).stat().st_nlink == 1, "invalid lock")
    with closing(sqlite3.connect(lock, timeout=0)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        app = Studio(config)
        app.assets = Assets(state, app)
        app.recover()
        owner = Owner(app)
        try:
            yield owner
        finally:
            owner.closed = True


def task(db, project, ident):
    row = db.execute("""SELECT t.id,t.state,t.revoked,t.hash,
        (SELECT max(seq) FROM events WHERE task=t.id) revision
        FROM tasks t WHERE project=? AND id=?""", (project, ident)).fetchone()
    require(row, "outside scope")
    return dict(row)


class Owner:
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.closed = False
        self.session = uid()
        self.calls = 0
        with app.transaction() as db:
            self.identity, self.project, self.goal, self.stopped, _ = db.execute("SELECT * FROM manager").fetchone()
            for row in db.execute("SELECT * FROM requests WHERE status IN ('pending','executing')").fetchall():
                state = "unknown" if row["status"] == "executing" else "denied"
                self.finish(db, row, state, "interrupted")
            # Reset only at exclusive session acquisition, never on a second contender.
            db.execute("CREATE TABLE IF NOT EXISTS resource(slot INTEGER PRIMARY KEY CHECK(slot=1),"
                       " state TEXT, ticket TEXT, engine TEXT, observed INTEGER)")
            db.execute("INSERT OR IGNORE INTO resource VALUES(1,'unknown','','',-1)")
            db.execute("UPDATE resource SET state='unknown'")
            log(db, "opened", self.identity)

    def status(self):
        return dict(cpu_threads=os.cpu_count(), disk_free_gib=shutil.disk_usage(self.app.root).free >> 30,
                    gpu="unknown", project_id=self.project, stopped=bool(self.stopped))

    def tick(self, stamp=None):
        slot = int(time.time() if stamp is None else stamp) // 60
        start = time.monotonic()
        with self.lock:
            if self.closed or self.stopped:
                return
            with self.app.transaction() as db:
                if not db.execute("UPDATE manager SET slot=? WHERE slot<?", (slot, slot)).rowcount:
                    return
                counts = dict(db.execute("SELECT state,count(*) FROM tasks WHERE project=? GROUP BY state",
                                         (self.project,)))
                requests = dict(db.execute("SELECT status,count(*) FROM requests GROUP BY status"))
                actions = []
                if counts.get("unknown") or requests.get("unknown") or requests.get("executing"):
                    actions.append("reconcile_before_dispatch")
                if counts.get("failed"):
                    actions.append("inspect_failure")
                if counts.get("review"):
                    actions.append("verify_result")
                if requests.get("pending"):
                    actions.append("review_request")
                report = dict(self.status(), counts=counts, wake="minute", tokens=None, cost=None,
                              next_actions=actions,
                              peak_vram=None, elapsed_ms=round((time.monotonic()-start)*1000, 3),
                              attention=bool(actions))
                db.execute("INSERT INTO health VALUES(?,?)", (slot, canonical(report)))
                db.execute("DELETE FROM health WHERE slot<=?", (slot-1440,))
                return report

    def stop(self):
        with self.lock, self.app.transaction() as db:
            require(not self.closed, "closed")
            self.stopped = True
            db.execute("UPDATE manager SET stopped=1")
            for row in db.execute("SELECT * FROM requests WHERE status='pending'").fetchall():
                self.finish(db, row, "denied", "stopped")
            log(db, "stop", self.identity)

    def resume(self):
        with self.lock:
            self._resume()
            self.stopped = False

    def _resume(self):
        with self.app.transaction() as db:
            require(not self.closed and not db.execute(
                "SELECT 1 FROM tasks WHERE state IN ('running','unknown')").fetchone()
                and not db.execute("SELECT 1 FROM requests WHERE status IN ('unknown','executing')").fetchone(),
                "reconcile first")
            db.execute("UPDATE manager SET stopped=0")
            log(db, "resume", self.identity)

    def check(self, db, tool, a):
        if tool == "task_propose":
            require(a["project_id"] == self.project, "project")
            return
        t = task(db, self.project, a["task_id"])
        if tool == "task_cancel_queued":
            require(t["state"] == "queued" and t["revision"] == a["expected_revision"], "stale")
        else:
            require(t["state"] in ("accepted","failed") and t["revision"] == a["evidence_ref"], "evidence")
            if a["replaces"] != "none":
                require(db.execute("SELECT 1 FROM lessons WHERE id=? AND status='validated'",
                                   (a["replaces"],)).fetchone(), "stale lesson")

    def call(self, tool, args):
        request = uid()
        with self.lock:
            if self.closed or self.calls >= 10:
                return result(request, "denied", "session_limit")
            self.calls += 1
            if type(tool) is not str or tool not in SCHEMAS or not valid(SCHEMAS[tool], args):
                return result(request, "denied", "invalid")
            request = args.get("request_id", request)
            try:
                if tool not in MUTATIONS:
                    return result(request, "ok", "observed", args.get("task_id"), data=self.read(tool,args))
                with self.app.transaction() as db:
                    old = db.execute("SELECT * FROM requests WHERE id=?", (request,)).fetchone()
                    if old:
                        require(old["tool"] == tool and old["args"] == canonical(args), "conflict")
                        if old["status"]=="executing":
                            return result(request,"unknown","restart_and_reconcile")
                        return json.loads(old["receipt"])
                    return self._register_pending(db, tool, args)
            except ValueError:
                return result(request,"denied","scope_or_conflict")
            except (OSError,sqlite3.Error):
                return result(request,"failed","unavailable")

    def _register_pending(self, db, tool, args):
        """Trusted owner/bridge registration only; caller owns lock and transaction."""
        require(not self.closed and not self.stopped, "closed or stopped")
        require(tool in MUTATIONS and valid(SCHEMAS[tool],args), "invalid request")
        self.check(db, tool, args)
        request = args["request_id"]
        expires = int(time.time()) + 300
        binding = sha([VERSION,self.identity,self.session,tool,args,expires])
        ref = log(db,"requested",request,binding)
        reply = result(request,"ok","pending_owner",args.get("task_id"),[ref])
        db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?)",
                   (request,tool,canonical(args),binding,expires,"pending",canonical(reply),self.session))
        return reply

    def read(self, tool, a):
        if tool == "system_status":
            return self.status()
        if tool == "engine_status":
            return dict(engine=a["engine"], state="enabled" if a["engine"]=="report" else "disabled",
                        observed_load="unknown")
        if tool == "update_check":
            return dict(repository="chenzihuan67/cognitive-os", ref="work/cognitive-butler",
                        state="offline_unverified")
        if tool == "asset_list":
            page = self.app.assets.page(offset=a["offset"])
            return [dict(id=r["id"],size=r["size"]) for r in page["items"]]
        with self.app.transaction(False) as db:
            if tool == "task_get":
                return task(db,self.project,a["task_id"])
            return [task(db,self.project,r[0]) for r in db.execute(
                "SELECT id FROM tasks WHERE project=? ORDER BY rowid DESC LIMIT 20 OFFSET ?",
                (self.project,a["offset"]))]

    def finish(self, db, row, state, reason, ident=None):
        ref = log(db,state,row["id"],reason)
        reply = result(row["id"],state,reason,ident or json.loads(row["args"]).get("task_id"),[ref])
        db.execute("UPDATE requests SET status=?,receipt=? WHERE id=?", (state,canonical(reply),row["id"]))
        return reply

    def pending(self):
        with self.app.transaction(False) as db:
            rows = [dict(r) for r in db.execute(
                "SELECT id,tool,args,binding,expires FROM requests WHERE status='pending'")]
            for row in rows:
                lineage = db.execute("SELECT detail FROM journal WHERE action='migration_proposed' AND target=?",
                                     (row["id"],)).fetchall()
                if lineage:
                    require(len(lineage) == 1, "ambiguous migration provenance")
                    row["migration"] = json.loads(lineage[0][0])
            return rows

    def decide(self, request, binding, approve):
        with self.lock:
            with self.app.transaction() as db:
                row = db.execute("SELECT * FROM requests WHERE id=? AND status='pending'", (request,)).fetchone()
                require(row and not self.closed and row["session"] == self.session, "stale")
                a, tool = json.loads(row["args"]), row["tool"]
                require(row["binding"] == binding == sha([VERSION,self.identity,self.session,tool,a,row["expires"]]),
                        "binding")
                if approve is not True or self.stopped or time.time() >= row["expires"]:
                    return self.finish(db,row,"denied","expired_or_rejected")
                self.check(db,tool,a)
                log(db,"approved",request,binding)
                if tool == "lesson_propose":
                    db.execute("INSERT INTO lessons VALUES(?,?,?,?,'candidate',NULL,?)",
                               (request,1,a["task_id"],canonical(a),a["replaces"]))
                    return self.finish(db,row,"ok","candidate")
                db.execute("UPDATE requests SET status='executing' WHERE id=?", (request,))
                log(db,"claim",request)
            try:
                if tool == "task_propose":
                    ident = self.app.submit(self.project,request,"report",SAMPLES[a["typed_payload"]["sample"]])
                    reason = "queued"
                else:
                    ident = a["task_id"]
                    self.app.decide(ident,"revoke")
                    reason = "cancelled"
            except Exception:
                with self.app.transaction() as db:
                    return self.finish(db,row,"unknown","inspect_studio")
            with self.app.transaction() as db:
                return self.finish(db,row,"ok",reason,ident)

    def reconcile(self, request):
        """Recover a lost local receipt only from matching Studio events."""
        with self.lock, self.app.transaction() as db:
            row = db.execute("SELECT * FROM requests WHERE id=? AND status='unknown'", (request,)).fetchone()
            require(row and not self.closed, "not unknown")
            a = json.loads(row["args"])
            ident = a.get("task_id", request)
            if not db.execute("SELECT 1 FROM tasks WHERE id=?", (ident,)).fetchone():
                require(row["tool"]=="task_propose" and not db.execute(
                    "SELECT 1 FROM events WHERE task=?", (ident,)).fetchone(), "unresolved")
                return self.finish(db,row,"failed","verified_absent")
            t = task(db,self.project,ident)
            if row["tool"] == "task_propose":
                spec, = db.execute("SELECT spec FROM tasks WHERE id=?", (ident,)).fetchone()
                require(json.loads(spec)["input_hash"] == digest(SAMPLES[a["typed_payload"]["sample"]])
                        and db.execute("SELECT 1 FROM events WHERE task=? AND action='queued' AND note=?",
                                       (ident,digest(spec.encode()))).fetchone(), "missing evidence")
            else:
                if t["state"]=="queued" and t["revision"]==a["expected_revision"]:
                    return self.finish(db,row,"failed","verified_unchanged")
                require(t["state"] == "cancelled" and t["revoked"] and db.execute(
                    "SELECT 1 FROM events WHERE task=? AND action='revoke' AND seq>?",
                    (ident,a["expected_revision"])).fetchone(), "missing evidence")
            return self.finish(db,row,"ok","reconciled",ident)

    def check_dispatch(self, db, ident, revision):
        t = task(db,self.project,ident)
        require(not self.closed and not self.stopped and t["state"] == "queued"
                and t["revision"] == revision and not db.execute(
                    "SELECT 1 FROM tasks WHERE state IN ('running','unknown')").fetchone()
                and not db.execute("SELECT 1 FROM requests WHERE status IN ('unknown','executing')").fetchone(),
                "blocked")
        approved_report(db, self.project, ident, "queued")

    def dispatch(self, ident, revision):
        """Owner only. No automatic inference or retry. Studio owns the CPU lane."""
        with self.lock:
            with self.app.transaction() as db:
                self.check_dispatch(db, ident, revision)
                log(db,"dispatch_attempt",ident,str(revision))
            start = time.monotonic()
            try:
                self.app.run(ident)
            finally:
                with self.app.transaction() as db:
                    state = task(db,self.project,ident)["state"]
                    log(db,"dispatch_result",ident,canonical(dict(state=state,
                        elapsed_ms=round((time.monotonic()-start)*1000,3))))
            return self.verify(ident)

    def dispatch_batch(self, items):
        """Owner-specified, finite batch; no auto-approve, auto-accept, or resume."""
        require(type(items) in (list, tuple) and 1 <= len(items) <= 5, "batch limit 1–5")
        require(all(type(item) in (list, tuple) and len(item)==2
                    and valid(SCHEMAS["task_get"], {"task_id":item[0]})
                    and type(item[1]) is int and 0 < item[1] <= 2147483647 for item in items),
                "invalid batch item")
        require(len({item[0] for item in items}) == len(items), "duplicate task")
        with self.lock:
            # All items must be authorized at the beginning, then recheck at each dispatch.
            with self.app.transaction(False) as db:
                for ident, revision in items:
                    self.check_dispatch(db, ident, revision)
            outcomes = []
            blocked = False
            for ident, revision in items:
                if blocked:
                    outcomes.append(dict(task_id=ident, outcome="not_attempted"))
                    continue
                try:
                    checksum = self.dispatch(ident, revision)
                    outcomes.append(dict(task_id=ident, outcome="review", checksum=checksum))
                except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                    blocked = True
                    try:
                        with self.app.transaction(False) as db:
                            observed = task(db, self.project, ident)["state"]
                    except (ValueError, OSError, sqlite3.Error):
                        observed = "unknown"
                    outcomes.append(dict(task_id=ident, outcome="blocked", observed=observed,
                                         reason=type(exc).__name__))
            return dict(results=outcomes, auto_accepted=False, stopped_on_error=blocked)

    def verify(self, ident):
        """Safe to repeat after interruption between Studio review and verification."""
        with self.lock, self.app.transaction() as db:
            require(not self.closed, "closed")
            value = report_context(db, self.project, ident, "review")
            log(db,"verified",ident,value["output_sha256"])
            log(db,"verified_context",ident,verification_binding(value))
            return value["output_sha256"]

    def revoke(self, ident, revision):
        with self.lock:
            with self.app.transaction(False) as db:
                require(not self.closed and task(db,self.project,ident)["revision"]==revision,"stale")
            self.app.decide(ident,"revoke")

    def resolve_interruption(self, ident, note):
        with self.lock:
            with self.app.transaction(False) as db:
                require(not self.closed and task(db,self.project,ident)["state"]=="unknown",
                        "not interrupted")
            self.app.decide(ident,"stopped",note)

    def accept(self, ident, checksum):
        with self.lock:
            require(not self.closed and not self.stopped, "closed or stopped")
            def guard(db):
                value = report_context(db, self.project, ident, "review")
                require(checksum == value["output_sha256"] and db.execute(
                    "SELECT 1 FROM journal WHERE target=? AND action='verified_context' AND detail=? AND seq>?",
                    (ident,verification_binding(value),value["receipt_ref"])).fetchone(), "unverified context; verify again")
            self.app.decide(ident,"accept",checksum,guard=guard)

    def lesson(self, ident, revision, validation=None):
        with self.lock, self.app.transaction() as db:
            row = db.execute("SELECT * FROM lessons WHERE id=? AND revision=?", (ident,revision)).fetchone()
            require(not self.closed and not self.stopped and row and row["status"]!="retracted", "stale")
            state = "retracted"
            if validation:
                require(row["status"]=="candidate" and task(db,self.project,validation)["state"]=="accepted",
                        "validation")
                inspect_row(db,self.project,row)
                bound = validation_context(db,self.project,row,validation)
                if row["previous"] != "none":
                    previous = db.execute("SELECT * FROM lessons WHERE id=? AND status='validated'",
                                          (row["previous"],)).fetchone()
                    require(previous, "stale correction")
                    inspect_row(db,self.project,previous)
                    require(db.execute("""UPDATE lessons SET status='retracted',revision=revision+1
                        WHERE id=? AND status='validated'""", (row["previous"],)).rowcount, "stale correction")
                    log(db,"retracted",row["previous"],ident)
                state = "validated"
            db.execute("UPDATE lessons SET revision=revision+1,status=?,validation=coalesce(?,validation) WHERE id=?",
                       (state,validation,ident))
            log(db,state,ident,validation or "")
            if validation:
                log(db,"lesson_validated_context",ident,sha(bound))

    def export(self):
        """Read-only continuity evidence. Authority always remains in the active lab."""
        with self.lock, self.app.transaction(False) as db:
            def rows(sql):
                return [dict(r) for r in db.execute(sql)]
            return dict(version=VERSION, identity=self.identity, goal=self.goal, project=self.project,
                        adapter="Studio/report:1", model=None, stopped=bool(self.stopped),
                        tasks=rows("SELECT id,state,revoked,hash FROM tasks ORDER BY id"),
                        events=rows("SELECT seq,task,action FROM events ORDER BY seq"),
                        receipts=rows("SELECT id,status,receipt FROM requests WHERE status!='pending' ORDER BY id"),
                        lessons=rows("SELECT * FROM lessons WHERE status='validated' ORDER BY id"),
                        revoked=rows("SELECT id,revision FROM lessons WHERE status='retracted' ORDER BY id"))

    def inherit(self, snapshot):
        with self.lock:
            current = self.export()
            require(not self.closed and sha(snapshot)==sha(current), "stale or altered")
            return current
