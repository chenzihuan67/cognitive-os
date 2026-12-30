"""Owner-selected, local study exercises. No project path, registry or service."""
import json
import os
import re
import secrets
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path

from cognitive_os.vault_candidate import put
from media_lab.portable import digest, encoded, path_check, require
from mini_center.workspace import _private_root, marker_lease
from .project import Project, _Gate, create, head
from .sample_console import _confirm, session

SCOPE = "demo"
_FILES = ("study/project.id", "study/catalog.sqlite3", "study.head.sqlite3")
_SOURCES = {"txt": ["txt"], "srt": ["srt"], "av": ["mp4", "srt"], "color": ["png"]}
_REDS = (222, 185, 33, 70, 205, 127)


def _swatches(root):
    """Independent generated rasters. Only the pixels go to the Tint encoder."""
    from PIL import Image

    for i, red in enumerate(_REDS):
        picture = Image.new("RGB", (64, 48), (red, 48, 255 - red))
        # Vary the stripe geometry. The last card is intentionally ambiguous.
        picture.paste((red, 142, 255 - red), (3 * i, i, 16 + 4 * i, 44 - i))
        data = BytesIO()
        picture.save(data, format="PNG")
        path = root / f"swatch-{i}.png"
        put(path, data.getvalue())
        yield [path]


@dataclass(frozen=True)
class _Colors:
    keys: tuple
    anchor: tuple

    def guide(self, show):
        # V sorts random item keys. The order of creation is never a V number.
        order = sorted(self.keys)
        a, b, c, d, clear, close = [order.index(k) + 1 for k in self.keys]
        show(f"色卡设计 · 在 V 中把 {a}、{b} 分别标为红组，把 {c}、{d} 分别标为蓝组。"
             "可自行命名。每次只保存一个标注，不授权教学。")
        show(f"另两张只作目标。在 V 输入 Q {close} 或 Q {clear}。"
             "样例列表会重新编号，四张都标好后输入 1 2 3 4。"
             "K 只查清单，L 须选下列索引并单独确认解码。")
        show("本练习仅比红蓝通道均值，不识别物体。独立来源仅指分别生成的合成图。"
             "若恢复后缺少索引，可在练习菜单 D 选 INDEX 另行确认重建。"
             "练习索引 " + self.anchor[0])


def _clip(root):
    """One second of generated frames and impulses. No caller-supplied input."""
    import numpy as np
    from .impacts_trial import make

    pcm = np.zeros(16000, dtype="<i2")
    pcm[2400], pcm[13600] = 22000, -24000
    video = BytesIO()
    make(video, samples=pcm, moving=True)
    movie, captions = root / "sample.mp4", root / "sample.srt"
    put(movie, video.getvalue())
    put(captions, ("1\n00:00:00,000 --> 00:00:00,500\n第一段\n\n"
                   "2\n00:00:00,500 --> 00:00:01,000\n第二段\n").encode("utf8"))
    return [movie, captions]


def _examples(root, kind):
    if kind == "color":
        yield from _swatches(root)
        return
    if kind == "av":
        yield _clip(root)
        return
    for n in range(3):
        text = f"下一站蓝海站\n合成线路 {n + 1}"
        if kind == "srt":
            text = f"1\n00:00:0{2*n},000 --> 00:00:0{2*n+1},500\n下一站蓝海站\n\n"
        src = root / f"example-{n}.{kind}"
        put(src, text.encode("utf8"))
        yield [src]


def seed(root, kind):
    """Only the disposable self-check pre-teaches."""
    require(kind in _SOURCES)
    folder = root / "study"
    owner = Project(folder, create(folder))
    authority = owner._view.authority
    library = owner._view.expected.split(".")[0]
    keys = []
    for n, files in enumerate(_examples(root, kind)):
        keys.append(owner.add(files, SCOPE, scene_marks=kind == "av"))
        revision = head(folder)
        require(revision.startswith(f"{library}.{n + 1}."))
        owner = Project(folder, revision)
        require(owner._view.authority == authority)
    return keys, owner


