"""Local owner index review and separately authorized decoding for one interval."""

from datetime import datetime, timezone

from media_lab.evidence import bounds
from media_lab.portable import require
from . import clip_timing, event_frames
from .coverage import _Expiry, _owner_clock
from .project import _View
from .review import unit_position
from .teaching import _describe, _listing, _select, _units


def _components():
    import av  # noqa: F401
    import numpy  # noqa: F401


def _milliseconds(start, end):
    return f"[{start * 1000}, {end * 1000})"


def _summary(proof, audio):
    (event,) = proof["events"]
    sampled = []
    if event["status"] == "sampled":
        sampled = [bounds({"span": span}) for span in event["spans"]]
        times = "  ".join(f"{i} {_milliseconds(a, b)}"
                          for i, (a, b) in enumerate(sampled, 1))
        lines = ["五个采样画面的完整显示区间（毫秒）", times]
    else:
        reason = {"partial_frame": "画面跨越片段边界",
                  "repeated_frame": "多个采样点落在同一帧"}[event["reason"]]
        lines = [f"{reason}，不足五个不同的完整帧。不借用相邻画面。"]
    if audio:
        (segment,) = proof["pcm"]["segments"]
        lines.append(f"16 kHz 单声道完整采样范围 [{segment['start']}, {segment['stop']})。")
        peak = proof["pcm"]["peak"]
        if peak["status"] == "silent":
            lines.append("所选范围的量化采样值全为零。")
        elif peak["status"] == "tied":
            lines.append("最高绝对振幅有并列，无法确定唯一峰值位置。")
        else:
            n = peak["sample"]
            left, right = event_frames._peak_cell(proof["pcm"])
            lines.append(f"唯一绝对峰值在采样 {n}，起点 {left * 1000} 毫秒。")
            hits = [i for i, (a, b) in enumerate(sampled, 1) if a <= left and right <= b]
            if hits:
                lines.append(f"该采样完整落入第 {hits[0]} 个采样画面的显示区间。")
            elif sampled:
                lines.append("五个采样画面均未完整覆盖该峰值采样，不能按最近画面配对。")
    else:
        lines.append("未核对音轨。")
    lines.append("仅核对本段时标。未识别动作或声源，不能据此判断字幕同步或因果关系。")
    return "\n".join(lines)


def _complete_rows(doc, scope, anchor):
    """Use the same V numbering and cut for the index browser and the decoder report."""
    key = anchor["item"]
    item = doc["items"][key]
    require(item["scope"] == scope)
    # Exhaust the iterator before exposing a row. End-of-video validation is last.
    spans = set(clip_timing._intervals(item, bounds(anchor)))
    rows = []
    if spans:
        for number, (source, index, unit) in enumerate(_units(doc, scope, pictures=True), 1):
            if source == key and unit["channel"] == "frame" and bounds(unit) in spans:
                rows.append((number, unit_position(key, index, unit)))
        require(len(rows) == len(spans))
    return rows


def _peak_link(cell, rows, display):
    left, right = cell
    matches = []
    for number, row in rows:
        a, b = bounds(row)
        if a <= left and right <= b:
            matches.append((number, row))
    require(len(matches) <= 1, "ambiguous peak position")
    if display["status"] != "full":
        require(not matches)
        reason = {"partial": "画面跨出所选时段", "split": "峰值采样跨越画面边界"}[display["status"]]
        return f"{reason}，无法对应到本段内的单个完整帧。"
    a, b = bounds(display)
    require(a <= left and right <= b)
    if not matches:
        return (f"解码画面 {_milliseconds(a, b)} 毫秒完整覆盖峰值采样，但该帧未收录。"
                "没有对应的 V 编号，不借用相邻帧。")
    number, row = matches[0]
    require(row["span"] == display["span"], "peak index mismatch")
    return (f"峰值采样 → V 编号 {number}（单元 {row['unit']}，修订 {row['revision']}），"
            f"完整索引帧 {_milliseconds(a, b)} 毫秒。只表示时间覆盖。")


def _picture_links(view, scope, anchor, proof):
    """_observe verified the full index, even when the five sampling points failed."""
    (event,) = proof["events"]
    cell = event_frames._peak_cell(proof["pcm"]) if "pcm" in proof else None
    sampled = event["status"] == "sampled"
    if not sampled and cell is None:
        return ""
    with view.transaction() as (_, doc):
        rows = _complete_rows(doc, scope, anchor)
    lines = []
    if cell is not None:
        lines.append("单独核对本段索引帧，不限于五个采样点。")
        lines.append(_peak_link(cell, rows, event["peak_display"]))
    if sampled:
        spans = [tuple(s) for s in event["spans"]]
        require(len(spans) == len(set(spans)) == 5)
        indexed = {tuple(row["span"]): f"V 编号 {n}（单元 {row['unit']}，修订 {row['revision']}）"
                   for n, row in rows if tuple(row["span"]) in spans}
        lines.append("本段采样与当前 V 列表的对应关系，仅限同一素材和完整时标。")
        for position, span in enumerate(spans, 1):
            lines.append(f"采样画面 {position} → " + indexed.get(span, "未收录，不能借用相邻帧"))
    if sampled or rows:
        lines.append("用 A 中的 I 查看本段索引，修改标注请另选 V。项目有更改后请重新核对。")
    return "\n" + "\n".join(lines)


