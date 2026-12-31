"""Local owner controls for teaching grants, corrections and suggested answers."""

from copy import deepcopy
import re

from media_lab.library import suspend_review
from media_lab.portable import (
    HEX, ID, MAX_UNITS, digest, encoded, label, number, receipt, require, validate,
)
from .impact import scoped_effects
from .review import unit_position

CHANNELS = {"text": "文本", "subtitle": "字幕", "speech": "语音", "ocr": "画面文字"}
PICTURES = {"frame": "视频帧", "image": "图片"}


def grants(view, scope, *, offset, limit):
    """A grant is permission, even when the current examples cannot form a vote."""
    return _listing(view, scope, offset, limit, grants_only=True)


def _units(doc, scope, *, pictures=False, exclude_item=None, events=False):
    """Canonical local menu order. Caller holds the selected owner's snapshot."""
    channels = PICTURES if pictures else CHANNELS
    for key, item in sorted(doc["items"].items()):
        if item["scope"] != scope or key == exclude_item:
            continue
        if events and item["assets"][0]["kind"] not in ("mp4", "mov"):
            continue
        for n, unit in enumerate(item["units"]):
            if unit["channel"] not in channels:
                continue
            if events and (unit["span"] is None or not (
                    unit["channel"] == "speech" or
                    unit["channel"] == "subtitle" and unit["asset"] > 0)):
                continue
            yield key, n, unit


def _listing(view, scope, offset, limit, *, grants_only, pictures=False, labelled=False,
             exclude_item=None, events=False):
    require(not (pictures and grants_only) and (pictures or not labelled))
    require(not events or not (pictures or grants_only))
    require(label(scope, 64))
    require(number(offset) and offset <= 128 * MAX_UNITS and number(limit, 1) and limit <= 20)
    with view.transaction() as (_, doc):
        rows, total = [], 0
        for key, n, unit in _units(doc, scope, pictures=pictures, exclude_item=exclude_item,
                                   events=events):
            h = unit["history"]
            active = bool(h and h[-1]["teach"])
            if (grants_only and not active) or (labelled and not h):
                continue
            if offset <= total < offset + limit:
                row = unit_position(key, n, unit)
                if not grants_only and not pictures:
                    row["teaching"] = active
                rows.append(row)
            total += 1
        return dict(head=receipt(doc), rows=rows, total=total,
                    offset=offset, more=offset + len(rows) < total)


def stop(view, scope, key, index, revision, *, term, confirm):
    """Preview by default. Rebuild the exact decision inside the write transaction."""
    require(label(scope, 64) and type(key) is str and re.fullmatch(ID, key))
    require(number(index) and number(revision, 1))
    require(term is None or (label(term, 48) and len(term) >= 2))
    require(confirm is None or (type(confirm) is str and re.fullmatch(HEX, confirm)))
    with view.transaction() as (db, doc):
        item = doc["items"].get(key)
        require(item and item["scope"] == scope and index < len(item["units"]),
                "no active grant")
        unit = item["units"][index]
        history = unit["history"]
        require(len(history) == revision and history[-1]["teach"], "stale grant")
        previous = receipt(doc)
        entry = unit_position(key, index, unit)
        candidate = deepcopy(doc)
        suspend_review(candidate["items"][key]["units"][index]["history"])
        validate(candidate)
        effects = scoped_effects(doc, candidate, scope, term)
        # The final ordinary speech revision is reserved for a non-teaching edit.
        remaining = max(0, 64 - (revision + 1))
        effects["remaining_revisions"] = remaining
        effects["remaining_teaching_revisions"] = max(
            0, remaining - (1 if entry["channel"] == "speech" else 0)
        )
        token = digest(encoded([
            "stop-teaching/1", view.authority, previous, scope, entry, term, effects,
        ]))
        if confirm is not None:
            require(confirm == token, "stale teaching preview")
            current = view.commit(db, candidate)
        else:
            current = previous
        return dict(head=current, previous=previous, target=entry, effects=effects,
                    preview=token, committed=confirm is not None)


def _describe(n, row):
    span = None if "alternatives" in row else row["span"]
    clock = "" if span is None else f" 时标 {span[0]}–{span[1]} × {span[2]}/{span[3]} 秒"
    status = ""
    if "revision" in row:
        status = f" 修订 {row['revision']}"
    if "teaching" in row:
        status += " · 已授权" if row["teaching"] else " · 未授权"
    if row.get("status") == "conflict":
        status += " · 待人工校对"
    channel = row["channel"]
    name = PICTURES[channel] if channel in PICTURES else CHANNELS[channel]
    return f"{n}  {name} {row['item']} 单元 {row['unit']}{status}{clock}"


