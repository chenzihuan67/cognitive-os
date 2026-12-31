"""Local owner-only serial intake queue. Admission is not installation or permission."""
import json
from threading import Event, RLock, Thread
import time
from uuid import uuid4

from .studio_profiles import LOCAL_TEXT
from .studio_install import reporting


class ModelInstallQueue:
    def __init__(self, access):
        self.access = access
        self.guard = RLock()
        self.wake = Event()
        self.thread = None
        self.stopping = False
        with access.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS personal_model_queue(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, pin TEXT NOT NULL,
                state TEXT NOT NULL, phase TEXT NOT NULL, created REAL NOT NULL,
                updated REAL NOT NULL, progress TEXT NOT NULL DEFAULT '{}')""")
            db.execute("UPDATE personal_model_queue SET state='needs_review',phase='interrupted',updated=? "
                       "WHERE state='running'", (time.time(),))
            self.paused = bool(db.execute("SELECT 1 FROM personal_model_queue WHERE state IN "
                                          "('queued','needs_review')").fetchone())

    def status(self):
        with self.guard, self.access.db() as db:
            rows = [dict(id=i, name=n, pin=p, state=s, phase=h, created=c, updated=u,
                         progress=json.loads(v)) for i,n,p,s,h,c,u,v in db.execute(
                "SELECT id,name,pin,state,phase,created,updated,progress FROM personal_model_queue "
                "ORDER BY rowid DESC LIMIT 100")]
            return dict(paused=self.paused or self.stopping, items=rows[::-1])

    def enqueue(self, name, pin, confirmed):
        from .remote_access import need, installation_records, installation_states
        from .studio_install import supported
        need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT
             and pin == LOCAL_TEXT[name].digest, "仅允许明确确认的固定型号。")
        need(self.access.control is not None and supported(self.access.control.services.root),
             "需要原 Windows 托管工作台。")
        with self.guard, self.access.db() as db:
            db.execute('BEGIN IMMEDIATE')
            need(name not in installation_states(db, installation_records(db)), '已有原安装记录，请先核对。')
            saved = json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])
            need(name not in saved['personal'], '已有私人许可，无需下载。')
            # Do not reserve the real installation lane at admission time.
            need(not db.execute("SELECT 1 FROM personal_model_queue WHERE name=? AND state IN "
                                "('queued','running','needs_review')", (name,)).fetchone(),
                 '已在下载队列中。')
            now = time.time()
            db.execute("INSERT INTO personal_model_queue(id,name,pin,state,phase,created,updated) "
                       "VALUES(?,?,?,'queued','queued',?,?)", (uuid4().hex,name,pin,now,now))
            db.execute("DELETE FROM personal_model_queue WHERE state IN ('complete','failed','cancelled') "
                       "AND id NOT IN (SELECT id FROM personal_model_queue ORDER BY rowid DESC LIMIT 100)")
        with self.guard:
            # A fresh local approval can start a fresh queue. A queue interrupted
            # by restart must instead be consciously resumed by the owner.
            self.stopping = False
            self._start()
        return self.status()

    def cancel(self, id):
        from .remote_access import need
        with self.guard, self.access.db() as db:
            need(db.execute("UPDATE personal_model_queue SET state='cancelled',phase='cancelled',updated=? "
                            "WHERE id=? AND state='queued'", (time.time(),id)).rowcount == 1,
                 '仅能撤销等待中的项目，不终止在途安装。')
        self.wake.set()
        return self.status()

    def resume(self, confirmed):
        from .remote_access import need, installation_records, installation_states
        need(confirmed is True)
        with self.guard, self.access.db() as db:
            db.execute('BEGIN IMMEDIATE')
            history = installation_states(db,installation_records(db))
            need(not any(s in ('unconfirmed','incomplete_pending') for s in history.values()),
                 '原安装仍待核对，不自动重复下载。')
            for id,name,pin in db.execute("SELECT id,name,pin FROM personal_model_queue WHERE state='needs_review'"):
                self._settle(db,id,name,pin,history,interrupted=True)
            need(not db.execute("SELECT 1 FROM personal_model_queue WHERE state='needs_review'").fetchone(),
                 '原记录仍未核实。')
        with self.guard:
            self.paused = self.stopping = False
            self._start()
        return self.status()

    def _start(self):
        self.wake.set()
        if not self.paused and not self.stopping and self.thread is None:
            self.thread = Thread(target=self._run, name='personal-model-queue', daemon=False)
            self.thread.start()

    def stop(self):
        with self.guard:
            self.stopping = True
            thread = self.thread
            self.wake.set()
        if thread is not None:
            thread.join()
        with self.guard, self.access.db() as db:
            self.paused = bool(self.paused or db.execute(
                "SELECT 1 FROM personal_model_queue WHERE state='queued'").fetchone())

    @staticmethod
    def _settle(db,id,name,pin,history,interrupted=False,failed=False):
        saved = json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])
        state = history.get(name)
        if state == 'verified' and saved['personal'].get(name) in (pin,'sha256:'+pin):
            outcome, phase = 'complete','verified'
        elif state in ('unconfirmed','incomplete_pending','incomplete'):
            outcome, phase = 'needs_review','review'
        elif state == 'closed_unapproved':
            outcome, phase = 'failed','closed_unapproved'
        elif state == 'verified':
            # A receipt with no current exact grant is not a completed queue item.
            outcome, phase = 'failed','grant_not_current'
        elif interrupted:
            outcome, phase = 'failed','interrupted_not_replayed'
        elif failed:
            outcome, phase = 'failed','not_started'
        else:
            outcome, phase = 'needs_review','review'
        db.execute("UPDATE personal_model_queue SET state=?,phase=?,updated=? WHERE id=?",
                   (outcome,phase,time.time(),id))
        return outcome

    def _progress(self,id):
        last = [0.0, None, 0, None, None]
        def report(phase, completed=None, total=None):
            now = time.monotonic()
            if phase == last[1]:
                first_bytes = completed is not None and completed > 0 and last[2] == 0
                new_end = completed is not None and completed == total and completed > last[2]
                if not first_bytes and not new_end and now-last[0] < 1:
                    return
            # The observed rate includes already-cached layers, not just wire bytes.
            # No percentage/rate is guessed while the engine reports no counts.
            if phase != last[1]:
                last[2:] = [0, None, None]
            rate = None
            tick = last[4]
            if completed is not None and total and completed > last[2]:
                tick = time.time()
                if last[3] is not None and now > last[3]:
                    rate = (completed-last[2])/(now-last[3])
                last[2:4] = [completed, now]
            last[4] = tick
            value = dict(completed=completed,total=total,observed_bytes_per_second=rate,last_progress=tick)
            with self.access.db() as db:
                db.execute("UPDATE personal_model_queue SET phase=?,progress=?,updated=? "
                           "WHERE id=? AND state='running'", (phase,json.dumps(value),time.time(),id))
            last[:2] = [now,phase]
        return report

    def _run(self):
        from .remote_access import installation_records, installation_states, LaneBusy
        try:
            while True:
                # Management guard is never held while waiting. Legacy owner operations
                # and the queue share the exact same installation and GPU locks.
                if not self.access.management.acquire(blocking=False):
                    self.wake.wait(1); self.wake.clear()
                    with self.guard:
                        if self.stopping or self.paused: return
                    continue
                try:
                    with self.guard, self.access.db() as db:
                        if self.stopping or self.paused: return
                        db.execute('BEGIN IMMEDIATE')
                        history = installation_states(db,installation_records(db))
                        if any(s in ('unconfirmed','incomplete_pending') for s in history.values()):
                            self.paused = True
                            return
                        row = db.execute("SELECT id,name,pin FROM personal_model_queue WHERE state='queued' "
                                         "ORDER BY rowid LIMIT 1").fetchone()
                        if row is None:
                            return
                        id,name,pin = row
                        db.execute("UPDATE personal_model_queue SET state='running',phase='preflight',updated=? WHERE id=?",
                                   (time.time(),id))
                    busy = failed = False
                    try:
                        with reporting(self._progress(id)):
                            self.access.set_personal_model(name,pin,True)
                    except LaneBusy:
                        busy = True
                    except Exception:
                        failed = True
                    with self.guard, self.access.db() as db:
                        db.execute('BEGIN IMMEDIATE')
                        history = installation_states(db,installation_records(db))
                        if busy and name not in history:
                            # No reservation/pull was made; wait for the lane, rather than
                            # treating a temporary busy state as a failed download.
                            db.execute("UPDATE personal_model_queue SET state='queued',phase='waiting_lane',updated=? WHERE id=?",
                                       (time.time(),id))
                        else:
                            outcome = self._settle(db,id,name,pin,history,failed=failed)
                            if outcome == 'needs_review':
                                self.paused = True
                finally:
                    self.access.management.release()
                if busy:
                    self.wake.wait(2);self.wake.clear()
        except Exception:
            # An unexpected ledger/storage failure must not dispatch subsequent
            # jobs. A running row remains evidence, never an automatic retry.
            with self.guard:
                self.paused = True
                try:
                    with self.access.db() as db:
                        db.execute("UPDATE personal_model_queue SET state='needs_review',phase='interrupted',updated=? "
                                   "WHERE state='running'", (time.time(),))
                except Exception:
                    pass
        finally:
            with self.guard:
                self.thread = None
                # Enqueue may have raced with the last/no-work read.
                with self.access.db() as db:
                    pending = db.execute("SELECT 1 FROM personal_model_queue WHERE state='queued'").fetchone()
                if pending and not self.stopping and not self.paused:
                    self._start()