def _root(key):
    require(re.fullmatch("[0-9a-f]{32}", key))
    return path_check(Path(tempfile.gettempdir()), True) / ("studio-study-" + key)


def _files(root, *, allow_missing_catalog=False):
    rows = []
    for name in _FILES:
        try:
            info = path_check(root / name).stat()
        except FileNotFoundError:
            if allow_missing_catalog and name == "study/catalog.sqlite3":
                rows.append(None)
                continue
            raise
        require(info.st_ino)
        rows.append([info.st_dev, info.st_ino])
    return rows


def _document_binding(authority, doc, kind):
    """Bind the original assets and gate, while allowing new owner corrections."""
    require(authority[1] is True)
    size = {"av": 1, "color": len(_REDS)}.get(kind, 3)
    require(len(doc["items"]) == size and not doc["denied"])
    assets = []
    for key, item in sorted(doc["items"].items()):
        require(item["scope"] == SCOPE)
        require([a["kind"] for a in item["assets"]] == _SOURCES[kind])
        if kind == "color":
            require([u["channel"] for u in item["units"]] == ["image"])
        assets.append([key, item["assets"], item["profile"]])
    return digest(encoded([authority, doc["library"], SCOPE, assets]))


def _binding(owner, kind):
    view = owner._view
    with view.transaction() as (_, doc):
        return _document_binding(view.authority, doc, kind)


def _new(kind):
    key = secrets.token_hex(16)
    root = _root(key)
    root.mkdir(mode=0o700)
    keys, owner = seed(root, kind)
    record = ["study-v1", key, kind, _files(root), _binding(owner, kind)]
    if kind == "color":
        from .lookup_trial import Tint

        info = owner.index(Tint(), limit=len(_REDS))
        require(info["stop"] == "complete" and info["total"] == info["encoded"] == len(_REDS))
        profile = info["profile"]
        entry = owner.indexes()["profiles"].get(profile)
        require(entry and entry["status"] == "ready")
        record[0] = "study-color-v1"
        record.extend([keys, profile, entry["digest"]])
    marker = encoded(record)
    put(root / "synthetic.marker", marker)
    return "L" + key + "." + digest(marker), owner._view.expected


def _marker_stamp(root):
    # The lease authenticates the contents. Do not reopen and read the locked
    # first byte through a second handle on Windows.
    info = path_check(root / "synthetic.marker").stat()
    require(info.st_ino)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _copy_location(root, checksum, revision, slot=1):
    # Slot one stays byte-for-byte compatible with the original address.
    require(type(slot) is int and 1 <= slot <= 3)
    address = ["study-copy-v1", checksum, revision]
    if slot != 1:
        address.append(slot)
    ident = digest(encoded(address))
    return root.parent / ("studio-lesson-copy-" + ident)


def _copy(owner, root, handle, current, ask, show, issued, *, colors=None):
    """One protected synthetic revision, no reconstruction or transfer."""
    from .recovery import recover

    current()
    view = owner._view
    revision = view.expected
    show(f"合成练习 · 第 {revision.split('.')[1]} 版 · 仅限本机临时目录，系统可能清理。")
    show("COPY 会读取并明文另存本版素材、校对、标注及教学记录。停教不会擦除旧副本。"
         "不含独立授权库和模型索引。CHECK 读取副本并对照原项目当前版本，不切换或恢复。")
    show("每版有 1、2、3 号位置，省略编号选 1。若中断，可另选 COPY 2，重开用 CHECK 2 核对。"
         "请记住编号。不会自动换号或覆盖。")
    extra = "INDEX 核对或补建色卡索引 / " if colors else ""
    choice = ask("COPY 备份当前版 / CHECK 核对当前版副本 / " + extra + "回车取消 > ")
    if colors and choice == "INDEX":
        from .study_rebuild import color_index
        return color_index(view, colors, current, ask, show, issued)
    selection = re.fullmatch(r"(COPY|CHECK)(?: ([123]))?", choice)
    if not selection or not _confirm(ask, choice, issued):
        show("已取消，未执行备份或核对。")
        return
    current()
    slot = int(selection[2] or "1")
    dest = _copy_location(root, handle.split(".")[1], revision, slot)
    writing = selection[1] == "COPY"
    try:
        if writing:
            if os.path.lexists(dest):
                show(f"当前版 {slot} 号备份位置已占用，未读取或覆盖。可用 CHECK {slot} 核对。")
                return
            report = owner.recovery_copy(dest)
        else:
            path_check(dest, True)
            path_check(dest / "evidence.json")
            report = recover(view.root, revision, dest)
        require(report["head"] == revision and report["materialized"] is False
                and report["paused"] == 0 and report["model_calls"] == 0)
    except (OSError, sqlite3.Error, ValueError, RecursionError):
        show(f"未能核实当前版副本 · {slot} 号。保留原练习和已有文件，未覆盖或自动重试。")
        return
    current()
    title = "已备份并核对" if writing else "副本与当前版相符"
    show(f"{title} · {report['active']} 份素材 · {slot} 号 · 未恢复或转移授权。临时目录名 {dest.name}")
    show("请在副本之外单独保留此码。练习无法打开时，可在 LEARN 选 VERIFY 核对。")
    show("副本核对码 " + _receipt(handle, revision, slot))


