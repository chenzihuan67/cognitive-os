"""Prepare or recheck synthetic compiler inputs. Never launch a tool."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
import stat
import time
from typing import NamedTuple

from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain, syncdir
from . import delivery, jobs, snapshots, workspace
from .bindings import PLATFORMS
from .templates import bundle


TABLE = """CREATE TABLE IF NOT EXISTS mini_inputs(
 source TEXT PRIMARY KEY, proof TEXT NOT NULL, stamp TEXT NOT NULL)"""


class MissingInput(ValueError):
    """Only fixed owner-facing hints, never file names or raw store values."""


def _binding(desk, db, scope, project, slot, target):
    row = desk.packs.row(db, target)
    status = desk.packs._status(target, row)
    if status == "absent":
        raise MissingInput("模块未安装，可用 M 查看该端安装选项")
    if status == "disabled":
        raise MissingInput("模块已停用，可用 M 查看该端启用选项")
    require(status == "enabled", "平台模块不可用")
    version = snapshots.current(db, project)
    record = delivery._record(db, scope, project, slot, target, version[0])
    if record == "无登记":
        raise MissingInput("未登记控制台导出，请用 V 核对已有记录")
    if record == "交付未确认":
        raise MissingInput("交付未确认，请保留原件，用 V 核对，不要重发")
    if type(record) is str and record.startswith("历史版本 v"):
        raise MissingInput("导出仍是旧版本，请用 V 核对修订号")
    require(type(record) is tuple, "需要已核实的当前版控制台导出")
    source = jobs._digest("compiler-input/1", scope, project, slot, target, version, record)
    return desk.app.selection_epoch, version, record, source, row[0]


def _proof(db, source, generation):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mini_inputs'").fetchone():
        return None
    row = db.execute("SELECT proof,stamp FROM mini_inputs WHERE source=?", (source,)).fetchone()
    if not row:
        return None
    proof, stamp = row
    require(type(proof) is str and stamp == jobs._digest(source, generation, proof),
            "输入登记或模块代次不符")
    return proof


def _directory(path):
    info = plain(path).lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_ino, "目录不可核实")
    return info.st_dev, info.st_ino


def _layout(root, files):
    """Names are fixed by checked_sources, never supplied by a ZIP on disk."""
    expected = {root: {"pages"}, root / "pages": {"home"}, root / "pages/home": set()}
    for name in files:
        path = root / name
        expected[path.parent].add(path.name)
    return expected


def _write(layout, root, files, live):
    made = {}
    ids = {}
    for path in layout:
        live()
        if path != root:
            require(_directory(path.parent) == made[path.parent], "目录已变化")
        path.mkdir(mode=0o700)
        made[path] = _directory(path)
        syncdir(path.parent)
    for name, data in files.items():
        live()
        path = root / name
        require(_directory(path.parent) == made[path.parent], "目录已变化")
        with path.open("xb") as stream:
            require(stream.write(data) == len(data), "工程写入未完成")
            stream.flush()
            os.fsync(stream.fileno())
            created = os.fstat(stream.fileno())
        # Windows can update write timestamps on close. Check identity and
        # capture the stable metadata only once the exclusive writer is gone.
        closed = plain(path).lstat()
        require(os.path.samestat(created, closed), "写入后工程文件被替换")
        ids[name] = delivery._fingerprint(closed)
    for path in reversed(layout):
        syncdir(path)
    return made, ids


def _identity(layout, root, files):
    dirs = {p: _directory(p) for p in layout}
    ids = {name: delivery._fingerprint(plain(root / name).lstat()) for name in files}
    return dirs, ids


def _complete(layout, root, files, expected, live):
    require(_identity(layout, root, files) == expected, "工程文件已变化")
    for path, names in layout.items():
        live()
        require(set(os.listdir(plain(path))) == names, "工程文件集不符")
    require(_identity(layout, root, files) == expected, "复核期间工程已变化")


def _verify(layout, root, files, written, prior, live):
    before = _identity(layout, root, files)
    proof = jobs._digest("compiler-tree/1", list(before[0].values()), before[1])
    require(before == written if written else proof == prior, "工程文件已变化")
    _complete(layout, root, files, before, live)
    for name, data in files.items():
        live()
        delivery._check_file(root / name, before[1][name], data)
    return proof, before


def _contents(target, version, digest):
    _, template, color = version
    data = bundle(target, template, color)
    require(sha256(data).hexdigest() == digest, "导出摘要不符")
    return data, snapshots.checked_sources(data, target, template, color)


def prepare(desk, project, slot, target, ask, show):
    """An export is evidence only. Preparing its directory needs a separate choice."""
    require(target in PLATFORMS, "请选择平台")

    def selected():
        return delivery._selected(desk, project, slot)

    def binding(db, scope):
        return _binding(desk, db, scope, project, slot, target)

    with selected() as (db, scope):
        preview = binding(db, scope)
        _, version, (name, digest, file_id), source, generation = preview
        prior = _proof(db, source, generation)
    root = desk.app.root / (name[:-4] + ".source")
    archive = desk.app.root / name
    _, markup, style = PLATFORMS[target]
    show(f"项目 {slot} · {workspace.NAMES[target]} · v{version[0]} · {markup} / {style} · {name}")
    if prior == "":
        show("上次准备中断或结果未确认，保留原件。未补写、未编译。")
        return
    creating = prior is None
    word = "PREPARE" if creating else "CHECK"
    detail = "另建一个七文件工程目录" if creating else "只读复核已登记的工程目录"
    show(f"{detail} · {root.name}。不启动开发者工具、不执行、未编译。")
    deadline = time.monotonic() + 120
    if ask(f"输入 {word} 确认本次操作，其他取消 > ") != word:
        show("已取消，未读取导出文件。")
        return

    def live():
        require(time.monotonic() < deadline and desk.app.selection_epoch is preview[0],
                "本次选择过期或已变化")

    def fresh(db, scope, expected):
        live()
        require(binding(db, scope) == preview and _proof(db, source, generation) == expected,
                "输入依据已变化")
        live()

    with selected() as (db, scope):
        fresh(db, scope, prior)
        data, files = _contents(target, version, digest)
        live()
        delivery._check_file(archive, file_id, data)
        live()
        if creating:
            # Durable reservation before creating even the first directory.
            db.execute(TABLE)
            db.execute("INSERT INTO mini_inputs VALUES(?, '', ?)",
                       (source, jobs._digest(source, generation, "")))
            fresh(db, scope, "")

    with selected() as (db, scope):
        fresh(db, scope, "" if creating else prior)
        layout = _layout(root, files)
        require(delivery._fingerprint(plain(archive).lstat()) == file_id, "导出已变化")
        written = _write(layout, root, files, live) if creating else None
        proof, identity = _verify(layout, root, files, written, prior, live)
        if creating:
            require(db.execute("""UPDATE mini_inputs SET proof=?,stamp=?
                                  WHERE source=? AND proof='' AND stamp=?""",
                               (proof, jobs._digest(source, generation, proof), source,
                                jobs._digest(source, generation, ""))).rowcount == 1, "登记已变化")
        fresh(db, scope, proof)
        _complete(layout, root, files, identity, live)
        require(delivery._fingerprint(plain(archive).lstat()) == file_id, "导出已变化")
        require(jobs._scope(desk) == scope, "原工作区已变化")
        live()
    show(f"{workspace.NAMES[target]} · v{version[0]} · 七个输入文件一致 · {root} · 未经官方编译")


@dataclass(frozen=True)
class _Input:
    name: str
    digest: str
    file_id: str
    source: str
    generation: str
    proof: str

    @property
    def directory(self):
        return self.name[:-4] + ".source"


class _VerifiedTree(NamedTuple):
    layout: dict
    root: os.PathLike
    files: dict
    identity: tuple


class UnverifiedInput(ValueError):
    """Only a fixed platform name may be shown to the owner."""


@contextmanager
def _checking(target, live):
    try:
        yield
    except (ValueError, OSError) as exc:
        live()  # A changed selection is not a defect in either platform's files.
        raise UnverifiedInput(workspace.NAMES[target]) from exc


def _pair(desk, db, scope, project, slot, job):
    """No export or directory reads here. Missing inputs cannot grant creation."""
    db.execute("PRAGMA query_only=ON")
    epoch = desk.app.selection_epoch
    version = snapshots.current(db, project)
    stamp = jobs.verify_saved(db, project, job, scope, version) if job is not None else None
    require(set(PLATFORMS) == {"wechat", "douyin"}, "平台约定不完整")
    inputs = {}
    for target in PLATFORMS:
        try:
            selected, saved, record, source, generation = _binding(
                desk, db, scope, project, slot, target)
            require(selected is epoch and saved == version, "选择已变化")
            proof = _proof(db, source, generation)
        except MissingInput as exc:
            inputs[target] = str(exc)
            continue
        except ValueError:
            inputs[target] = "无法确认当前版导出、平台模块或输入登记，请核对 V 和 M"
            continue
        if proof is None:
            inputs[target] = "最新导出未准备工程目录，可用 P 选择该端"
        elif not proof:
            inputs[target] = "上次准备中断或未确认，请保留原件"
        else:
            inputs[target] = _Input(*record, source, generation, proof)
    return epoch, scope, version, stamp, inputs


def _common(target, files):
    """Compare the shared app and page, allowing only native syntax differences."""
    prefix, markup, style = PLATFORMS[target]
    page = "pages/home/index."
    return (files["app.js"], files["app.json"], files[page + "js"], files[page + "json"],
            files[page + style], files[page + markup].replace(
                b" " + prefix.encode() + b":", b" LOOP:"))


def review_pair(desk, project, slot, job, ask, show):
    """Check both inputs as one revision. No export grant or compiler authority."""
    with delivery._selected(desk, project, slot) as (db, scope):
        preview = _pair(desk, db, scope, project, slot, job)
    epoch, _, version, _, inputs = preview
    heading = f"项目 {slot} · {workspace.label(version)}" + (f" · 保存任务 {job}" if job else "")
    show(heading)
    for target, item in inputs.items():
        detail = item.name + " 和 " + item.directory if isinstance(item, _Input) else item
        show(workspace.NAMES[target] + " · " + detail)
    if not all(isinstance(item, _Input) for item in inputs.values()):
        show("双端输入不齐，未读取工程，未编译。")
        return
    deadline = time.monotonic() + 120
    if ask("输入 CHECK 只读核对两份 ZIP 和工程目录，不启动工具或编译，其他取消 > ") != "CHECK":
        show("已取消，未读取工程。")
        return

    def live():
        require(desk.app.selection_epoch is epoch and time.monotonic() < deadline, "请重新核对选择")

    def fresh(db, scope):
        live()
        require(_pair(desk, db, scope, project, slot, job) == preview
                and jobs._scope(desk) == scope, "双端输入依据变化")
        live()

    checked = {}
    with delivery._selected(desk, project, slot) as (db, scope):
        fresh(db, scope)
        for target, item in inputs.items():
            with _checking(target, live):
                data, files = _contents(target, version, item.digest)
                live()
                delivery._check_file(desk.app.root / item.name, item.file_id, data)
                root = desk.app.root / item.directory
                layout = _layout(root, files)
                _, identity = _verify(layout, root, files, None, item.proof, live)
                checked[target] = _VerifiedTree(layout, root, files, identity)
        # Reading the second tree may take time. Never combine an old pass
        # for the first platform with a new one for the second.
        require(_common("wechat", checked["wechat"].files) == _common("douyin", checked["douyin"].files),
                "双端页面与逻辑不一致")
        fresh(db, scope)
        for target, item in inputs.items():
            with _checking(target, live):
                _complete(*checked[target], live)
                require(delivery._fingerprint(plain(desk.app.root / item.name).lstat()) == item.file_id,
                        "导出已变化")
        require(jobs._scope(desk) == scope, "原工作区已变化")
        live()
    live()
    lines = [heading + " · 双端编译输入一致 · 未经官方编译"]
    for target, item in inputs.items():
        label = f"{target}/{version[1]}/{version[2]}"
        lines.append(f"{workspace.NAMES[target]} · 七文件工程与 ZIP 一致 · {item.digest} · {label}")
    if version[1] == "catalog":
        actions = "仅看有货应只剩便签本，再点全部商品应恢复两件"
    else:
        times = "10:00、14:00" + ("、18:00" if version[1] == "booking3" else "")
        actions = f"逐个核对 {times}，未选不能预约，成功后不能改选或重复提交，重置后可重选"
    lines.append("待核对的页面行为 · " + actions + "。本次只查文件，未运行页面。")
    show("\n".join(lines))
