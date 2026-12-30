"""Time comparisons in the full owner's local terminal, never in a limited panel."""

import sqlite3

from media_lab.align import relation
from media_lab.decode import VIDEO
from media_lab.evidence import bounds
from media_lab.marker import fragment
from media_lab.portable import require
from .project import _View
from .review import _position
from .teaching import CHANNELS


def position(row):
    span = row["span"]
    channel = CHANNELS[row["channel"]]
    if "subtitle_source" in row:
        channel = "独立字幕" if row["subtitle_source"] == "standalone" else "随片字幕"
    clock = "无时标"
    if span is not None:
        start, end = fragment(span).removeprefix("t=").split(",")
        clock = (f"约 [{start}, {end}) 秒  "
                 f"时标 [{span[0]}, {span[1]}) × {span[2]}/{span[3]} 秒")
    return (f"{channel} {row['item']} 单元 {row['unit']} "
            f"修订 {row['revision']}  {clock}")


def _intervals(item, window):
    from .coverage import _complete_intervals

    start, end = window
    limits = (start.as_integer_ratio(), end.as_integer_ratio())
    return _complete_intervals(item, limits)


def _frames(item, window):
    start, end = window
    count, previous, gap = 0, start, 0
    # Exhaust the iterator even after a hit. It verifies the final time bound.
    for a, b in _intervals(item, window):
        gap = max(gap, a - previous)
        previous = b
        count += 1
    return count, max(gap, end - previous)


def _read(view, scope, selected, offset, *, frames=False):
    # A restricted Studio review grant only permits aggregate projections.
    # Pin this owner view for the whole interaction, including after every prompt.
    require(type(view) is _View and view.authority[1] is True)
    with view.transaction() as (_, doc):
        key, index = selected["item"], selected["unit"]
        item = doc["items"].get(key)
        require(item is not None and item["scope"] == scope)
        unit = item["units"][index]
        anchor = _position(key, index, unit)
        require(all(selected[field] == anchor[field] for field in
                    ("channel", "span", "revision")))
        video = item["assets"][0]["kind"] in VIDEO
        if frames:
            require(video and anchor["span"] is not None)
            return _frames(item, bounds(anchor))
        rows, total = {}, 0
        if anchor["span"] is not None:
            for n, other in enumerate(item["units"]):
                if n == index or other["channel"] not in CHANNELS or other["span"] is None:
                    continue
                total += 1
                if offset < total <= offset + 10:
                    rows[str(total)] = _position(key, n, other)
        return anchor, video, rows, total


def _duration(seconds):
    """Keep tiny positive differences visible, even below a display microsecond."""
    millis = seconds * 1000
    if millis.denominator == 1:
        hint = str(millis)
    elif millis < 1:
        hint = "小于 1"
    else:
        hint = "约 " + str(round(millis))
    return f"{seconds} 秒（{hint} 毫秒）"


def _comparison(first, second):
    kind, seconds = relation(bounds(first), bounds(second))
    if kind == "overlap":
        return f"两条记录重叠 {_duration(seconds)}。"
    if kind == "ends_at_start":
        return "对照条目结束时基准开始，端点相接，没有重叠。"
    if kind == "starts_at_end":
        return "基准结束时对照条目开始，端点相接，没有重叠。"
    order = "早于" if kind == "before" else "晚于"
    return f"对照条目{order}基准，间隔 {_duration(seconds)}。"


def _browse(view, scope, selected, ask, show):
    offset = 0
    while True:
        anchor, video, rows, total = _read(view, scope, selected, offset)
        if anchor["span"] is None:
            show("本条没有时标，无法核对时间位置。")
            return
        show("基准  " + position(anchor))
        show("只核对项目记录，未打开原片或验证同步。时间关系不能证明动作、声源或因果。")
        if rows:
            show(f"同一素材中另有 {total} 条带时标的记录。以下对照编号独立于校对列表。")
            for number, row in rows.items():
                show(f"B {number}  " + position(row))
        elif not video:
            show("同一素材中没有其他带时标的记录。")
            return
        options = []
        if rows:
            options.append("B 编号比较两条记录")
        if video:
            options.append("F 查基准时段的完整索引帧")
        if offset + len(rows) < total:
            options.append("N 下一页")
        if offset:
            options.append("P 上一页")
        choice = ask("，".join(options + ["回车退出"]) + " > ")
        if not choice:
            return
        if choice == "N" and offset + len(rows) < total:
            offset += 10
        elif choice == "P" and offset:
            offset -= 10
        elif choice == "F" and video:
            count, gap = _read(view, scope, selected, offset, frames=True)
            show(f"完全落入基准时段的索引帧 {count} 个。跨界帧不计。")
            if gap:
                show(f"完整索引帧未覆盖的最长连续时间为 {_duration(gap)}。无法判断该处画面内容。")
            else:
                show("完整索引帧在本时段内连续覆盖。")
            return
        elif choice.startswith("B ") and choice[2:] in rows:
            current = _read(view, scope, selected, offset)
            require(current == (anchor, video, rows, total))
            show(choice + "  " + _comparison(anchor, rows[choice[2:]]))
            return
        else:
            show("请选择本页列出的核对操作。")


def inspect(view, scope, selected, *, ask, show):
    try:
        _browse(view, scope, selected, ask, show)
    except (EOFError, KeyboardInterrupt):
        show("已退出只读核对。未修改项目。")
    except (ValueError, OSError, sqlite3.Error):
        show("无法核对当前项目或时标，请用有效版本重新选择。未修改项目。")