def _marker_record(marker, key):
    record = json.loads(marker)
    require(type(record) is list and encoded(record) == marker)
    tag, identity, kind, files, binding, *details = record
    require(identity == key and type(kind) is str and kind in _SOURCES)
    colors = None
    if kind == "color":
        from media_lab.vision import profile
        from .lookup_trial import Tint

        keys, ident, index_digest = details
        require(tag == "study-color-v1" and type(keys) is list and len(keys) == len(_REDS))
        require(all(type(k) is str for k in keys) and ident == profile(Tint()))
        require(type(index_digest) is str and re.fullmatch("[0-9a-f]{64}", index_digest))
        colors = _Colors(tuple(keys), (ident, index_digest))
    else:
        require(tag == "study-v1" and not details)
    require(type(files) is list and len(files) == len(_FILES))
    require(all(type(pair) is list and len(pair) == 2 and all(type(n) is int for n in pair)
                and pair[1] for pair in files))
    return kind, files, binding, colors


def _receipt(handle, revision, slot):
    # A transcription check, never an authority. No token comes from a backup.
    body = f"B1.{slot}.{handle}.{revision}"
    return body + "." + digest(body.encode("ascii"))[:12]


@dataclass(frozen=True)
class _VerifiedLesson:
    backup: Path
    doc: dict
    kind: str
    colors: _Colors | None
    stamp: tuple
    files: list
    gate: _Gate


@dataclass(frozen=True)
class _Receipt:
    slot: str
    key: str
    checksum: str
    revision: str

    @property
    def version(self):
        return self.revision.split(".")[1]

    @contextmanager
    def verified(self):
        from .recovery import _verified_active_copy

        root = _root(self.key)
        backup = _copy_location(root, self.checksum, self.revision, int(self.slot))
        stamp = _marker_stamp(root)
        with marker_lease(root, self.checksum) as marker:
            kind, files, binding, colors = _marker_record(marker, self.key)
            original = _files(root, allow_missing_catalog=True)
            require(all(pair == expected or pair is None for pair, expected in zip(original, files)))
            require(stamp == _marker_stamp(root))
            with _verified_active_copy(root / "study", self.revision, backup) as (db, gate, doc):
                require(_document_binding((gate.origin, gate.protected), doc, kind) == binding)
                if colors:
                    require(sorted(colors.keys) == sorted(doc["items"]))
                yield db, _VerifiedLesson(backup, doc, kind, colors, stamp, original, gate)
                require(_files(root, allow_missing_catalog=True) == original)
                require(stamp == _marker_stamp(root))


def _read_receipt(ask, show):
    try:
        code = ask("输入备份或核对时单独保留的完整副本核对码，回车取消 > ")
    except (EOFError, KeyboardInterrupt):
        code = ""
    if not code:
        show("已取消，未核对副本。")
        return
    match = re.fullmatch(
        r"B1\.([123])\.(L([0-9a-f]{32})\.([0-9a-f]{64}))\."
        r"([0-9a-f]{32}\.[1-9][0-9]{0,18}\.[0-9a-f]{64})\.[0-9a-f]{12}", code)
    if not match or code != _receipt(match[2], match[5], int(match[1])):
        show("副本核对码格式或校验值不符。未核对副本。")
        return
    return _Receipt(match[1], match[3], match[4], match[5])