def _select(page_at, prompt, empty, ask, show, *, prefixes=()):
    """Use absolute numbers but accept only the visible rows from one snapshot."""
    offset, limit = 0, 10
    while True:
        page = page_at(offset, limit)
        if not page["rows"]:
            show(empty)
            return
        total = page["total"] if "total" in page else page["counts"]["total"]
        show(f"共 {total} 条，当前第 {offset + 1} 至 {offset + len(page['rows'])} 条")
        rows = {}
        for n, row in enumerate(page["rows"], offset + 1):
            rows[str(n)] = row
            show(_describe(n, row))
        selected = ask(prompt + "，N 下一页，P 上一页，回车退出 > ")
        if selected == "N" and page["more"]:
            offset += limit
        elif selected == "P" and offset:
            offset -= limit
        elif selected in rows:
            return page, selected, rows[selected], None
        elif selected[:1] in prefixes and selected[1:2] == " " and selected[2:] in rows:
            return page, selected[2:], rows[selected[2:]], selected[0]
        elif not selected:
            return
        else:
            show("请选择本页编号或可用的翻页操作。")


def _effects(effects, show):
    for key, name in (("exact", "同句建议"), ("term", "指定词条建议")):
        counts = effects[key]
        if counts is None:
            show("未指定词条，未计算词条建议。")
        else:
            show(f"{name}  移除 {counts['removed']}，新增 {counts['added']}，"
                 f"答案变化 {counts['changed_answer']}，依据变化 {counts['changed_support']}")


def console(owner, scope, *, term=None, ask=input, show=print, issued=None):
    """One local owner decision. No database transaction stays open at a prompt."""
    show("已授权的教学样例。授权不保证产生建议。只列编号与时标，不显示原文。")
    choice = _select(
        lambda start, size: owner.teaching_grants(scope, offset=start, limit=size),
        "输入编号预览停教", "此用途没有已授权的教学条目。", ask, show,
    )
    if not choice:
        return
    _, selected, row, _ = choice
    target = (scope, row["item"], row["unit"], row["revision"])
    plan = owner.stop_teaching(*target, term=term)
    _effects(plan["effects"], show)
    show("只停止这一条提供教学依据。保留校对文字和历史，不改已采纳的答案。")
    if not plan["effects"]["remaining_revisions"]:
        show("停教后没有普通修订额度，此单元不能再编辑或重新授权。")
    elif not plan["effects"]["remaining_teaching_revisions"]:
        show("停教后只剩一次语音校对，不能重新授权教学。")
    if issued is not None:
        from .sample_console import _confirm
        owner._view.current()
        confirmed = _confirm(ask, f"STOP {selected}", issued)
    else:
        confirmed = ask(f"输入 STOP {selected} 确认停教，其他输入取消 > ") == f"STOP {selected}"
    if not confirmed:
        show("已取消，未修改。")
        return
    saved = owner.stop_teaching(*target, term=term, confirm=plan["preview"])
    show("已停止本条教学。新项目版本 " + saved["head"])
    return saved["head"]


def studio(argv):
    import argparse
    import sqlite3
    from pathlib import Path
    from .project import Project

    parser = argparse.ArgumentParser(prog="studio_kit/start.py --teaching", allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("scope")
    parser.add_argument("--expected", required=True)
    parser.add_argument("--term", action="append", default=[])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--session", action="store_true", help="在同一项目和用途内连续校对、核对视听片段、标注画面、复核建议和停教")
    group.add_argument("--visual", action="store_true", help="标注图片或视频帧、核对样例清单或单次授权比对")
    group.add_argument("--correct", action="store_true", help="查同句建议原因、核对时标、校对或撤回文字、授权样例")
    group.add_argument("--suggestions", action="store_true", help="查出处及时标，或采纳建议，不授权教学")
    args = parser.parse_args(argv)
    if len(args.term) > (8 if args.suggestions else 1):
        parser.error("单次建议复核最多指定八个词条，连续复核、校对与停教最多指定一个。")
    term = args.term if args.suggestions else (args.term[0] if args.term else None)
    action = console
    if args.visual:
        if args.term:
            parser.error("画面标注不使用文字词条。")
        from .visual_console import pictures
        action = pictures
    elif args.correct or args.suggestions or args.session:
        from .sample_console import correct, session, suggestions
        action = session if args.session else correct if args.correct else suggestions
    try:
        action(Project(args.root, args.expected), args.scope, term=term)
    except (EOFError, KeyboardInterrupt, ValueError, OSError, sqlite3.Error):
        if args.session:
            raise SystemExit("连续复核已停止。请核对项目版本与最后一次操作结果，不要重复提交。")
        if args.visual:
            raise SystemExit("画面复核已停止。请核对项目版本与所选画面标注，不要重复提交。")
        operation = "本次操作" if action is not console else "停教"
        raise SystemExit(f"未确认{operation}结果。请核对项目版本并重新查看授权列表，不要重复提交。")
