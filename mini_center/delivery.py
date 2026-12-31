"""Owner-only static review of the last console export per synthetic slot and target."""
from contextlib import contextmanager
import os
import re
import stat
import time

from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain
from . import jobs, snapshots, workspace
from .templates import TARGETS, bundle


TABLE = """CREATE TABLE IF NOT EXISTS mini_delivery(
 project TEXT NOT NULL, target TEXT NOT NULL, revision INTEGER NOT NULL,
 nonce TEXT NOT NULL, digest TEXT NOT NULL, identity TEXT NOT NULL,
 stamp TEXT NOT NULL, PRIMARY KEY(project,target))"""


def filename(slot, target, revision, nonce):
    require(slot in ("1", "2") and target in TARGETS and type(revision) is int and revision >= 0
            and type(nonce) is str and re.fullmatch("[0-9a-f]{12}", nonce), "无效交付记录")
    return f"p{slot}-{target}-v{revision}-{nonce}.zip"


def _fingerprint(info):
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_ino
            and not getattr(info, "st_file_attributes", 0) & 0x400, "工程文件不可核实")
    return jobs._digest(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _selected(desk, project, slot, *, reserve_project=False):
    app = desk.app
    require(type(app) is workspace.Rehearsal and app._mini_desk is desk, "仅限合成工作区")
    with desk.lock, app.transaction(reserve_project) as studio, desk.packs.transaction() as db:
        scope = jobs._scope(desk)
        require(scope and slot in ("1", "2") and app.selection == (slot, project)
                and len(app._delivery_slots) == 2 and app._delivery_slots[int(slot)-1] == project,
                "请选择原合成项目")
        desk.open_project(studio, project)
        yield db, scope


def _seal(scope, project, slot, target, *fields):
    return jobs._digest("console-export/1", scope, project, slot, target, *fields)


def begin(desk, project, slot, target, revision, nonce, digest):
    """Supersede prior success even if publication is interrupted."""
    with _selected(desk, project, slot) as (db, scope):
        db.execute(TABLE)
        fields = revision, nonce, digest, ""
        stamp = _seal(scope, project, slot, target, *fields)
        db.execute("""INSERT INTO mini_delivery VALUES(?,?,?,?,?,?,?)
                 ON CONFLICT(project,target) DO UPDATE SET revision=excluded.revision,
                 nonce=excluded.nonce,digest=excluded.digest,identity='',stamp=excluded.stamp""",
                   (project, target, *fields, stamp))
        return stamp


def finish(desk, project, slot, target, attempt, staged, data):
    with _selected(desk, project, slot) as (db, scope):
        row = db.execute("""SELECT revision,nonce,digest FROM mini_delivery
                            WHERE project=? AND target=? AND stamp=? AND identity=''""",
                         (project, target, attempt)).fetchone()
        require(row and attempt == _seal(scope, project, slot, target, *row, ""), "交付已变化")
        path = desk.app.root / filename(slot, target, row[0], row[1])
    # A successful rename/link alone cannot vouch for the final bytes.
    info = plain(path).lstat()
    require(os.path.samestat(info, staged), "工程文件已变化")
    identity = _fingerprint(info)
    _check_file(path, identity, data)
    with _selected(desk, project, slot) as (db, current_scope):
        require(current_scope == scope and _fingerprint(plain(path).lstat()) == identity, "工程文件已变化")
        stamp = _seal(scope, project, slot, target, *row, identity)
        require(db.execute("""UPDATE mini_delivery SET identity=?,stamp=?
                             WHERE project=? AND target=? AND stamp=? AND identity=''
                             AND revision=? AND nonce=? AND digest=?""",
                           (identity, stamp, project, target, attempt, *row)).rowcount == 1, "交付已变化")


def _record(db, scope, project, slot, target, revision):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mini_delivery'").fetchone()
    row = db.execute("""SELECT revision,nonce,digest,identity,stamp FROM mini_delivery
                        WHERE project=? AND target=?""", (project, target)).fetchone() if exists else None
    if not row:
        return "无登记"
    rev, nonce, digest, identity, stamp = row
    if (not all(type(x) is str for x in row[1:]) or type(rev) is not int
            or stamp != _seal(scope, project, slot, target, *row[:-1])):
        return "记录异常"
    if not identity:
        return "交付未确认"
    if rev != revision:
        return f"历史版本 v{rev}"
    return filename(slot, target, rev, nonce), digest, identity


def _snapshot(desk, project, slot, job):
    with _selected(desk, project, slot) as (db, scope):
        version = snapshots.current(db, project)
        if job is not None:
            jobs.verify_saved(db, project, job, scope, version)
        records = {target: _record(db, scope, project, slot, target, version[0]) for target in TARGETS}
        return desk.app.selection_epoch, scope, version, records


def _check_file(path, identity, expected):
    """Reject replacements before reading. Never open a path supplied by the caller."""
    def same(info):
        require(_fingerprint(info) == identity and info.st_size == len(expected), "文件身份已变")

    before = plain(path).lstat()
    same(before)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
        opened = os.fstat(stream.fileno())
        # On Windows lstat may report creation time in ctime, while fstat
        # reports the NTFS change time. Keep the persisted path stamp intact.
        if os.name == "nt":
            require(os.path.samestat(before, opened) and before.st_size == opened.st_size
                    and before.st_mtime_ns == opened.st_mtime_ns
                    and before.st_birthtime_ns == opened.st_birthtime_ns, "文件身份已变")
        else:
            same(opened)
        handle_id = _fingerprint(opened)
        require(stream.read(len(expected) + 1) == expected, "内容不符")
        require(_fingerprint(os.fstat(stream.fileno())) == handle_id, "文件身份已变")
    same(plain(path).lstat())


def review(desk, project, slot, job, ask, show):
    """Only read the selected slot's exact current exports, once, after preview."""
    def snapshot():
        return _snapshot(desk, project, slot, job)

    before = snapshot()
    _, _, (rev, template, color), records = before
    show(f"项目 {slot} · v{rev} · 最近登记的控制台导出" + (" · 已核对保存任务" if job else ""))
    candidates = {}
    for target, record in records.items():
        if isinstance(record, tuple):
            candidates[target] = record
        show(workspace.NAMES[target] + " · " + (record[0] if isinstance(record, tuple) else record))
    if not candidates:
        show("没有可核对的当前版文件。未读取工程，未经官方编译。")
        return
    deadline = time.monotonic() + 120
    if ask("输入 CHECK 只读核对上列当前版 ZIP，不解压到磁盘、不执行或编译，其他取消 > ") != "CHECK":
        show("已取消，未读取工程")
        return

    def fresh():
        require(snapshot() == before and time.monotonic() < deadline, "复核范围已变化或到期")

    checked = {}
    for target, (name, digest, identity) in candidates.items():
        fresh()
        try:
            expected = bundle(target, template, color)
            require(snapshots.validate(expected, target, template, color) == digest, "摘要不符")
            path = desk.app.root / name
            _check_file(path, identity, expected)
            checked[target] = (path, identity)
        except (OSError, ValueError):
            pass
    # Recheck both files after the last database read, before displaying either.
    fresh()
    for target, (path, identity) in list(checked.items()):
        try:
            require(_fingerprint(plain(path).lstat()) == identity, "文件已变化")
        except (OSError, ValueError):
            checked.pop(target)
    lines = []
    for target, (_, digest, _) in candidates.items():
        result = "静态一致 · " + digest if target in checked else "文件未核实，请保留原件"
        lines.append(workspace.NAMES[target] + " · " + result)
    lines.append(f"当前版静态复核 · v{rev} · {len(checked)}/2 端一致 · 未经官方编译")
    show("\n".join(lines))
