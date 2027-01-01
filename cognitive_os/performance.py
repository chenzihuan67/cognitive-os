"""Optional private, local observations; never an authority to execute a task.

The store and versioned range query are deliberately independent of Studio
assets, grants, prompts and results. No outbound network or model calls.
"""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import math
import sqlite3
import time
from threading import Event, Thread
from pathlib import Path

from .inventory import probe_nvidia
from .private_state import state_database
from .vault_candidate import plain


VERSION = 1
INTERVAL = 10  # seconds; the probe itself has a bounded timeout
RETENTION = 7 * 86400
MAX_BUCKETS = 360
MAX_TASKS = 10000
MAX_GPUS = 16
GPU_METRICS = {
    "gpu.utilization": ("percent", "utilization_percent", 0, 100),
    "gpu.memory.total": ("MiB", "memory_total_mib", 1, None),
    "gpu.memory.free": ("MiB", "memory_free_mib", 0, None),
    "gpu.temperature": ("C", "temperature_c", 0, 200),
    "gpu.power": ("W", "power_w", 0, None),
}
GPU_UNITS = {name: row[0] for name, row in GPU_METRICS.items()}
GPU_UNITS["gpu.memory.used"] = "MiB"
REQUEST_METRICS = {
    "prompt_eval_count": "task.tokens.input",
    "eval_count": "task.tokens.output",
    "eval_duration": "task.decode.duration",
    "prompt_eval_duration": "task.prefill.duration",
    "total_duration": "task.engine.duration",
    "load_duration": "task.load.duration",
}
TASK_UNITS = {
    "task.elapsed": "s",
    "task.tokens.input": "token",
    "task.tokens.output": "token",
    "task.decode.duration": "ns",
    "task.prefill.duration": "ns",
    "task.engine.duration": "ns",
    "task.load.duration": "ns",
    "task.decode.throughput": "token/s",
}
_CAPTURE = ContextVar("performance_measurements", default=None)
SCHEMA = """
CREATE TABLE IF NOT EXISTS observations(
 stamp INTEGER NOT NULL, resource TEXT NOT NULL, label TEXT NOT NULL,
 metric TEXT NOT NULL, unit TEXT NOT NULL, source TEXT NOT NULL, value REAL NOT NULL,
 PRIMARY KEY(stamp,resource,metric,source));
CREATE INDEX IF NOT EXISTS observations_stamp ON observations(stamp);
CREATE TABLE IF NOT EXISTS probes(stamp INTEGER PRIMARY KEY,status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS work(
 stamp INTEGER NOT NULL, started REAL NOT NULL, task TEXT NOT NULL PRIMARY KEY,
 model TEXT NOT NULL, pin TEXT NOT NULL, kind TEXT NOT NULL, lane TEXT NOT NULL,
 outcome TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS work_stamp ON work(stamp);
CREATE TABLE IF NOT EXISTS work_metrics(
 task TEXT NOT NULL REFERENCES work(task) ON DELETE CASCADE,
 metric TEXT NOT NULL, unit TEXT NOT NULL, source TEXT NOT NULL, value REAL NOT NULL,
 PRIMARY KEY(task,metric,source));
PRAGMA user_version=1;
"""


def number(value, low=0, high=None):
    if type(value) not in (int, float):
        return None
    try:
        return float(value) if math.isfinite(value) and low <= value and (high is None or value <= high) else None
    except (OverflowError, TypeError, ValueError):
        return None


@contextmanager
def capture(measurements):
    """Capture only whitelisted, engine-reported fields for this thread/task."""
    token = _CAPTURE.set(measurements)
    try:
        yield
    finally:
        _CAPTURE.reset(token)


def engine_response(response):
    target = _CAPTURE.get()
    if target is None or not isinstance(response, dict):
        return
    from .ollama_adapter import engine_counter
    # A partial receipt replaces earlier engine observations. Never combine
    # the token count of one request with the duration of a different one.
    target.pop("task.decode.throughput", None)
    for field, metric in REQUEST_METRICS.items():
        value = engine_counter(response.get(field))
        if value is None:
            target.pop(metric, None)
        else:
            target[metric] = value
    n = target.get("task.tokens.output")
    duration = target.get("task.decode.duration")
    if n is not None and duration and number(n * 1e9 / duration) is not None:
        target["task.decode.throughput"] = n * 1e9 / duration


