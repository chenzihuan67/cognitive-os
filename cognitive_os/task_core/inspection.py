"""Mode selection and read-only projections for trusted local owner entry points."""
from contextlib import closing, contextmanager
from functools import lru_cache
from hashlib import sha256
import json
import os
import sqlite3

from ..private_state import state_database
from . import Core, RESOURCES, digest, identifier, integer, initialize_schema

LEGACY = ("jobs.sqlite3", "studio.sqlite3", "remote-access.sqlite3")
CORE = "tasks.sqlite3"
ACTIVE = ("admitted", "running", "unknown", "cancel_requested")
STATES = ACTIVE + ("waiting_authorization", "waiting_resource", "queued", "failed",
                   "cancelled", "review", "accepted")


class PageStamp:
    """Stream the existing JSON page binding, preserving old snapshot bytes.

    The row sequence is either the next array member or a flat continuation
    of the prefix. Prefixes and suffixes contain scalar fields only.
    """

    def __init__(self, *prefix, flat=False):
        self._nested = not flat
        self._rows = []
        self._hash = sha256(json.dumps(prefix).encode()[:-1])
        self._separator = b", " if prefix else b""
        if self._nested:
            self._hash.update(self._separator + b"[")
            self._separator = b""

    def add(self, row):
        self._rows.append(row)
        if len(self._rows) >= 64:
            self._flush()

    def _flush(self):
        if self._rows:
            self._hash.update(self._separator)
            self._hash.update(json.dumps(self._rows, sort_keys=True).encode()[1:-1])
            self._rows.clear()
            self._separator = b", "

    def finish(self, *suffix):
        self._flush()
        if self._nested:
            self._hash.update(b"]")
            self._separator = b", "
        self._rows.extend(suffix)
        self._flush()
        self._hash.update(b"]")
        return self._hash.hexdigest()


class MixedAuthority(ValueError):
    def __init__(self):
        super().__init__("统一内核实例不能使用旧任务入口。")


def require_prior_acceptance(db, task, before_seq):
    """Require a reviewed source before the task-level decision."""
    # Core._artifact checks the receipt within an attempt. Task-level
    # decision events have no attempt, so their relative order needs a check.
    if not db.execute("""SELECT 1 FROM events e JOIN tasks t ON t.id=e.task
                         WHERE e.task=? AND e.attempt=t.current_attempt
                         AND e.kind='accepted' AND e.seq<? AND t.state='accepted'""",
                      (task, before_seq)).fetchone():
        raise ValueError("decision requires prior source acceptance")


def present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("unsafe task database")
    return True


def check_mode(path):
    if path.name == CORE:
        if any(present(path.with_name(name)) for name in LEGACY):
            raise MixedAuthority()
    elif present(path.with_name(CORE)):
        raise MixedAuthority()


@contextmanager
def selecting(path):
    """Serialize first database creation. The OS drops the lock on process loss."""
    if os.name == "nt":
        import msvcrt
        lock = path.with_name("task-init.lock")
        present(lock)
        with lock.open("a+b") as stream:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            check_mode(path)
            yield
    else:
        import fcntl
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            check_mode(path)
            yield
        finally:
            os.close(fd)


def reopen_legacy(path, *, timeout, initializing=False):
    """Existing adapters never create a second ledger after an instance switch."""
    if path.name not in LEGACY:
        raise ValueError("unexpected legacy database")
    check_mode(path)
    if not present(path):
        if initializing:
            return sqlite3.connect(path, timeout=timeout)
        raise ValueError("legacy database unavailable")
    from ..vault_candidate import plain
    plain(path)
    return sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=timeout)


def existing(instance):
    path = state_database(instance, CORE)
    if not present(path):
        return None
    check_mode(path)
    return path


