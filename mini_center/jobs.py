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


def register(desk, project, reviewed):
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
        key = secrets.token_hex(16)
        fields = (key, project, int(time.time()), _encode(reviewed), scope + _generation(desk, db))
        db.execute("INSERT INTO recipe_jobs VALUES(?,?,?,?,?,?, 'queued')", (*fields, _digest(*fields)))
        return key


def process(desk, project, key, action):
    require(type(desk.app) is workspace.Rehearsal and action in ("run", "status", "cancel")
            and re.fullmatch("[a-f0-9]{32}", key), "无效任务")
    with desk.lock, desk.app.transaction() as studio, desk.packs.transaction() as db:
        desk.open_project(studio, project)
        require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recipe_jobs'").fetchone(),
                "未登记任务")
        row = db.execute("SELECT created,plan,generation,stamp,state FROM recipe_jobs WHERE id=? AND project=?",
                         (key, project)).fetchone()
        require(row, "找不到指定任务")
        created, raw, generation, stamp, state = row
        require(stamp == _digest(key, project, created, raw, generation), "任务记录不完整")
        plan = json.loads(raw)
        version, template, color = plan["proposed"]
        if state == "queued":
            # Unbound legacy plans and copied queues are history only.
            # Do not dirty a verified archive even on a direct run request.
            scope = _scope(desk)
            if not scope or not generation.startswith(scope):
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
                    if not created <= time.time() < created + 600:
                        state = "expired"
                    elif action == "run":
                        snapshots.save(db, project, current[0], template, color)
                        if created <= time.time() < created + 600:
                            state = "saved"
                        else:
                            db.execute("ROLLBACK TO attempt")
                            state = "expired"
                except ValueError:
                    db.execute("ROLLBACK TO attempt")
                    state = "stale"
                db.execute("RELEASE attempt")
            if state != "queued" and not (action == "status" and state == "stale"):
                db.execute("UPDATE recipe_jobs SET state=? WHERE id=?", (state, key))
        result = dict(job=key, state=state)
        if state == "saved":
            require(snapshots.read_version(db, project, version) == (version, template, color),
                    "原版本与回执不符")
            result.update(revision=version, current=snapshots.current(db, project)[0] == version,
                          sha256={k: v["after"] for k, v in plan["targets"].items()})
        return result


def request(raw):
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
        return process(desk, slots[int(obj["slot"]) - 1], obj["job"], obj["action"])


def recent(desk, project):
    """Local menu recovery if interrupted immediately after registration."""
    with desk.packs.transaction() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='recipe_jobs'").fetchone():
            return []
        keys = [row[0] for row in db.execute(
            "SELECT id FROM recipe_jobs WHERE project=? ORDER BY rowid DESC LIMIT 10", (project,))]
    return [process(desk, project, key, "status") for key in keys]