def _frame_table(anchor, rows, offset):
    """Keep gaps in the same exact clock as the audio peak, even across pages."""
    start, stop = bounds(anchor)
    lines = [f"本段 {_milliseconds(start, stop)} 毫秒，含起点、不含终点。"]
    previous = bounds(rows[offset - 1][1])[1] if offset else start
    for number, row in rows[offset:offset + 10]:
        left, right = bounds(row)
        if previous < left:
            lines.append(f"    无完整索引帧覆盖 {_milliseconds(previous, left)} 毫秒")
        lines.append(f"{_describe(number, row)}  {_milliseconds(left, right)} 毫秒")
        previous = right
    if offset + 10 >= len(rows) and previous < stop:
        lines.append(f"    无完整索引帧覆盖 {_milliseconds(previous, stop)} 毫秒")
    return "\n".join(lines)


def _indexed_labels(view, scope, anchor, ask, show, check):
    """Read the index, not the decoder samples. Never display another frame's label."""
    from .visual_console import _history

    check()
    key = anchor["item"]
    with view.transaction() as (_, doc):
        try:
            rows = [(f"V {n}", row) for n, row in _complete_rows(doc, scope, anchor)]
        except ValueError:
            rows = None
    check()
    if rows is None:
        show("无法核对完整时段与视频索引的边界。未列出部分结果。")
        return
    if not rows:
        show("本段没有完整收录的索引帧。跨界帧和相邻帧不计，不能据此判断画面内容。")
        return
    show(f"本段完整索引帧共 {len(rows)} 个，沿用当前用途的 V 编号。未打开原片。"
         "标注不代表教学授权，也不能证明动作、声源或因果。")
    offset = 0
    while True:
        page = dict(rows[offset:offset + 10])
        check()
        show(_frame_table(anchor, rows, offset))
        answer = ask("输入本页 V 加空格和编号只读查看该帧标注，N 下一页，P 上一页，回车退出 > ")
        check()
        if not answer:
            return
        if answer == "N" and offset + len(page) < len(rows):
            offset += 10
        elif answer == "P" and offset:
            offset -= 10
        elif answer in page:
            row = page[answer]
            index = row["unit"]
            with view.transaction() as (_, doc):
                item = doc["items"][key]
                unit = item["units"][index]
                require(item["scope"] == scope and unit_position(key, index, unit) == row)
                history = unit["history"]
            check()
            show(_describe("已选 " + answer, row))
            return _history(history, ask, show, check, readonly=True)
        else:
            show("请按本页显示的 V 编号选择，或翻页。")


def review_event(owner, scope, *, ask, show, issued):
    from .sample_console import _confirm, _text_history

    view = owner._view

    def active():
        require(type(view) is _View and view.authority[1] is True and owner._view is view,
                "protected local owner required")

    def page(offset, limit):
        active()
        return _listing(view, scope, offset, limit, grants_only=False, events=True)

    active()
    show("仅列本用途的随片字幕与语音时段。授权标记仅指样例教学。列表不打开原片。")
    result = _select(page, "选择要核对的时段编号", "没有可选的随片字幕或语音时段。", ask, show)
    if not result:
        return
    selected, number, row, _ = result
    active()
    anchor, video, _, _ = clip_timing._read(view, scope, row, 0)
    require(video and (anchor["channel"] == "speech" or anchor.get("subtitle_source") == "sidecar"))
    start, stop, num, den = anchor["span"]
    window = (start * num, stop * num, den)
    show(clip_timing.position(anchor))
    mode = ask("I 只查本段索引帧与标注，H 只读本条原文与修订，F 核对五帧，P 核对五帧及音轨峰值，其他输入取消 > ")
    if mode == "H":
        return _text_history(owner, view, scope, selected, row, ask, show)
    if mode == "I":
        def check():
            active()
            require(view.current() == selected["head"], "stale event source")

        return _indexed_labels(view, scope, anchor, ask, show, check)
    if mode not in ("F", "P"):
        show("已取消，未读取原片。")
        return
    audio = mode == "P"
    try:
        _components()
    except (ImportError, OSError):
        show("缺少可用的本机解码组件。未读取原片，可在 C 中用 T 只查时标。")
        return
    active()
    clock = _owner_clock(view)
    expires = clock.now() // 10**9 + 300
    deadline = _Expiry(clock, expires, active=active)

    def valid():
        deadline.check()
        require(view.current() == selected["head"], "stale event source")
        deadline.check()

    def cancelled():
        deadline.check()
        return False

    valid()
    until = datetime.fromtimestamp(expires, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    detail = "解码整段画面和完整音轨，仅核对本段采样、峰值对应的画面时标与索引" if audio else "解码整段画面，不分析音轨"
    show(f"用途 {scope!r}，本次将读取所选完整视频，{detail}。截止 {until}。不调用模型、不保存或教学。")
    valid()
    if not _confirm(ask, f"DECODE {mode} {number}", issued):
        show("已取消，未读取原片。")
        return
    valid()
    try:
        proof = event_frames.check(
            view, scope, row["item"], [window], allow_full_decode=True, expires=expires,
            pcm_proof=audio, peak=audio, cancel=cancelled,
        )
    except (OSError, ValueError, ImportError, RuntimeError, OverflowError):
        valid()
        show("无法完整核对所选片段，请检查本机解码组件、片段边界和所需音轨。未返回部分结果。")
        return
    require(proof["receipt"] == selected["head"] and ("pcm" in proof) == audio)
    message = _summary(proof, audio)
    valid()
    message += _picture_links(view, scope, anchor, proof)
    valid()
    show(message)