def schema(db):
    return sorted(tuple(row) for row in db.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"))


@lru_cache(maxsize=1)
def expected_schema():
    with closing(sqlite3.connect(":memory:")) as db:
        initialize_schema(db, "reference", 1)
        return schema(db)


def verify(db):
    if db.execute("PRAGMA user_version").fetchone()[0] != 3 or schema(db) != expected_schema():
        raise ValueError("unsupported task core schema")
    owners = db.execute("SELECT owner,slots FROM authority LIMIT 2").fetchall()
    if len(owners) != 1:
        raise ValueError("invalid authority")
    identifier(owners[0][0])
    integer(owners[0][1], 1, 64)
    return tuple(owners[0])


@contextmanager
def readonly(path):
    if not present(path):
        raise ValueError("missing authority")
    check_mode(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        verify(db)
        db.row_factory = sqlite3.Row
        yield db


def workflow_enabled(path, owner, flow, project, goal, *, db=None):
    if path is None:
        return False
    root = path.parent.parent
    if root.name.casefold() in ("data", "unverified"):
        return False
    if db is None:
        with readonly(path) as conn:
            return workflow_enabled(path, owner, flow, project, goal, db=conn)
    return bool(db.execute("""SELECT 1 FROM authority, workflows WHERE owner=? AND id=?
            AND project=? AND goal_ref=? AND graph_version=1 AND state='open'""",
                               (owner, flow, project, goal)).fetchone())


def jobs(path, *, details=False, installs_only=False):
    """Expose states exactly. Unknown is not failed, and review is not success."""
    with readonly(path) as db:
        return _jobs(db, details=details, installs_only=installs_only)


def _jobs(db, *, details, installs_only):
    return list(_iter_jobs(db, details=details, installs_only=installs_only))


def _iter_jobs(db, *, details, installs_only, workflow_index=None):
    rows = db.execute("""SELECT t.id,w.project,t.state,t.revoked,t.spec,t.fingerprint,t.workflow,w.goal_ref,
        t.current_attempt,t.revision FROM tasks t LEFT JOIN workflows w ON t.workflow=w.id
        ORDER BY t.rowid""")
    for row in rows:
        if (row["state"] not in STATES or not row["project"] or not isinstance(row["spec"], str)
                or digest(row["spec"].encode()) != row["fingerprint"]):
            raise ValueError("invalid task record")
        if row["state"] in ("accepted", "review"):
            Core._artifact(db, row["id"], row)
        item = {key: row[key] for key in ("id", "project", "state", "revoked",
                                            "current_attempt", "revision")}
        if details or installs_only:
            from . import installation
            spec = json.loads(row["spec"])
            capability = spec["capability"]
            if workflow_index is not None:
                # Core.submit only permits earlier tasks in the same workflow.
                # Keep the streaming CLI/MCP page independent of this full owner view.
                parent = spec.get("parent")
                links = list(dict.fromkeys([*spec.get("dependencies", []), *([parent] if parent else [])]))
                if any(workflow_index.get(ref) != row["workflow"] for ref in links):
                    raise ValueError("unverified prerequisite")
                if links:
                    item["prerequisites"] = [{"task": ref, "parent": ref == parent} for ref in links]
                workflow_index[row["id"]] = row["workflow"]
            if capability == installation.CAPABILITY:
                observed = installation.status(db, row)
                if installs_only:
                    yield observed
                    continue
                item["installation"] = observed
            elif installs_only:
                continue
            elif capability == "cpu.difference.v1":
                from .cpu import FLOW
                from . import projects
                if row["goal_ref"] == projects.GOAL:
                    projects.check(db, row["project"])
                    item["owner_project"] = row["project"]
                    item["cpu_difference"] = True
                elif row["workflow"] == FLOW:
                    item["cpu_difference"] = True
        yield item


def jobs_page(path, *, installs_only, limit, after=None, last=None):
    """Validate the full ledger, retaining only this page and two cursor anchors."""
    integer(limit, 1, 100)
    if (after is None) != (last is None):
        raise ValueError("incomplete listing cursor")
    page = []
    count = 0
    started = after is None
    ended = more = False
    boundary = None
    with readonly(path) as db:
        for item in _iter_jobs(db, details=not installs_only, installs_only=installs_only):
            if ended:
                continue
            count += 1
            boundary = item["id"]
            if not started:
                if boundary == last:
                    raise ValueError("listing range unavailable")
                started = boundary == after
                continue
            if len(page) < limit:
                page.append(item)
            else:
                more = True
            ended = boundary == last
    if last is not None and not ended:
        raise ValueError("listing range unavailable")
    return page, count, boundary if more else None


def unresolved(path):
    """Verify execution state including local parser receipts, without reading task payloads."""
    with readonly(path) as db:
        return unresolved_snapshot(path, db)


def update_unresolved(path):
    """Update checks must not inspect engine identities, sessions or input hashes."""
    with readonly(path) as db:
        return unresolved_snapshot(path, db, metadata_only=True)


def cleanup_marker(db):
    """Metadata-only projection in the same transaction as the cleanup events."""
    rows = db.execute("SELECT task,id FROM attempts WHERE error='ollama_cleanup_pending' LIMIT 2").fetchall()
    if len(rows) > 1:
        raise ValueError("overlapping cleanups")
    return tuple(rows[0]) if rows else None


def cleanup_pending(db, *, outcomes=None):
    """Replay named Ollama cleanup requests without reading files or contacting the engine."""
    active = None
    seen = set()
    for task, attempt, kind, receipt, node, pin, ended, origin, seq in db.execute(
            """SELECT e.task,e.attempt,e.kind,e.receipt_ref,a.node,a.pin,a.ended,a.task,e.seq
               FROM events e LEFT JOIN attempts a ON a.id=e.attempt
               WHERE e.kind GLOB 'ollama_cleanup_*' ORDER BY e.seq"""):
        if (node != "local-ollama-installer" or origin != task or ended is None
                or receipt != pin):
            raise ValueError("unbound cleanup record")
        if kind == "ollama_cleanup_requested":
            if active or attempt in seen:
                raise ValueError("repeated cleanup request")
            if not db.execute("""SELECT 1 FROM events WHERE task=? AND attempt=?
                                 AND kind IN ('failed','cancelled') AND seq<?""",
                              (task, attempt, seq)).fetchone():
                raise ValueError("cleanup requires a prior terminal decision")
            active = (task, attempt)
            seen.add(attempt)
            if outcomes is not None:
                outcomes.setdefault(task, []).append(dict(attempt=attempt, outcome="pending"))
        elif kind in ("ollama_cleanup_absent", "ollama_cleanup_retained") and active == (task, attempt):
            if outcomes is not None:
                outcomes[task][-1]["outcome"] = kind.removeprefix("ollama_cleanup_")
            active = None
        else:
            raise ValueError("inconsistent cleanup result")
    if active != cleanup_marker(db):
        raise ValueError("inconsistent cleanup marker")
    return active


def valid_heartbeat(started, heartbeat, ended):
    return (type(started) is int and type(heartbeat) is int and 0 < started <= heartbeat
            and (ended is None or type(ended) is int and heartbeat <= ended))


def unresolved_snapshot(path, db, *, metadata_only=False):
    """Share the caller's read transaction with package projections."""
    pending = cleanup_marker(db) if metadata_only else cleanup_pending(db)
    if pending:
        return True
    for state, in db.execute("SELECT DISTINCT state FROM tasks"):
        if state not in STATES:
            raise ValueError("unknown task state")
        if state in ACTIVE:
            return True
    # Metadata only. Both current and older partial clearances leave
    # the extracted output alongside the abstract until the final unlink.
    from . import document_domain as docs
    for task, attempt in db.execute(
            "SELECT id,current_attempt FROM tasks WHERE workflow=?", (docs.FLOW,)):
        hold = docs._obj_path(path, "clearance-holds", task)
        if hold.exists() or hold.is_symlink():
            return True
        marker = docs._obj_path(path, "abstracts", task)
        if marker.is_symlink():
            return True
        if marker.exists():
            if not attempt or not marker.is_file():
                return True
            output = docs._obj_path(path, "outputs", attempt)
            if output.exists() or output.is_symlink():
                return True
    # Redundant checks are intentional: a damaged task projection must not
    # permit restart over a live worker or a lease missing a stop record.
    if db.execute("SELECT 1 FROM leases WHERE released IS NULL LIMIT 1").fetchone():
        return True
    if db.execute("SELECT 1 FROM attempts WHERE ended IS NULL LIMIT 1").fetchone():
        return True
    if db.execute("""SELECT 1 FROM attempts a LEFT JOIN stops s ON s.attempt=a.id
        WHERE s.attempt IS NULL OR s.at!=a.ended OR a.phase NOT IN ('review','failed','cancelled')
        OR s.source NOT IN ('driver_completed','not_sent','owner_verified_stop','parser_rejected')
        OR (s.source='driver_completed') != (a.phase='review')
        OR a.error IS NOT (CASE WHEN a.phase='failed' THEN s.source END)
        OR length(s.evidence_hash)!=64 OR s.evidence_hash GLOB '*[^0-9a-f]*' LIMIT 1""").fetchone():
        raise ValueError("missing stop evidence")
    if db.execute("""SELECT 1 FROM stops s JOIN attempts a ON a.id=s.attempt
            LEFT JOIN tasks t ON t.id=a.task WHERE s.source='parser_rejected'
            AND (t.workflow IS NOT ? OR s.evidence_hash=?) LIMIT 1""", (docs.FLOW, "0"*64)).fetchone():
        raise ValueError("invalid parser exit metadata")
    if not metadata_only:
        for task, attempt, pin, session, ref, node, flow, proof in db.execute("""
                SELECT a.task,a.id,a.pin,a.session_ref,a.input_hash,a.node,t.workflow,s.evidence_hash
                FROM stops s JOIN attempts a ON a.id=s.attempt JOIN tasks t ON t.id=a.task
                WHERE s.source='parser_rejected'"""):
            if (flow != docs.FLOW or node != docs.NODE or not session
                    or proof != docs.rejection_digest(task, attempt, pin, session, ref)):
                raise ValueError("invalid parser exit")
    # Keep the update gate metadata-only. The archive reader checks the
    # exact capability, session and receipt against the full event trail.
    slots = db.execute("SELECT slots FROM authority").fetchone()[0]
    groups = {frozenset(keys) for keys in RESOURCES.values() if keys}
    groups.update(frozenset([f"cpu:{n}"]) for n in range(slots))
    current = None
    keys = set()
    invalid_clock = False
    for attempt, resource, generation, released, ended, started, heartbeat in db.execute("""
            SELECT a.id,l.resource,l.generation,l.released,a.ended,a.started,l.heartbeat FROM attempts a
            LEFT JOIN leases l ON l.attempt=a.id ORDER BY a.rowid"""):
        if current != attempt:
            if current is not None and keys not in groups:
                raise ValueError("incomplete lease group")
            current, keys = attempt, set()
        if (not resource or resource in keys or type(generation) is not int or generation < 1
                or type(ended) is not int or released != ended):
            raise ValueError("inconsistent lease release")
        if not valid_heartbeat(started, heartbeat, ended):
            if metadata_only:
                raise ValueError("inconsistent lease heartbeat")
            # Retain read-only diagnostics while blocking continuation.
            invalid_clock = True
        keys.add(resource)
    if current is not None and keys not in groups:
        raise ValueError("incomplete lease group")
    return invalid_clock


def workbench_summary(path):
    """Read-only T4 unified workbench summary: nodes, pause reasons, unknown metrics, rooms, handoff."""
    from . import telemetry
    with readonly(path) as db:
        summary = _summary(path, db)
    summary["metrics"]["gpu"] = telemetry.gpu_snapshot(path)
    return summary


def workspace_snapshot(path, *, pull_selection=None):
    """All task projections use one read transaction. Device samples are independent."""
    from . import projects, telemetry
    with readonly(path) as db:
        rows = list(_iter_jobs(db, details=True, installs_only=False, workflow_index={}))
        outcomes = {}
        summary = _summary(path, db, cleanup_outcomes=outcomes)
        if pull_selection is not None:
            from .ollama_bridge import pull_selection_snapshot
            try:
                summary["pull_selection"] = pull_selection_snapshot(db, pull_selection)
            except (ValueError, PermissionError, KeyError):
                summary["pull_selection"] = {"unavailable": True}
        for row in rows:
            if row["id"] in outcomes:
                row["installation"]["cleanup_history"] = outcomes[row["id"]]
        enabled = {room["id"] for room in summary["rooms"] if room["enabled"]}
        writes = "cpu_difference" in enabled
        listing = projects.listing_snapshot(db) if writes else []
    summary["metrics"]["gpu"] = telemetry.gpu_snapshot(path)
    return {"tasks": rows, "read_only": not (enabled - {"tasks"}), "cpu_difference": writes,
            "projects": listing, "remote_configurable": False, "workbench": summary}


def _summary(path, db, *, cleanup_outcomes=None):
    from . import cpu, dialogue, document_domain, installation, nodes, telemetry

    def enabled(module):
        return workflow_enabled(path, module.OWNER, module.FLOW, module.PROJECT, module.GOAL, db=db)

    cpu_enabled = enabled(cpu)
    install_enabled = enabled(installation)
    dialogue_enabled = enabled(dialogue)
    documents_enabled = enabled(document_domain)
    slots = db.execute("SELECT slots FROM authority").fetchone()[0]
    budget = nodes.budget_history(db)
    runs = telemetry.recent_runs(db, 10)
    blocked = unresolved_snapshot(path, db)
    rows = db.execute("SELECT id, state FROM tasks ORDER BY rowid").fetchall()
    by_state = {}
    pending_review_ids = []
    unresolved_ids = []
    for row in rows:
        st = row["state"]
        if st not in STATES:
            raise ValueError("unknown task state")
        by_state[st] = by_state.get(st, 0) + 1
        if st == "review":
            pending_review_ids.append(row["id"])
        if st in ACTIVE:
            unresolved_ids.append(row["id"])
    leases = [
        dict(row) for row in db.execute(
            """SELECT l.resource, l.generation, l.attempt, a.task, a.node, a.phase
            FROM leases l JOIN attempts a ON a.id=l.attempt
            WHERE l.released IS NULL ORDER BY l.resource"""
        ).fetchall()
    ]
    pause_reasons = []
    pending = cleanup_pending(db, outcomes=cleanup_outcomes)
    if pending:
        pause_reasons.append("ollama_cleanup")
        unresolved_ids.append(pending[0])
    if blocked:
        pause_reasons.append("unresolved_tasks")
    if by_state.get("waiting_authorization"):
        pause_reasons.append("waiting_authorization")
    if by_state.get("waiting_resource"):
        pause_reasons.append("waiting_resource")
    if pending_review_ids:
        pause_reasons.append("pending_review")
    return {
        "nodes": leases,
        "pause_reasons": pause_reasons,
        "metrics": {
            "host_budget": budget,
            "recent_runs": runs,
            "cost": {"status": "unknown", "budget_unit": "local_attempts"},
        },
        "handoff": {
            "total_tasks": len(rows),
            "by_state": by_state,
            "pending_review_ids": pending_review_ids,
            "unresolved_ids": unresolved_ids,
            "slots": slots,
        },
        "rooms": [
            {"id": "tasks", "label": "任务中心", "enabled": True},
            {"id": "cpu_difference", "label": "固定差值计算", "enabled": cpu_enabled,
             "reason": "" if cpu_enabled else "未启用本机计算工作流"},
            {"id": "model_install", "label": "模型中心", "enabled": install_enabled,
             "reason": "" if install_enabled else "未启用隔离安装工作流"},
            {"id": "dialogue", "label": "对话入口", "enabled": dialogue_enabled,
             "reason": "" if dialogue_enabled else "未启用隔离对话工作流"},
            {"id": "documents", "label": "资料与引用", "enabled": documents_enabled,
             "reason": "" if documents_enabled else "未启用本机资料解析工作流"},
            {"id": "external_agents", "label": "外部代理与算力", "enabled": False, "reason": "待接入真实授权节点"},
            {"id": "multimodal_domains", "label": "视听与学习领域", "enabled": False, "reason": "待独立样本验收后启用"},
        ],
    }
