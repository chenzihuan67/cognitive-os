"""Recover only an explicitly chosen, current Studio exercise into a new location."""
from collections.abc import Callable
from dataclasses import dataclass
import secrets
import sqlite3

from cognitive_os.vault_candidate import put
from media_lab.portable import digest, encoded, read, require
from mini_center.workspace import marker_lease
from . import move
from .project import Project, _Store, _gate, _plan_gate, _seal, head
from .sample_console import _confirm
from .teaching import _units
from .study_console import (
    SCOPE, _FILES, _binding, _document_binding, _files, _marker_stamp,
    _read_receipt, _root,
)


def _fingerprint(root):
    # Small generated exercises only. Never read the old catalog, or open
    # SQLite files as ordinary files while this process holds SQLite locks on them.
    return tuple(digest(read(root / name)) for name in _FILES)


@dataclass(frozen=True)
class _Pending:
    handle: str
    count: int
    grants: int
    colors: bool
    activate: Callable[[], None]


def _prepare(ref):
    with ref.verified() as (_, original):
        doc, kind, colors = original.doc, original.kind, original.colors
        key = secrets.token_hex(16)
        target = _root(key)
        require(target.parent == original.backup.parent)
        target.mkdir(mode=0o700)
        require(target.stat().st_dev == original.files[-1][0], "same volume required")
        folder = target / "study"
        staged = _Store.create(folder, restore=original.backup, expected=ref.revision, _pending=True)
        require(staged.identity == doc["library"])
        # The owner can save the final handle before either authority changes.
        # Neither the copy nor the caller supplies the new gate identity.
        origin, install = _plan_gate(doc, {}, successor=True)
        require(origin != original.gate.origin)
        binding = _document_binding((origin, True), doc, kind)
        files = _files(target)
        record = ["study-v1", key, kind, files, binding]
        if colors:
            # Keep the design and expected profile, never the derived vectors.
            record[0] = "study-color-v1"
            record.extend([list(colors.keys), *colors.anchor])
        marker = encoded(record)
        put(target / "synthetic.marker", marker)
        stamp = _marker_stamp(target)
        checksum = digest(marker)
        handle = "L" + key + "." + checksum
        fingerprint = _fingerprint(target)
        grants = sum(1 for _, _, u in _units(doc, SCOPE)
                     if u["history"] and u["history"][-1]["teach"])

    def activate():
        # No SQLite transaction or marker lease spans the human decision.
        with marker_lease(target, checksum):
            def unchanged():
                require(_marker_stamp(target) == stamp and _files(target) == files)

            unchanged()
            require(_fingerprint(target) == fingerprint)
            with ref.verified() as (db, checked):
                require(checked == original)
                unchanged()
                move._attach(db, staged)
                move._fill(db, checked.doc, {})
                install(db)
                move._switch(db, ref.revision, from_guard=True)
                # Failure to open an old catalog is not evidence of retirement.
                for alias, active in (("main", 0), ("successor", 1)):
                    rows = db.execute(f"SELECT id,head,active FROM {alias}.authority LIMIT 2")
                    require(rows.fetchall() == [(1, ref.revision, active)])
                require(_gate(db, standalone=True) == original.gate)
                require(db.execute("SELECT * FROM successor.retention LIMIT 2").fetchall()
                        == [(1, _seal(doc, {}, origin), origin)])
                unchanged()
            require(head(folder) == ref.revision)
            owner = Project(folder, ref.revision)
            require(_binding(owner, kind) == binding)
            require(owner.teaching_grants(SCOPE)["total"] == grants)
            unchanged()

    return _Pending(handle, len(doc["items"]), grants, bool(colors), activate)


_ERRORS = (OSError, sqlite3.Error, ValueError, RecursionError, OverflowError)


def rebuild(ask, show):
    ref = _read_receipt(ask, show)
    if ref is None:
        return
    show(f"第 {ref.version} 版 · {ref.slot} 号。请先退出其他练习窗口。将读取指定副本和原授权库，"
         "在全新临时目录明文重建素材与校对历史。原主库不打开。SQLite 可能回滚授权库的未完成事务。"
         "本步不切换。中断或取消会保留已写文件。只想检查请取消后选 VERIFY。")
    issued = set()
    if not _confirm(ask, "PREPARE " + ref.slot, issued):
        show("已取消，未读取副本或准备新目录。")
        return
    try:
        pending = _prepare(ref)
    except _ERRORS + (KeyboardInterrupt, EOFError):
        show("未完成准备，未执行切换。请保留原练习、副本、日志和可能已写入的文件。")
        return
    show(f"已准备 · {pending.count} 份素材 · 本版有效教学 {pending.grants} 条。"
         "不增加许可，不恢复已撤销的教学。")
    if pending.colors:
        show("保留色卡标注。派生索引不随副本迁移，重开后可在 D 选 INDEX 另行确认补建。")
    show("请先单独保存以下新编号。确认切换后只有新位置可继续，原学习编号及原副本核对码失效。"
         "若中断，先用新编号 OPEN 和原码 VERIFY 核实。不能确定时保留现场，不重复切换。")
    show("待切换重开号 " + pending.handle)
    try:
        if not _confirm(ask, "SWITCH " + ref.slot, issued):
            show("已取消切换。新位置未激活，保留已写入的明文文件。")
            return
        pending.activate()
    except _ERRORS + (KeyboardInterrupt, EOFError):
        show("切换结果未确认。请保留两端和日志，用新编号 OPEN 和原码 VERIFY 核实。"
             "未自动重试，不能确定时请勿继续写入。")
        return
    show(f"已切换并核实第 {ref.version} 版。原目录及副本仍保留，主菜单选 OPEN 继续。")
    show("学习重开号 " + pending.handle)


def color_index(view, colors, current, ask, show, issued):
    """Resume only the fixed local six-card recipe. Never revive a retired cache."""
    from . import indexes
    from .lookup_trial import Tint
    from .study_console import _REDS

    ident, expected = colors.anchor

    def inspect():
        current()
        snapshot = indexes.inspect(view, expected_retirement=0)
        require(snapshot["units"] == len(_REDS) and set(snapshot["profiles"]) <= {ident})
        entry = snapshot["profiles"].get(ident)
        if entry:
            require(entry["dimension"] == Tint.dimension and entry["status"] in ("ready", "partial"))
            if entry["status"] == "ready":
                require(entry["digest"] == expected)
        return entry

    try:
        prior = inspect()
        if prior and prior["status"] == "ready":
            show("色卡索引已与原练习一致。未解码或重建。")
            return
        missing = prior["missing"] if prior else len(_REDS)
        show(f"缺少 {missing} 张色卡索引。确认后只解码缺项对应的合成图片，"
             "逐张保存红蓝均值，最后与原练习索引核对。不会更改标注或授权。")
        if not _confirm(ask, "INDEX", issued):
            show("已取消补建，未读取图片。")
            return
        require(inspect() == prior)
        result = indexes.build(view, Tint(), limit=missing, cancel=lambda: False, expected_retirement=0)
        require(result["stop"] == "complete" and result["profile"] == ident)
        final = inspect()
        require(final and final["status"] == "ready")
    except ImportError:
        show("需已有 Pillow 和 NumPy，未安装组件。")
        return
    except _ERRORS + (RuntimeError,):
        show("色卡索引未通过核对。保留已保存记录，未自动重试。")
        return
    show(f"已补建 {result['encoded']} 张，六张索引与原练习一致。回到 V 另行选择比对。")