def _audit(ask, show):
    ref = _read_receipt(ask, show)
    if ref is None:
        return
    show(f"第 {ref.version} 版 · 仅核对 {ref.slot} 号。将读取该明文副本和原授权库，不打开练习主库。"
         "SQLite 可能回滚授权库的未完成事务。不恢复或切换。")
    if not _confirm(ask, "VERIFY " + ref.slot):
        show("已取消，未核对副本。")
        return
    try:
        with ref.verified() as (_, lesson):
            count = len(lesson.doc["items"])
    except (OSError, sqlite3.Error, ValueError, RecursionError, OverflowError):
        show("副本未通过核对。请保留原目录、日志与各份副本。未恢复、未换号或重试。")
        return
    show(f"副本已通过核对 · 第 {ref.version} 版 · {ref.slot} 号 · {count} 份素材。"
         "未验证练习主库，未恢复或转移授权。实际恢复前仍需重新核对。")


def _open(handle, expected, ask, show):
    match = re.fullmatch(r"L([0-9a-f]{32})\.([0-9a-f]{64})", handle)
    require(match)
    key, checksum = match.groups()
    root = _root(key)
    folder = root / "study"
    stamp = _marker_stamp(root)
    with marker_lease(root, checksum) as marker:
        kind, files, binding, colors = _marker_record(marker, key)
        require(files == _files(root))
        # OPEN explicitly requests a snapshot. Never follow later changes,
        # including writes while the owner is deciding whether to enter.
        revision = head(folder) if expected is None else expected
        owner = Project(folder, revision)
        require(_binding(owner, kind) == binding)
        with owner._view.transaction() as (_, doc):
            if colors:
                require(sorted(colors.keys) == sorted(doc["items"]))
            edited = [u["channel"] for item in doc["items"].values()
                      for u in item["units"] if u["history"]]
            frames = edited.count("frame")
            count = len(edited) - frames - edited.count("image")
        grants = owner.teaching_grants(SCOPE)["total"]
        suggestions = owner.review_queue(SCOPE)["counts"]["total"]
        mode = {"av": "视听", "srt": "字幕", "txt": "文本", "color": "色卡"}[kind]
        show(f"合成{mode} · 用途 {SCOPE} · 第 {revision.split('.')[1]} 版 · " +
             (f"教学 {grants} 条" if colors else
              f"已校对 {count} 条 · 教学 {grants} 条 · 待复核建议 {suggestions} 条"))
        if kind == "av":
            show(f"已标注 {frames} 帧 · 一个视频，两个相邻字幕时段。")
        if colors:
            show(f"已标注 {len(edited)} 张 · 共六张图片。画面建议只在本次比对中显示。")
        if expected is None and ask("输入 OPEN 进入上述版本，回车取消 > ") != "OPEN":
            show("已取消重开。")
            return
        require(files == _files(root) and _binding(owner, kind) == binding)
        show("请保留下面的编号。下次在主菜单选 OPEN，即可核对已保存进度。")
        show("学习重开号 " + handle)
        if kind == "av":
            show("合成设计为红色方块右移和两次脉冲。没有语音。设计说明不代表识别结果。")
            show("A 中分别选 1 或 2，选 H 只查看本条字幕与教学记录，选 P 并确认一次解码，核对各段的五帧和峰值。"
                 "选 I 可不读原片，按本段的 V 编号只查标注。修改时另进 V。"
                 "两个时段同源，无法独立支持建议。")
        elif colors:
            colors.guide(show)
        elif not count:
            indices = "1、2" if kind == "srt" else "1、3"
            show(f"在 C 中分别选第 {indices} 条车站样例，试改为「下一站南海站」。"
                 "每条先保存，另行确认教学。两份一致后用 R 查看第三份的建议。")
        if not colors:
            show("C 中用 H 加编号只读历史，R 加编号预览恢复旧稿，G 加编号单独授权已保存的校对。"
                 "R 中用 E 加编号查看依据。S 可停教。")

        def study_copy(selected, prompt, issued):
            def current():
                require(selected._view.root == folder and files == _files(root))
                require(_marker_stamp(root) == stamp)
                require(_binding(selected, kind) == binding)

            _copy(selected, root, handle, current, prompt, show, issued, colors=colors)

        try:
            session(owner, SCOPE, ask=ask, show=show, colors=colors, study_copy=study_copy)
        finally:
            show("下次在主菜单选 OPEN，使用同一编号。")
            show("学习重开号 " + handle)


