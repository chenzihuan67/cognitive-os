"""Offline synthetic rehearsal. Only explicitly created synthetic workspaces, no discovery."""
import argparse
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import tempfile

from init_instance import initialize
from cognitive_os.studio import Studio
from cognitive_os.studio_tools import require
from cognitive_os.vault_candidate import plain
from . import TARGETS, attach
from .templates import TEMPLATES, bundle

NAMES = {"wechat": "微信", "douyin": "抖音"}
TONES = {"jade": "青绿", "blue": "蓝色"}
FILES = ("instance.toml", ".cognitive-os/studio.sqlite3", ".cognitive-os/mini-packs-v1.sqlite3")


class Rehearsal(Studio):
    """The local page sees only the slot currently selected at the console."""
    _mini_demo = True
    _selection = None
    selection_epoch = None
    _job_scope = None

    @property
    def selection(self):
        return self._selection

    @selection.setter
    def selection(self, value):
        # Serialize even a switch away and back with the final save.
        with self._mini_desk.lock:
            self._selection = value
            self.selection_epoch = object()

    def snapshot(self):
        chosen = self.selection
        projects = []
        if chosen:
            slot, ident = chosen
            with self.transaction(False) as db:
                if db.execute("SELECT 1 FROM projects WHERE id=? AND closed=0", (ident,)).fetchone():
                    projects.append(dict(id=ident, title="合成项目 " + slot, closed=0))
        return dict(projects=projects, tasks=[], events=[], mini_slot=chosen[0] if projects else "")


def _root(key):
    require(re.fullmatch("[0-9a-f]{32}", key), "无效的演练编号")
    return plain(Path(tempfile.gettempdir())) / ("studio-synthetic-" + key)


def _identity(root):
    result = []
    for name in FILES:
        path = plain(root / name)
        stat = path.stat()
        require(path.is_file() and stat.st_nlink == 1, "演练文件不可用")
        result.append([stat.st_dev, stat.st_ino])
    return result


def _private_root():
    require(os.name != "nt" or sys.version_info >= (3, 13), "Windows 独立目录需要 Python 3.13+")


def create(targets=tuple(TARGETS)):
    _private_root()
    require(len(set(targets)) == len(targets) and set(targets) <= TARGETS.keys(),
            "请选择有效平台")
    key = secrets.token_hex(16)
    root = _root(key)
    root.mkdir(mode=0o700)
    config = initialize(root)
    app = Studio(config)
    desk = attach(app, config)
    for target in targets:
        desk.packs.change("install", target)
    slots = [app.project("合成项目 " + str(n)) for n in (1, 2)]
    record = json.dumps(["mini-rehearsal-v1", key, _identity(root), slots]).encode()
    with (root / "synthetic.marker").open("xb") as out:
        out.write(record)
    return key + "." + hashlib.sha256(record).hexdigest()


@contextmanager
def reopen(handle):
    _private_root()
    key, checksum = handle.split(".")
    require(re.fullmatch("[0-9a-f]{64}", checksum), "无效的演练编号")
    root = plain(_root(key))
    info = root.stat()
    require(root.is_dir(), "需要独立目录")
    if os.name != "nt":
        require(info.st_uid == os.getuid() and not info.st_mode & 0o077, "需要独立目录")
    marker = plain(root / "synthetic.marker")
    require(marker.is_file() and marker.stat().st_nlink == 1 and marker.stat().st_size <= 1024, "标记异常")
    with marker.open("r+b" if os.name == "nt" else "rb", buffering=0) as stream:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = stream.read(1025)
        require(hashlib.sha256(record).hexdigest() == checksum, "请核对演练编号")
        kind, identity, files, slots = json.loads(record)
        require(kind == "mini-rehearsal-v1" and identity == key and files == _identity(root), "仅限原合成实例")
        config = root / FILES[0]
        minimal = b"schema_version = 1\n"
        require(config.stat().st_size == len(minimal) and config.read_bytes() == minimal, "配置已变化")
        # Refuse missing tables before constructors can recreate them.
        for name, tables in zip(FILES[1:], ({"projects", "events", "tasks"},
                                            {"packs", "mini_heads", "mini_versions"})):
            with closing(sqlite3.connect((root / name).as_uri() + "?mode=ro", uri=True)) as db:
                require(tables <= {r[0] for r in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}, "合成工作区不完整")
        app = Rehearsal(config)
        desk = attach(app, config)
        with app.transaction(False) as db:
            actual = [r[0] for r in db.execute("SELECT id FROM projects WHERE closed=0 ORDER BY rowid")]
            require(actual == slots and not db.execute("SELECT 1 FROM tasks LIMIT 1").fetchone(), "演练项目异常")
        # Queue authority lasts only for this verified marker lease. A cold
        # copy includes the record, but cannot reproduce the file identities.
        if all(ino for _, ino in files):
            app._job_scope = (checksum, files)
        try:
            yield desk, slots
        finally:
            with desk.lock:
                app._job_scope = None
            app.selection = None
            for project in slots:
                for target in TARGETS:
                    desk.revoke(project, target)


