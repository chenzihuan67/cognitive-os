"""Read-only local receipt review. Never dispatch, renew, age or authorize jobs."""
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
import time

from cognitive_os.studio_tools import require
from . import delivery, jobs, proposal, snapshots, workspace

_LABELS = {
    "saved": "已保存，仍为当前版",
    "history": "已保存，已有后续版本",
    "queued": "待办，核对时仍在有效期内",
    "timed_out": "仍登记为待办，已超过期限",
    "clock": "时间早于登记，不能确认执行资格",
    "base": "仍登记为待办，项目版本已变化",
    "modules": "仍登记为待办，平台模块已变化",
    "conflict": "本单仍在有效期内，但同一变更另有无法核实的回执。保留原单，不要重发或执行",
    "cancelled": "已取消",
    "expired": "已过期",
    "stale": "已失效",
}


def _plan(raw):
    """Use stored values only as selectors of bounded, built-in choices."""
    require(len(raw) <= 4096, "方案过长")
    raw_plan = json.loads(raw)
    require(type(raw_plan) is dict and set(raw_plan) == {"current", "proposed", "targets"},
            "无法确认已登记方案")
    current, target = raw_plan["current"], raw_plan["proposed"]
    require(type(current) is list and type(target) is list and len(current) == len(target) == 3,
            "方案字段不完整")
    require(type(current[0]) is int and 0 <= current[0] < 128 and current[1:] != target[1:],
            "原版无效")
    rebuilt = proposal.preview(current, *target[1:])
    require(jobs._encode(rebuilt) == raw, "双端方案与已登记变更不一致")
    return rebuilt


def _history(db, project, scope, key, current):
    """Check the registered state without inferring a lease or permission to act."""
    fields, stamp, state = jobs._record(db, project, key)
    _, _, created, raw, generation = fields
    require(stamp == jobs._receipt(fields, state) and generation.startswith(scope),
            "状态或归属未核实")
    require(0 <= created < 253402300200, "时间无效")
    plan = _plan(raw)
    base, version = plan["current"], plan["proposed"]
    require(base[0] <= current[0], "原版不在当前历史")
    if state == "saved":
        saved = snapshots.read_version(db, project, version[0])
        jobs.verify_saved(db, project, key, scope, saved)
        require(saved == version and saved[0] <= current[0], "保存版本不符")
        if saved != current:
            state = "history"
    else:
        before = snapshots.DEFAULT if not base[0] else snapshots.read_version(db, project, base[0])
        require(base == before, "原版已变化")
    return dict(job=key, state=state, created=created, plan=plan), fields


def _inspect(db, desk, project, scope, key, current):
    record, fields = _history(db, project, scope, key, current)
    if record["state"] == "queued":
        raw, generation = fields[3:]
        if current != record["plan"]["current"]:
            record["state"] = "base"
        elif generation != scope + jobs._generation(desk, db):
            record["state"] = "modules"
        else:
            try:
                jobs._check_change(db, project, raw, scope, generation, running=key)
            except jobs.UnverifiedChange:
                record["state"] = "conflict"
    return record


def _page(db, project, query):
    page = query == "" or re.fullmatch(r"[1-9][0-9]{0,5}", query)
    require(page or re.fullmatch("[0-9a-f]{32}", query), "页码或任务号无效")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recipe_jobs'").fetchone():
        return []
    # Keep malformed IDs out of terminal output and keep other valid rows visible.
    sql = """SELECT CASE WHEN typeof(id)='text' AND length(CAST(id AS BLOB))=32
             AND id NOT GLOB '*[^0-9a-f]*' THEN id END FROM recipe_jobs WHERE project=?"""
    if page:
        rows = db.execute(sql + " ORDER BY rowid DESC LIMIT 11 OFFSET ?",
                          (project, (int(query or "1") - 1) * 10))
    else:
        rows = db.execute(sql + " AND id=? LIMIT 1", (project, query))
    return [row[0] for row in rows]


def read(desk, project, slot, query=""):
    """One leased project and one consistent snapshot, including both platforms."""
    epoch = desk.app.selection_epoch
    with delivery._selected(desk, project, slot) as (db, scope):
        db.execute("PRAGMA query_only=ON")
        current = snapshots.current(db, project)
        keys = _page(db, project, query)
        rows = []
        for key in keys[:10]:
            if type(key) is not str or not re.fullmatch("[0-9a-f]{32}", key):
                rows.append(dict(state="unknown"))
                continue
            try:
                rows.append(_inspect(db, desk, project, scope, key, current))
            except (ValueError, RecursionError, sqlite3.DataError):
                rows.append(dict(job=key, state="unknown"))
        now = time.time()
        for row in rows:
            if row["state"] in ("queued", "conflict"):
                if now < row["created"]:
                    row["state"] = "clock"
                elif now >= row["created"] + 600:
                    row["state"] = "timed_out"
        require(jobs._scope(desk) == scope and desk.app.selection_epoch is epoch, "工作区已变化")
    return current, rows, len(keys) > 10


def _utc(seconds):
    instant = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    return instant.strftime("%Y-%m-%d %H:%M:%S UTC")


def review(desk, project, slot, query, show):
    current, rows, more = read(desk, project, slot, query)
    lines = [f"项目 {slot} · 只读核单 · 当前 {workspace.label(current)}"]
    if not rows:
        lines.append("本次没有匹配的任务，不能据此认定未执行。")
    detail = len(query) == 32
    for row in rows:
        key, state = row.get("job", "编号不可核实"), row["state"]
        if state == "unknown":
            lines.append(f"{key} · 证据不足，请保留原记录，不要重发或执行。")
            continue
        plan = row["plan"]
        lines.append(f"{key} · {_LABELS[state]} · 登记于 {_utc(row['created'])}")
        lines.append(f"  {workspace.label(plan['current'])} → {workspace.label(plan['proposed'])}")
        if state in ("queued", "timed_out", "clock", "base", "modules", "conflict"):
            lines.append("  原执行截止 " + _utc(row["created"] + 600))
        if state == "timed_out":
            lines.append("  只读核单保留原记录。用 T 核对所在页可登记到期。")
        if detail:
            for platform, change in plan["targets"].items():
                lines.append("  " + workspace.NAMES[platform] + " · " + "、".join(change["changed"]))
                lines.append("  " + change["before"] + " → " + change["after"])
    if more:
        lines.append(f"还有更早记录，输入 I {int(query or '1') + 1} 继续。")
    if rows:
        if not detail:
            lines.append("I 加完整任务号可核对微信和抖音的文件差异与摘要。")
        lines.append("核单不执行、续期或变更退出交接。保存仅指静态配方，未核对导出或编译。")
    show("\n".join(lines))
