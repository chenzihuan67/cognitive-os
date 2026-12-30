"""Offline, owner-queued synthetic recipe edits. No discovery, shell or network."""
from hashlib import sha256
import json
import re
import secrets
import time

from cognitive_os.studio_tools import require
from . import snapshots, workspace

TABLE = """CREATE TABLE IF NOT EXISTS recipe_jobs(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, created INTEGER NOT NULL,
 plan TEXT NOT NULL, generation TEXT NOT NULL, stamp TEXT NOT NULL,
 state TEXT NOT NULL)"""


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _digest(*args):
    return sha256(_encode(args).encode()).hexdigest()


def _receipt(fields, state):
    """Detect an inconsistent transition, including a cancelled job reset to queued."""
    return "r2:" + _digest("recipe-job-state/2", *fields, state)


def _generation(desk, db):
    rows = []
    for target in workspace.TARGETS:
        row = desk.packs.row(db, target)
        state = desk.packs._status(target, row)
        require(state != "invalid", "模块异常")
        if row is None:
            row = db.execute("SELECT generation FROM mini_absence WHERE target=?", (target,)).fetchone()
            require(row and type(row[0]) is str and re.fullmatch("[0-9a-f]{32}", row[0]), "模块记录缺失")
        rows.append([target, state, row[0]])
    return _encode(rows)


def _scope(desk):
    """Bind to the leased workspace, without recording paths or handles."""
    app = desk.app
    if not app._job_scope:
        return None
    checksum, files = app._job_scope
    if files != workspace._identity(app.root):
        return None
    return _digest("mini-queue-v2", checksum) + ":"


class PendingChange(ValueError):
    """An existing job must never be silently adopted by another J action."""


class UnverifiedChange(ValueError):
    """A matching record cannot rule out an earlier attempt."""


def _check_change(db, project, raw, scope, generation, *, running=None):
    """Check this exact reviewed plan in the caller's transaction.

    Do not filter on an unverified state or module generation. At registration
    and immediately before saving, the reviewed base is still current, so a
    receipt claiming that this same next revision was saved is inconsistent.
    """
    pending = False
    rows = db.execute("""SELECT id,created,plan,generation,stamp,state FROM recipe_jobs WHERE project=?
                       AND CAST(plan AS BLOB)=CAST(? AS BLOB)""", (project, raw))
    for key, *row in rows:
        if running is not None and key == running:
            continue
        try:
            require(type(key) is str and re.fullmatch("[0-9a-f]{32}", key), "任务编号不符")
            fields, stamp, state = _checked_row(project, key, row)
            # Pre-workspace queues recorded just the module tuple. They
            # cannot run here even with a matching module generation. Only
            # the original unbound format may give way to a fresh review.
            if (state == "queued" and fields[4] == generation[len(scope):]
                    and stamp == _digest(*fields)):
                continue
            require(fields[3] == raw and fields[4].startswith(scope)
                    and 0 <= fields[2] < 253402300200 and stamp == _receipt(fields, state)
                    and state != "saved", "无法确认原变更状态")
        except ValueError as error:
            raise UnverifiedChange("存在无法核实的同一变更") from error
        if fields[4] == generation and state == "queued":
            pending = True
    if pending and running is None:
        raise PendingChange("同一变更已有待办")


def register(desk, project, reviewed, *, prevent_repeat=False):
    """Trusted terminal only. Queue exactly the reviewed base and target."""
    require(type(desk.app) is workspace.Rehearsal, "仅限合成工作区")
    expected, old, tone = reviewed["current"]
    _, template, color = reviewed["proposed"]
    require((old, tone) != (template, color) and expected < 128, "无变化或版本超限")
    with desk.lock, desk.app.transaction() as studio, desk.packs.transaction() as db:
        desk.open_project(studio, project)
        desk._check_review(db, project, expected, template, color, reviewed)
        scope = _scope(desk)
        require(scope, "需要重开原合成工作区")
        db.execute(TABLE)
        raw, generation = _encode(reviewed), scope + _generation(desk, db)
        if prevent_repeat:
            _check_change(db, project, raw, scope, generation)
        key = secrets.token_hex(16)
        fields = (key, project, int(time.time()), raw, generation)
        stamp = _receipt(fields, "queued")
        db.execute("INSERT INTO recipe_jobs VALUES(?,?,?,?,?,?, 'queued')",
                   (*fields, stamp))
        require(_record(db, project, key) == (fields, stamp, "queued"), "登记结果未核实")
        return key