def label(version):
    revision, template, color = version
    return f"v{revision} · {TEMPLATES[template]} · {TONES[color]}"


def show_change(preview, slot, show):
    current, proposed = preview["current"], preview["proposed"]
    show(f"项目 {slot} · {label(current)} → {label(proposed)}")
    for target, delta in preview["targets"].items():
        show(NAMES[target] + " · " + "、".join(delta["changed"]))
        show(delta["before"] + " → " + delta["after"])


def edit(desk, project, slot, ask, show, restore=False, queue=False, approved=None):
    current = desk.version(project)
    expected = current[0]
    if restore:
        for version in desk.history(project):
            if version[1] and version[0] < expected:
                show(label(version))
        source = int(ask("恢复哪个历史版本（数字） > "))
        preview = desk.preview(project, expected, revision=source)
    else:
        template = {"1": "booking", "2": "catalog", "3": "booking3"}[ask("1 预约 / 2 商品目录 / 3 三时段预约 > ")]
        color = {"1": "jade", "2": "blue"}[ask("1 青绿 / 2 蓝色 > ")]
        preview = desk.preview(project, expected, template, color)
    proposed = preview["proposed"]
    if current[1:] == proposed[1:]:
        show("内容相同，未写入")
        return
    show_change(preview, slot, show)
    if queue:
        from .jobs import register, process
        show("仅允许后台追加这一版，10 分钟内有效。退出后仅原工作区有效，冷备副本不继承，不授权导出。")
        auto = approved is not None and len(approved) < 8
        hint = "AUTO 正常退出后交给宿主一次 / " if auto else ""
        choice = ask(hint + "RUN 登记并执行 / QUEUE 仅登记 / 其他取消 > ")
        if choice in ("RUN", "QUEUE") or (auto and choice == "AUTO"):
            key = register(desk, project, preview)
            show("任务号 " + key)
            if choice == "AUTO":
                approved.append((slot, key))
                show("已交接，正常退出控制台后执行。退出前可用 X 取消。")
            if choice == "RUN":
                show("执行回执 " + json.dumps(process(desk, project, key, "run")))
        return
    if ask("输入 SAVE 追加版本，其他输入取消 > ") != "SAVE":
        show("未保存")
        return
    if restore:
        result = desk.restore(project, expected, source, reviewed=preview)
    else:
        result = desk.save(project, expected, *proposed[1:], reviewed=preview)
    show("已保存 " + label(result) + "，需逐端重新授权")


def grant(desk, project, slot, target, ask, show):
    preview = desk.grant_preview(project, target)
    version = preview[-1]
    show(f"项目 {slot} · {NAMES[target]} · {label(version)} · 仅原生源码 ZIP 一次，120 秒有效")
    if ask("输入 ALLOW 授权，其他输入取消 > ") == "ALLOW":
        desk.allow(project, target, 120, expected=version[0], preview=preview)
        show("已授权")
    else:
        show("未新增授权")


def export(desk, project, slot, target, *, receipts=None):
    offers = desk.offers(desk.app.snapshot()["projects"])
    offer = next((o for o in offers if o["project"] == project and o["target"] == target), None)
    require(offer, "无有效授权")
    with desk.stage_local(offer) as (result, publish):
        data = base64.b64decode(result["data"], validate=True)
        require(hashlib.sha256(data).hexdigest() == result["sha256"] == offer["sha256"], "摘要不符")
        name = f"p{slot}-{target}-v{offer['revision']}-{secrets.token_hex(6)}.zip"
        path = plain(desk.app.path.parent.parent) / name
        _deliver(path, data, publish)
    # Use the actual delivered revision, never the possibly newer project head.
    if receipts is not None:
        receipts[project, target] = (int(offer["revision"]), result["sha256"])
    return path


def report(desk, project, receipts, show):
    version = desk.version(project)
    count = 0
    for target in TARGETS:
        receipt = receipts.get((project, target))
        if not receipt:
            show(NAMES[target] + " · 本次控制台无交付记录")
            continue
        rev, digest = receipt
        matches = rev == version[0] and digest == hashlib.sha256(bundle(target, *version[1:])).hexdigest()
        count += int(matches)
        status = "与当前版本一致" if matches else "与当前版本不一致"
        show(f"{NAMES[target]} · v{rev} · {status} · {digest}")
    show(f"本次控制台交付 · v{version[0]} · {count}/2 端一致 · 未经官方编译")