class Performance:
    def __init__(self, path, *, probe=probe_nvidia, clock=time.time, interval=INTERVAL):
        self.path = Path(path).absolute()
        self.probe = probe
        self.clock = clock
        self.interval = interval
        self.stop_event = Event()
        self.thread = None
        self.collector_state = "idle"
        plain(self.path.parent)
        if self.path.exists() and self.path.stat().st_nlink != 1:
            raise ValueError("performance database must not be hardlinked")
        with self.db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, VERSION):
                raise ValueError("unsupported performance schema")
            if version == 0 and db.execute("SELECT 1 FROM sqlite_master").fetchone():
                raise ValueError("unknown performance database")
            # Local telemetry reads may span several days. WAL lets the
            # observer write without an old chart blocking new observations.
            # This is only the separate telemetry DB; core ledgers unchanged.
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        if self.path.is_symlink() or self.path.resolve() != self.path:
            raise ValueError("performance database must not redirect")
        if self.path.exists() and self.path.stat().st_nlink != 1:
            raise ValueError("performance database must not be hardlinked")
        # Separate database and bounded lock wait; never join a Studio write.
        with closing(sqlite3.connect(self.path, timeout=.15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            yield db

    def start(self):
        if self.thread is not None:
            return
        self.thread = Thread(target=self._loop, name="performance-observer", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join()  # NVIDIA probe timeout already bounded
            self.thread = None

    def _loop(self):
        while not self.stop_event.is_set():
            self.collect_once()
            self.stop_event.wait(self.interval)

    def _prune(self, db, stamp):
        cutoff = stamp - RETENTION
        db.execute("DELETE FROM observations WHERE stamp < ?", (cutoff,))
        db.execute("DELETE FROM probes WHERE stamp < ?", (cutoff,))
        db.execute("DELETE FROM work WHERE stamp < ?", (cutoff,))
        db.execute("""DELETE FROM work WHERE task IN
            (SELECT task FROM work ORDER BY stamp DESC,task DESC LIMIT -1 OFFSET ?)""", (MAX_TASKS,))

    def collect_once(self):
        try:
            result = self.probe()
            if self.stop_event.is_set():
                return
            stamp = int(self.clock())
            status = result.get("status") if isinstance(result, dict) else None
            if status not in ("ok", "not_found", "probe_failed"):
                status = "probe_failed"
            devices = result.get("devices", []) if isinstance(result, dict) else []
            if status == "ok" and (not isinstance(devices, list) or not devices):
                status = "probe_failed"
            observations = []
            seen = set()
            for row in devices[:MAX_GPUS] if status == "ok" else ():
                if not isinstance(row, dict):
                    continue
                index, label = row.get("index"), row.get("name")
                if (type(index) is not int or not 0 <= index < MAX_GPUS or index in seen or
                        not isinstance(label, str) or not label or len(label) > 160 or not label.isprintable()):
                    continue
                seen.add(index)
                # Slot + model name keeps replacements distinct. Not a physical GPU UUID.
                resource = f"gpu:{index}:{label}"
                values = []
                for metric, (unit, key, low, high) in GPU_METRICS.items():
                    value = number(row.get(key), low, high)
                    if value is not None:
                        values.append((metric, unit, value))
                total = number(row.get("memory_total_mib"), 1)
                free = number(row.get("memory_free_mib"))
                if total is not None and free is not None and free <= total:
                    values.append(("gpu.memory.used", "MiB", total - free))
                observations.extend((stamp, resource, label, metric, unit, "nvidia-smi", value)
                                    for metric, unit, value in values)
            if status == "ok" and not observations:
                status = "probe_failed"
            with self.db() as db:
                db.execute("INSERT OR REPLACE INTO probes VALUES(?,?)", (stamp, status))
                # A repeat sample in the same second replaces rather than duplicates.
                db.execute("DELETE FROM observations WHERE stamp=?", (stamp,))
                db.executemany("INSERT INTO observations VALUES(?,?,?,?,?,?,?)", observations)
                self._prune(db, stamp)
            self.collector_state = status
        except Exception:
            # Telemetry is advisory; a broken probe or store cannot stop work.
            self.collector_state = "unavailable"

    def record_task(self, *, task, spec, started, ended, elapsed, outcome, measurements):
        """Record a completed attempt; no prompts, outputs, filenames or raw exceptions."""
        try:
            duration = number(elapsed)
            if duration is None:
                return
            # Only task identities and model pins already checked by Studio.
            kind, lane = spec["kind"], spec["lane"]
            name, pin = spec.get("name", ""), spec.get("pin", "")
            if not (kind in ("text","embedding","load","unload","image","comfy","import","report","video")
                    and lane in ("gpu","cpu") and outcome in ("review","failed","cancelled","unknown")
                    and all(isinstance(v,str) and len(v)<=160 and (not v or v.isprintable())
                            for v in (task,name,pin))):
                return
            stamp = int(ended)
            with self.db() as db:
                # One run per Studio task. Keep the first real observation.
                if not db.execute("INSERT OR IGNORE INTO work VALUES(?,?,?,?,?,?,?,?)",
                                  (stamp,started,task,name,pin,kind,lane,outcome)).rowcount:
                    return
                rows = [(task,"task.elapsed","s","studio-monotonic",duration)]
                for metric, value in measurements.items():
                    if metric in TASK_UNITS and metric != "task.elapsed" and number(value) is not None:
                        rows.append((task,metric,TASK_UNITS[metric],"ollama",float(value)))
                db.executemany("INSERT INTO work_metrics VALUES(?,?,?,?,?)", rows)
                self._prune(db, stamp)
        except Exception:
            # Metrics cannot change the outcome or presence of an existing task.
            pass

    def _observed_energy(self, db, start, end):
        """Integrate adjacent observed power pairs, never bridge a missing probe.

        No new storage or sampling. Only pairs wholly inside the requested
        window, of the same slot/model and source, with both probes successful.
        A long or invalid interval is excluded rather than filled or extrapolated.
        """
        max_gap = 2 * self.interval
        rows = db.execute("""WITH timeline AS (
            SELECT stamp,status,
                LAG(stamp) OVER (ORDER BY stamp) AS prior_stamp,
                LAG(status) OVER (ORDER BY stamp) AS prior_status
            FROM probes WHERE stamp>=? AND stamp<=?
        ), pairs AS (
            SELECT o.resource,o.label,o.source,o.stamp,
                CASE WHEN p.stamp IS NOT NULL THEN o.stamp-p.stamp END AS seconds,
                CASE WHEN p.stamp IS NOT NULL
                    THEN (o.value+p.value)*0.5*(o.stamp-p.stamp)/3600.0 END AS wh
            FROM timeline t
            JOIN observations o ON o.stamp=t.stamp AND o.metric='gpu.power'
                AND o.unit='W' AND o.value BETWEEN 0 AND 100000
            LEFT JOIN observations p ON p.stamp=t.prior_stamp
                AND p.resource=o.resource AND p.label=o.label AND p.source=o.source
                AND p.metric='gpu.power' AND p.unit='W' AND p.value BETWEEN 0 AND 100000
                AND t.prior_status='ok' AND t.stamp-t.prior_stamp BETWEEN 1 AND ?
            WHERE t.status='ok'
        )
        SELECT resource,label,source,COUNT(*) AS samples,COUNT(seconds) AS intervals,
            COALESCE(SUM(seconds),0) AS observed_seconds,SUM(wh) AS estimated_wh
        FROM pairs GROUP BY resource,label,source ORDER BY resource,source""",
        (start,end,max_gap))
        result=[]
        for row in rows:
            item=dict(row)
            item.update(window_seconds=end-start,
                        coverage_fraction=item["observed_seconds"]/(end-start),
                        max_pair_gap_seconds=max_gap,
                        unit="Wh",method="trapezoid_valid_sample_pairs",
                        scope="whole_gpu_slot_model_not_physical_uuid")
            result.append(item)
        return result

    def query(self, *, start=None, end=None, window_seconds=None, buckets=180, task_limit=80,
              include_series=True):
        """Versioned read-only range query, for both charts and future AI adapters.

        Return real observations summarized by time bucket. Missing buckets are
        absent, never zero-filled; source, unit, first/last timestamps and
        sample count are explicit. No arbitrary SQL or model execution.
        """
        now = int(self.clock())
        if end is None:
            end = now
        if type(end) is not int:
            raise ValueError("监控结束时间无效")
        if window_seconds is not None:
            if start is not None or type(window_seconds) is not int or not 1 <= window_seconds <= RETENTION:
                raise ValueError("监控时间窗口无效")
            start = end - window_seconds
        if start is None:
            start = end - 3600
        if not (type(start) is int and type(end) is int and
                now - RETENTION <= start < end <= now and
                type(buckets) is int and 1 <= buckets <= MAX_BUCKETS and
                type(task_limit) is int and 1 <= task_limit <= 200 and type(include_series) is bool):
            raise ValueError("监控时间范围、点数或任务数量超限")
        step = max(self.interval, (end-start+buckets)//buckets)
        with self.db() as db:
            # A snapshot gives each returned sample consistent source metadata.
            # Do not use the write connection from the collector.
            db.execute("BEGIN")
            latest = db.execute("SELECT stamp,status FROM probes ORDER BY stamp DESC LIMIT 1").fetchone()
            current = []
            if latest:
                current = [dict(r) for r in db.execute(
                    "SELECT * FROM observations WHERE stamp=? ORDER BY resource,metric", (latest["stamp"],))]
            rows = db.execute("""SELECT resource,label,metric,unit,source,
                (stamp-?)/? AS bucket,MIN(stamp) AS first_stamp,MAX(stamp) AS last_stamp,
                AVG(value) AS average,MIN(value) AS minimum,MAX(value) AS maximum,COUNT(*) AS count
                FROM observations WHERE stamp>=? AND stamp<=?
                GROUP BY resource,label,metric,unit,source,bucket
                ORDER BY resource,metric,bucket""", (start,step,start,end)) if include_series else ()
            series = {}
            for row in rows:
                item = dict(row)
                key = tuple(item.pop(field) for field in ("resource","label","metric","unit","source"))
                series.setdefault(key, []).append(item)
            energy = self._observed_energy(db,start,end) if include_series else None
            work = [dict(r) for r in db.execute("""SELECT * FROM work WHERE stamp>=? AND stamp<=?
                 ORDER BY stamp DESC,task DESC LIMIT ?""", (start,end,task_limit+1))]
            more = len(work) > task_limit
            work = work[:task_limit]
            for entry in work:
                entry["metrics"] = [dict(r) for r in db.execute(
                    "SELECT metric,unit,source,value FROM work_metrics WHERE task=? ORDER BY metric", (entry["task"],))]
        return {"schema_version":VERSION,"start":start,"end":end,"step_seconds":step,
                "sample_interval_seconds":self.interval,"retention_seconds":RETENTION,
                "collector":{"state":self.collector_state,"latest":dict(latest) if latest else None,
                             "stale":latest is None or not 0 <= now-latest["stamp"] <= 3*self.interval or self.collector_state == "unavailable"},
                "current":current,
                "series":[dict(zip(("resource","label","metric","unit","source"),key),points=points)
                          for key,points in series.items()] if include_series else None,
                "estimated_gpu_energy":energy,
                "tasks":work,"tasks_truncated":more,
                "task_model_identity":"requested model and pin; review outcome alone completed Studio verification",
                "scope":"whole_device; task timings are separate, not GPU attribution"}


def initialize(instance):
    """A failed optional store does not block the owner's workbench."""
    try:
        meter = Performance(state_database(instance, "performance-v1.sqlite3"))
        meter.start()
        return meter
    except Exception:
        return None


def read(app, **args):
    monitor = getattr(app, "performance", None)
    if monitor is None:
        return {"schema_version": VERSION, "available": False}
    try:
        result = monitor.query(**args)
    except (OSError, sqlite3.Error):
        return {"schema_version": VERSION, "available": False}
    result["available"] = True
    # Current Studio tasks only (not unrelated control-plane/OS processes),
    # projected without prompts, outputs, paths, receipts or project titles.
    try:
        with app.transaction(False) as db:
            active = []
            for row in db.execute("SELECT id,state,spec FROM tasks WHERE state IN ('running','unknown') LIMIT 20"):
                import json
                spec = json.loads(row["spec"])
                active.append({"task":row["id"],"state":row["state"],"model":spec.get("name",""),
                               "pin":spec.get("pin",""),"kind":spec.get("kind"),"lane":spec.get("lane")})
        result["active_tasks"] = active
    except Exception:
        result["active_tasks"] = None
    return result