def _record(db, project, key):
    require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recipe_jobs'").fetchone(),
            "未登记任务")
    row = db.execute("SELECT created,plan,generation,stamp,state FROM recipe_jobs WHERE id=? AND project=?",
                     (key, project)).fetchone()
    require(row, "找不到指定任务")
    return _checked_row(project, key, row)


def _checked_row(project, key, row):
    created, raw, generation, stamp, state = row
    fields = key, project, created, raw, generation
    require(type(created) is int and type(raw) is str and type(generation) is str and
            state in ("queued", "cancelled", "expired", "stale", "saved"), "任务字段不完整")
    # Old jobs can still be queried. Only r2 binds the completion state.
    require(stamp == _receipt(fields, state) or stamp == _digest(*fields), "任务记录不完整")
    return fields, stamp, state


def _saved_change(db, project, raw, saved):
    """Rebuild the exact recorded change, even for a non-current revision."""
    revision = saved[0]
    require(type(revision) is int and revision > 0, "保存版本无效")
    previous = snapshots.DEFAULT if revision == 1 else snapshots.read_version(db, project, revision - 1)
    change = snapshots.compare(previous, saved)
    require(raw == _encode(change), "回执与保存的变更不符")
    return {k: v["after"] for k, v in change["targets"].items()}


def verify_saved(db, project, key, scope, current):
    """Read only. In particular, never age a queued job during export review."""
    require(re.fullmatch("[a-f0-9]{32}", key) and scope, "无效任务")
    fields, stamp, state = _record(db, project, key)
    require(state == "saved" and stamp == _receipt(fields, state)
            and fields[4].startswith(scope), "无法确认原工作区的保存回执")
    _saved_change(db, project, fields[3], current)
    return stamp


def _saved_result(db, project, key, raw, version):
    saved = snapshots.read_version(db, project, version)
    hashes = _saved_change(db, project, raw, saved)
    return dict(job=key, state="saved", revision=version, sha256=hashes,
                current=snapshots.current(db, project)[0] == version)


def _finish(db, fields, stamp, state):
    key, project = fields[:2]
    updated = _receipt(fields, state)
    require(db.execute("""
        UPDATE recipe_jobs SET state=?,stamp=?
        WHERE id=? AND project=? AND state='queued' AND stamp=?
    """, (state, updated, key, project, stamp)).rowcount == 1, "任务状态变化")
    require(_record(db, project, key) == (fields, updated, state), "未核实任务状态")


