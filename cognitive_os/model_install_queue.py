"""Local owner-only serial intake queue. Admission is not installation or permission."""
import json
from threading import Event, RLock, Thread
import time
from uuid import uuid4

from .studio_profiles import LOCAL_TEXT
from .studio_install import reporting


class QueueEngineNotReady(ValueError):
    """No pull was requested: the owner-confirmed queue awaits a usable engine."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason=reason if reason in ('missing','external','unconfirmed','unknown','start_failed','stopping') else 'unknown'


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
            if 'recovery' not in {r[1] for r in db.execute("PRAGMA table_info(personal_model_queue)")}:
                db.execute("ALTER TABLE personal_model_queue ADD COLUMN recovery INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE personal_model_queue SET state='needs_review',phase='interrupted',updated=? "
                       "WHERE state='running'", (time.time(),))
            self.paused = bool(db.execute("SELECT 1 FROM personal_model_queue WHERE state IN "
                                          "('queued','needs_review')").fetchone())

    def status(self):
        with self.guard, self.access.db() as db:
            rows = [dict(id=i, name=n, pin=p, state=s, phase=h, created=c, updated=u,
                         progress=json.loads(v), recovery=bool(r)) for i,n,p,s,h,c,u,v,r in db.execute(
                "SELECT id,name,pin,state,phase,created,updated,progress,recovery FROM personal_model_queue "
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
                            "WHERE id=? AND state='queued' AND recovery=0", (time.time(),id)).rowcount == 1,
                 '仅能撤销等待中的项目，不终止在途安装。')
        self.wake.set()
        return self.status()

    def recover(self, id, name, pin, confirmed):
        from .remote_access import need, installation_records, installation_states
        need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT
             and pin == LOCAL_TEXT[name].digest, "仅允许明确核对原固定型号。")
        with self.guard, self.access.db() as db:
            db.execute('BEGIN IMMEDIATE')
            history = installation_states(db, installation_records(db))
            need(history.get(name) in ('unconfirmed','closed_unapproved'))
            need(not any(n != name and v in ('unconfirmed','incomplete_pending') for n,v in history.items()))
            row = db.execute("SELECT name,pin,state,phase,recovery FROM personal_model_queue WHERE id=?",
                             (id,)).fetchone()
            need(row is not None and row[:2] == (name,pin)
                 and (row[2] == 'needs_review' or (row[2:4] == ('failed','closed_unapproved'))
                      or (row[2]=='queued' and row[4]==1 and self.paused)),
                 '只能核对工作台原来提交的中断安装。')
            need(not db.execute("SELECT 1 FROM personal_model_queue WHERE state='running'").fetchone(),
                 '仍有安装正在处理。')
            need(not db.execute("SELECT 1 FROM personal_model_queue WHERE recovery=1 AND state='queued' AND id<>?",
                                (id,)).fetchone())
            db.execute("UPDATE personal_model_queue SET state='queued',phase='recovery_queued',recovery=1,"
                       "updated=?,progress='{}' WHERE id=?", (time.time(),id))
        with self.guard:
            self.paused = self.stopping = False
            self._start()
        return self.status()

    def retry_clean(self,id,name,pin,confirmed):
        """Register one new attempt after explicit closure and actual clean proof.

        The original queue row and audit are kept. This operation deletes no
        model files and cannot turn an unfinished or granted install into a retry.
        """
        from .remote_access import need, installation_records, installation_states
        from .studio_install import clean_retry_target
        need(confirmed is True and isinstance(name,str) and name in LOCAL_TEXT and pin==LOCAL_TEXT[name].digest)
        need(self.access.control is not None)
        if not self.access.management.acquire(blocking=False):
            raise ValueError("有本机管理操作正在进行。本次未重新排队。")
        try:
            with self.access.gpu_guard(reconcile=True):
                need(self.access.control.runtime.shared_hold() is None and not self.access.app.gpu_busy(),"还有结果待核对。")
                need(self.access._install_engine_state() in ('stopped','managed'),"先核对本机引擎或原受管空闲状态，再确认安装位置。")
                def check(db):
                    history=installation_states(db,installation_records(db))
                    need(history.get(name)=='closed_unapproved',"只允许已经明确结束、未授权的原安装。")
                    need(not any(v in ('unconfirmed','incomplete_pending','incomplete') for v in history.values()))
                    saved=json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])
                    need(all(name not in saved[r] for r in ('personal','test')),"型号仍有原许可，不删除或接管。")
                    row=db.execute("SELECT name,pin,state,phase,recovery FROM personal_model_queue WHERE id=?",(id,)).fetchone()
                    need(row is not None and row[:2]==(name,pin) and
                         (row[2]=='needs_review' or row[2:4]==('failed','closed_unapproved') or
                          (row[2]=='queued' and row[4]==1 and self.paused)),"原尝试已变化。")
                    need(not db.execute("SELECT 1 FROM personal_model_queue WHERE state='running' OR (id<>? AND (state='needs_review' OR (state='queued' AND (name=? OR recovery=1))))",(id,name)).fetchone())
                    return row
                with self.guard,self.access.db() as db:
                    db.execute('BEGIN');original=check(db)
                verify=clean_retry_target(self.access,name,pin)
                with self.guard,self.access.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    need(check(db)==original,"原尝试已变化。")
                    verify(probe_engine=False)
                    now=time.time();new=uuid4().hex
                    db.execute("""CREATE TABLE IF NOT EXISTS personal_model_clean_retries(
                        original_id TEXT PRIMARY KEY,new_id TEXT NOT NULL UNIQUE,name TEXT NOT NULL,
                        pin TEXT NOT NULL,confirmed_at REAL NOT NULL)""")
                    db.execute("INSERT INTO personal_model_clean_retries VALUES(?,?,?,?,?)",(id,new,name,pin,now))
                    need(db.execute("DELETE FROM personal_model_install WHERE name=? AND state='closed_unapproved'",(name,)).rowcount==1)
                    db.execute("UPDATE personal_model_queue SET state='failed',phase='clean_retry_replaced',updated=? WHERE id=?",(now,id))
                    db.execute("INSERT INTO personal_model_queue(id,name,pin,state,phase,created,updated) VALUES(?,?,?,'queued','clean_retry_queued',?,?)",(new,name,pin,now,now))
                    db.execute("INSERT INTO audit(stamp,actor,action,status) VALUES(?,?,?,?)",(int(now),'owner','personalModel:'+name,'clean_retry_queued'))
                with self.guard:
                    self.paused=self.stopping=False
                    self._start()
            return self.status()
        finally:self.access.management.release()

    def resume(self, confirmed):
        from .remote_access import need, installation_records, installation_states
        need(confirmed is True)
        with self.guard, self.access.db() as db:
            db.execute('BEGIN IMMEDIATE')
            history = installation_states(db,installation_records(db))
            need(not db.execute("SELECT 1 FROM personal_model_queue WHERE recovery=1 AND state='queued'").fetchone(),
                 '请明确核对恢复项目，不自动重发。')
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
    def _settle(db,id,name,pin,history,interrupted=False,failed=False,recovery=False):
        saved = json.loads(db.execute("SELECT models FROM settings WHERE id=1").fetchone()[0])
        state = history.get(name)
        if state == 'verified' and saved['personal'].get(name) in (pin,'sha256:'+pin):
            outcome, phase = 'complete','verified'
        elif state in ('unconfirmed','incomplete_pending','incomplete'):
            outcome, phase = 'needs_review','review'
        elif state == 'closed_unapproved':
            outcome, phase = ('needs_review','review') if recovery else ('failed','closed_unapproved')
        elif state == 'verified':
            # A receipt with no current exact grant is not a completed queue item.
            outcome, phase = 'failed','grant_not_current'
        elif interrupted:
            outcome, phase = 'failed','interrupted_not_replayed'
        elif failed:
            outcome, phase = 'failed','not_started'
        else:
            outcome, phase = 'needs_review','review'
        row = db.execute("SELECT phase,progress FROM personal_model_queue WHERE id=?",(id,)).fetchone()
        progress = json.loads(row[1])
        if outcome != 'complete':
            progress['last_phase'] = row[0]
        db.execute("UPDATE personal_model_queue SET state=?,phase=?,updated=?,progress=? WHERE id=?",
                   (outcome,phase,time.time(),json.dumps(progress),id))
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
                        row = db.execute("SELECT id,name,pin,recovery FROM personal_model_queue WHERE state='queued' "
                                         "ORDER BY recovery DESC,rowid LIMIT 1").fetchone()
                        if row is None:
                            return
                        id,name,pin,recovery = row
                        pending = {n for n,s in history.items() if s in ('unconfirmed','incomplete_pending')}
                        if pending and (not recovery or pending != {name} or history[name]!='unconfirmed'):
                            self.paused = True
                            return
                        db.execute("UPDATE personal_model_queue SET state='running',phase=?,updated=? WHERE id=?",
                                   ('recovering' if recovery else 'preflight',time.time(),id))
                    busy = failed = engine_wait = False
                    engine_reason=None
                    prepared = False
                    try:
                        with reporting(self._progress(id)):
                            self.access.prepare_queued_install_engine(id,name,pin,bool(recovery),stopping=lambda:self.stopping)
                            prepared = True
                            if recovery:
                                self.access.set_personal_model(name,pin,True,recover_queue_id=id)
                            else:
                                self.access.set_personal_model(name,pin,True)
                    except LaneBusy:
                        busy = True
                    except QueueEngineNotReady as error:
                        engine_wait = True;engine_reason=error.reason
                    except Exception:
                        failed = True
                    with self.guard, self.access.db() as db:
                        db.execute('BEGIN IMMEDIATE')
                        history = installation_states(db,installation_records(db))
                        if engine_wait:
                            # No pull or install reservation was made by the
                            # preflight. Keep the original queued intent and
                            # wait for explicit owner recovery, not repeated starts.
                            db.execute("UPDATE personal_model_queue SET state='queued',phase='waiting_engine',updated=?,progress=? WHERE id=?",
                                       (time.time(),json.dumps({"reason":engine_reason}),id))
                            self.paused=True
                        elif busy and (name not in history or recovery):
                            # No reservation/pull was made; wait for the lane, rather than
                            # treating a temporary busy state as a failed download.
                            db.execute("UPDATE personal_model_queue SET state='queued',phase='waiting_lane',updated=? WHERE id=?",
                                       (time.time(),id))
                        else:
                            outcome = self._settle(db,id,name,pin,history,failed=failed,recovery=bool(recovery))
                            if outcome == 'needs_review' or (recovery and outcome != 'complete'):
                                self.paused = True
                finally:
                    self.access.management.release()
                if prepared or engine_wait:
                    # The same demand runtime owns the timer. Its idle check
                    # independently preserves an unresolved install or workload.
                    self.access.control.runtime.completed()
                if engine_wait:return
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