def _deliver(path, data, publish):
    """Only link a fully written and verified file. Never replace another export."""
    if os.name == "nt":
        # Windows rename refuses to replace an existing file. Close before
        # publication and never retry a grant after an uncertain outcome.
        _publish_closed(path, data, publish)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mini-", suffix=".part") as out:
        require(out.write(data) == len(data), "工程未写完")
        out.flush()
        os.fsync(out.fileno())
        out.seek(0)
        require(out.read(len(data) + 1) == data, "工程回读不符")
        publish(lambda: os.link(out.name, path))
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _publish_closed(path, data, publish):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mini-", suffix=".part",
                                     delete=False) as out:
        require(out.write(data) == len(data), "工程未写完")
        out.flush()
        os.fsync(out.fileno())
        out.seek(0)
        require(out.read(len(data) + 1) == data, "工程回读不符")
    # Keep a failed .part for inspection, never claim it as a delivery.
    publish(lambda: os.rename(out.name, path))


def manage(desk, ask, show):
    states = {"enabled": "已启用", "disabled": "已停用", "invalid": "包异常", "absent": "未安装"}
    show(" · ".join(NAMES[t] + states[status] for t, status in desk.packs.status().items()))
    target = {"1": "wechat", "2": "douyin"}[ask("1 微信 / 2 抖音 > ")]
    actions = {"I": ("install", "安装"), "U": ("uninstall", "卸载"),
               "E": ("enable", "启用"), "D": ("disable", "停用")}
    action, title = actions[ask("I 安装 / U 卸载 / E 启用 / D 停用 > ")]
    preview = desk.packs.preview_change(action, target)
    show(f"{title}{NAMES[target]} · 影响该工作区两个项目，本端旧邀请失效，保留版本与已导出文件")
    if ask("输入 APPLY 确认，其他输入取消 > ") != "APPLY":
        show("未修改模块")
        return
    desk.packs.change(action, target, reviewed=preview)
    show("已" + title + NAMES[target])


def run(desk, slots, ask=input, show=print, *, approved=None):
    receipts = {}
    while True:
        choice = ask("选择合成项目 1 / 2，回车退出 > ")
        if not choice:
            return
        if choice not in ("1", "2"):
            continue
        project = slots[int(choice)-1]
        desk.app.selection = choice, project
        try:
            while True:
                show("项目 " + choice + " · " + label(desk.version(project)))
                action = ask("E 编辑 / B 离线建议 / J 任务 / T 近十项 / W 执行 / X 取消任务 / R 恢复 / A 授权 / C 撤回 / D 导出 / S 记录 / M 模块 / 回车切换并撤权 > ")
                if not action:
                    break
                try:
                    if action == "B":
                        try:
                            from .advice import review
                        except ImportError:
                            show("当前核心缺少兼容的离线建议组件。可继续 E 编辑或 J 任务。")
                            continue
                        review(desk, project, choice, ask, show)
                    elif action == "S":
                        report(desk, project, receipts, show)
                    elif action == "M":
                        manage(desk, ask, show)
                    elif action == "T":
                        from .jobs import recent
                        show(json.dumps(recent(desk, project)))
                    elif action in ("X", "W"):
                        from .jobs import process
                        verb = "cancel" if action == "X" else "run"
                        show(json.dumps(process(desk, project, ask("任务号 > "), verb)))
                    elif action in ("E", "R", "J"):
                        edit(desk, project, choice, ask, show, action == "R", action == "J", approved)
                    elif action in ("A", "C", "D"):
                        target = {"1": "wechat", "2": "douyin"}[ask("1 微信 / 2 抖音 > ")]
                        if action == "A":
                            grant(desk, project, choice, target, ask, show)
                        elif action == "C":
                            desk.revoke(project, target)
                            show("已撤回 " + NAMES[target])
                        else:
                            show("已导出 " + str(export(desk, project, choice, target, receipts=receipts)))
                except (KeyError, ValueError):
                    show("输入、版本或授权不可用，请重新核对")
                except OSError:
                    show("操作未确认，请核对已有文件和模块状态。不会自动重试。")
        finally:
            for target in TARGETS:
                desk.revoke(project, target)
            desk.app.selection = None


def main():
    parser = argparse.ArgumentParser(description="临时合成工作区，不启动服务")
    parser.add_argument("workspace", help="new 或本工具生成的完整演练编号")
    parser.add_argument("--only", choices=tuple(TARGETS), help="新建时只安装指定平台")
    args = parser.parse_args()
    arg = args.workspace
    if args.only and arg != "new":
        parser.error("--only 仅可用于 new")
    try:
        targets = (args.only,) if args.only else tuple(TARGETS)
        handle = create(targets) if arg == "new" else arg
        with reopen(handle) as (desk, slots):
            print("临时合成工作区，重开号", handle)
            run(desk, slots)
    except (EOFError, KeyboardInterrupt):
        print("已停止")
    except (ValueError, OSError, sqlite3.Error):
        parser.exit(1, "工作区不可用或已打开，没有自动重试。\n")


if __name__ == "__main__":
    main()