def process(desk, project, key, action):
    require(type(desk.app) is workspace.Rehearsal and action in ("run", "status", "cancel")
            and re.fullmatch("[a-f0-9]{32}", key), "无效任务")
    with desk.lock, desk.app.transaction() as studio, desk.packs.transaction() as db:
        desk.open_project(studio, project)
        fields, stamp, state = _record(db, project, key)
        _, _, created, raw, generation = fields
        plan = json.loads(raw)
        version, template, color = plan["proposed"]
        if state == "saved":
            return _saved_result(db, project, key, raw, version)
        if state == "queued":
            # A legacy digest can match a cancelled job reset to queued.
            # Do not upgrade its authority, or dirty a copied archive.
            scope = _scope(desk)
            if not scope or not generation.startswith(scope) or stamp != _receipt(fields, state):
                return dict(job=key, state="stale")
            if action == "cancel":
                state = "cancelled"
            elif not created <= time.time() < created + 600:
                state = "expired"
            else:
                # Preflight for the host, then revalidate in the worker's own
                # transaction. A successful status never authorizes a save.
                db.execute("SAVEPOINT attempt")
                try:
                    current = snapshots.current(db, project)
                    verified = snapshots.compare(current, (version, template, color))
                    require(version == current[0] + 1 and _encode(verified) == raw
                            and generation == scope + _generation(desk, db), "旧任务")
                    if action == "run":
                        _check_change(db, project, raw, scope, generation, running=key)
                    if not created <= time.time() < created + 600:
                        state = "expired"
                    elif action == "run":
                        snapshots.save(db, project, current[0], template, color)
                        state = "saved"
                except UnverifiedChange:
                    # Preserve the original queued record. An unknown outcome
                    # must not become a verified stale receipt or authorize retry.
                    raise
                except ValueError:
                    db.execute("ROLLBACK TO attempt")
                    state = "stale"
                if state == "saved":
                    # Keep the provisional receipt and recipe inside the same
                    # savepoint until both readbacks finish within the grant.
                    _finish(db, fields, stamp, state)
                    result = _saved_result(db, project, key, raw, version)
                    require(result["current"], "新保存版本已变化")
                    if created <= time.time() < created + 600:
                        db.execute("RELEASE attempt")
                        return result
                    db.execute("ROLLBACK TO attempt")
                    state = "expired"
                db.execute("RELEASE attempt")
            if state != "queued" and not (action == "status" and state == "stale"):
                _finish(db, fields, stamp, state)
        return dict(job=key, state=state)


def request(raw, *, preflight=False):
    """One bounded stdin request. No registration, payload editing or export."""
    def unique(items):
        fields = dict(items)
        require(len(fields) == len(items), "重复字段")
        return fields

    require(len(raw) <= 512, "请求过大")
    obj = json.loads(raw, object_pairs_hook=unique)
    require(type(obj) is dict and set(obj) == {"workspace", "slot", "job", "action"}
            and all(type(v) is str for v in obj.values()) and obj["slot"] in ("1", "2")
            and obj["action"] in ("status", "run", "cancel")
            and re.fullmatch("[a-f0-9]{32}", obj["job"]), "请求格式错误")
    with workspace.reopen(obj["workspace"]) as (desk, slots):
        project = slots[int(obj["slot"]) - 1]
        if preflight:
            require(obj["action"] == "status", "交接前仅能核对")
        result = process(desk, project, obj["job"], obj["action"])
        if preflight and result["state"] == "queued":
            # The host has one explicit id and no interactive selection.
            # Recheck it under the same lease without opening a menu page.
            from .job_review import _inspect

            with desk.lock, desk.packs.transaction() as db:
                db.execute("PRAGMA query_only=ON")
                scope = _scope(desk)
                require(scope, "未核实交接范围")
                row = _inspect(db, desk, project, scope, obj["job"], snapshots.current(db, project))
                require(row["state"] == "queued" and row["created"] <= time.time() < row["created"] + 600,
                        "无法核实交接前状态")
        return result


def recent(desk, project, *, page=1):
    """Local menu recovery if interrupted immediately after registration."""
    require(type(page) is int and 1 <= page <= 999999, "任务页码无效")
    with desk.packs.transaction() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='recipe_jobs'").fetchone():
            return []
        keys = [row[0] for row in db.execute(
            "SELECT id FROM recipe_jobs WHERE project=? ORDER BY rowid DESC LIMIT 10 OFFSET ?",
            (project, (page - 1) * 10))]
    results = []
    for key in keys:
        if type(key) is not str or not re.fullmatch("[a-f0-9]{32}", key):
            results.append(dict(state="unknown"))
            continue
        try:
            results.append(process(desk, project, key, "status"))
        except ValueError:
            # One damaged receipt must neither hide its neighbors nor invite a retry.
            results.append(dict(job=key, state="unknown"))
    return results