def study(*, ask=input, show=print, handle=None):
    """Keep all study failures separate from the mini-program restore flow."""
    try:
        _private_root()
        show("仅供本机合成演练，临时目录可能被系统清理。请勿输入私人资料。")
        if handle is not None:
            return _open(handle, None, ask, show)
        subtitle = "SRT 新建字幕 / " if find_spec("pysubs2") else ""
        video = "AV 新建视听 / " if subtitle and find_spec("av") and find_spec("numpy") else ""
        color = "COLOR 新建色卡 / " if find_spec("PIL") and find_spec("numpy") else ""
        choice = ask("NEW 新建文本 / " + subtitle + video + color +
                     "OPEN 按学习重开号查看进度 / VERIFY 单独核对副本 / REBUILD 在新位置重建 / 回车退出 > ")
        if choice == "VERIFY":
            return _audit(ask, show)
        if choice == "REBUILD":
            from .study_rebuild import rebuild
            return rebuild(ask, show)
        if not choice:
            return
        if choice == "OPEN":
            handle = ask("完整学习重开号 > ").strip()
            if not handle:
                return
            expected = None
        elif choice in ("NEW", "SRT", "AV", "COLOR"):
            if choice == "COLOR":
                if not color:
                    show("色卡练习需已有 Pillow 和 NumPy。未创建项目或安装组件。")
                    return
                if ask("仅生成六张合成色卡，解码并保存红蓝均值索引。输入 MAKE 确认 > ") != "MAKE":
                    show("已取消，未创建学习项目。")
                    return
                try:
                    from importlib.metadata import version
                    version("Pillow")
                    import numpy  # noqa: F401
                    from PIL import Image, ImageStat  # noqa: F401
                except (ImportError, OSError, RuntimeError):
                    show("无法加载本机色卡组件，未创建学习项目。")
                    return
            if choice == "AV":
                if not video:
                    show("视听练习需已有 PyAV、NumPy 和 pysubs2。未创建项目或安装组件。")
                    return
                if ask("仅生成并导入一秒合成视频和随片字幕，解码画面建索引。输入 MAKE 确认 > ") != "MAKE":
                    show("已取消，未创建学习项目。")
                    return
                from .event_console import _components
                try:
                    _components()
                except (ImportError, OSError, RuntimeError):
                    show("无法加载本机视听组件，未创建学习项目。")
                    return
            if choice in ("SRT", "AV"):
                from importlib.metadata import version
                version("pysubs2")
                import pysubs2  # noqa: F401  verify the optional decoder before creating files
            try:
                handle, expected = _new({"NEW": "txt", "SRT": "srt", "AV": "av", "COLOR": "color"}[choice])
            except (OSError, ValueError, RuntimeError, OverflowError, sqlite3.Error):
                show("新建学习练习未完成。请核对临时目录与本机编解码组件，未自动重试。")
                return
        else:
            show("请选择菜单中可用的练习或 OPEN。")
            return
        _open(handle, expected, ask, show)
    except ImportError:
        show("当前环境缺少学习组件。字幕需已有 pysubs2，未安装组件或改用其他样例。")
    except BlockingIOError:
        show("学习工作区已在使用，请先退出原窗口。")
    except (OSError, sqlite3.Error, ValueError, RecursionError):
        show("无法继续学习。请保留原目录，核对学习重开号和版本。若已另存副本核对码，"
             "可在 LEARN 中选 VERIFY 单独核对。未自动重试。")
