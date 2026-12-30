"""Owner-only decisions on one text unit. No access to media files or network."""

import secrets

from media_lab.library import EXACT_MIN_SOURCES, exact_status
from media_lab.portable import label, require, value
from . import clip_timing
from .project import Project, _View
from .review import MAX_OFFSET, _position
from .teaching import CHANNELS, _effects, _listing, _select, _units, console


def _selected(doc, scope, row):
    item = doc["items"][row["item"]]
    require(item["scope"] == scope)
    unit = item["units"][row["unit"]]
    require(unit["channel"] in CHANNELS and len(unit["history"]) == row["revision"])
    return unit


def _read(owner, scope, row):
    """Read only the selected unit's text from the version-bound catalog."""
    with owner._view.transaction() as (_, doc):
        unit = _selected(doc, scope, row)
        return unit["raw"], value(unit)


_EXACT_NOTES = {
    "reviewed": "本条已校对，恢复原文也算已校对。不会再向本条建议改写。",
    "empty": "本条没有可匹配的原文。",
    "unknown_track": "缺少本条语音的音轨记录，无法判断来源是否独立。",
    "quoted_input": "原文含引号或引用标记，不参与同句改写。",
    "unseen": "在相同用途和通道内，没有原文完全相同的校对。",
    "conflict": "同句的当前校对不一致，建议暂缓。未授权或停教的校对也保留异议。",
    "unchanged": "同句的当前校对均与原文相同，未形成不同的建议文字。",
    "quoted_answer": "校对结果含引号或引用标记，不参与同句改写。",
    "not_taught": "有一致的校对，但目前没有获准教学的同句样例。",
    "insufficient": "独立来源不足，建议暂缓。",
    "available": "已有同句建议。--suggestions 列表另有浏览上限。",
}


def _why(view, scope, row, selected, show):
    require(view.authority[1] is True, "protected owner gate required")
    with view.transaction() as (_, doc):
        _selected(doc, scope, row)
        result = exact_status(doc, row["item"], row["unit"])
    message = f"编号 {selected} · 同句建议（不含词条）  " + _EXACT_NOTES[result["reason"]]
    if "sources" in result:
        message += (
            f" 一致且获授权的素材 {result['items']} 份，按现有记录计入 {result['sources']} 组，"
            f"至少需要 {EXACT_MIN_SOURCES} 组。"
        )
        if result["sources"] < result["items"]:
            message += " 同源只计一次，本条所属来源不计。"
            if row["channel"] == "speech":
                message += " 相同音轨合并，缺少音轨记录的来源不计。"
    view.current()
    show(message)


def _preview(owner, row, text, term, teach, show):
    report = owner.preview(row["item"], row["unit"], row["revision"], text,
                           teach=teach, term=term)
    # Only changes are shown. Project-wide totals and examples stay out of the UI.
    _effects(dict(exact=report["exact"]["counts"],
                  term=report["term"]["counts"] if term is not None else None), show)


def _confirm(ask, decision, issued=None):
    # A multiline paste or a previous terminal transcript must not supply the
    # approval for a different preview. This prompt is not authentication.
    # A later list can assign the same number to a different item. Reserve
    # each displayed code, including codes for cancelled decisions.
    for _ in range(8):
        code = f"{secrets.randbelow(1000000):06d}"
        if issued is None or code not in issued:
            break
    else:
        raise ValueError("no fresh confirmation code")
    if issued is not None:
        issued.add(code)
    try:
        return ask(f"{decision}，输入本次确认码 {code}，其他输入取消 > ") == code
    except (EOFError, KeyboardInterrupt):
        return False


def _grant(owner, scope, row, selected, term, ask, show, issued):
    # Never trust a proposed answer or a new string as the grant payload.
    if not row["revision"]:
        show("没有已保存的校对，请先校对。")
        return
    if row["teaching"]:
        show("本条已获授权，未重复保存。")
        return
    if row["revision"] >= _teaching_limit(row):
        show("此单元没有可用的教学修订额度。")
        return
    original, saved = _read(owner, scope, row)
    show(f"样例原文 {original!r}\n仅授权该条已保存校对作为教学样例 {saved!r}")
    _preview(owner, row, saved, term, True, show)
    show("同用途、同通道仍需独立来源支持。授权不会自动采纳建议。")
    if row["revision"] + 1 == _teaching_limit(row):
        show("这是最后一次可用的教学修订。仍可单独停教。")
    owner._view.current()
    if not _confirm(ask, f"TEACH {selected}", issued):
        show("未授权教学。已保存的校对保留。")
        return
    version = owner.correct(row["item"], row["unit"], row["revision"], saved, teach=True)
    show("已授权本条教学。新项目版本 " + version)
    return version


def _text_history(owner, view, scope, page, row, ask, show, *, pick=False):
    """Only the restore browser returns a revision number. Never return displayed text."""
    def check():
        require(type(view) is _View and owner._view is view and view.authority[1] is True,
                "protected local owner required")
        require(view.current() == page["head"], "stale history selection")

    check()
    with view.transaction() as (_, doc):
        unit = _selected(doc, scope, row)
        key, index = row["item"], row["unit"]
        position = _position(key, index, unit)
        history = unit["history"]
        granted = bool(history and history[-1]["teach"])
        require(row["span"] == position["span"] and row["channel"] == position["channel"]
                and row["teaching"] is granted)
        # A excludes standalone captions, OCR and plain text. Never reuse its number in C.
        number = next(n for n, (k, i, _) in enumerate(_units(doc, scope), 1)
                      if k == key and i == index)
        raw = unit["raw"]

    title = "选稿预览" if pick else "只读"
    show(f"{title} · 对应本版 C 编号 {number} · " + clip_timing.position(position))
    check()
    show(f"原文 {raw!r}")
    if not history:
        show("本条尚未校对，当前未授权教学。")
        return
    show("只按最后一条判断当前教学许可。历史记录不表示仍可教学，也不能区分手写与采纳。")
    end = len(history)
    while True:
        start = max(0, end - 8)
        lines = []
        for i in reversed(range(start, end)):
            h = history[i]
            previous = history[i - 1] if i else None
            when = "当前" if i == len(history) - 1 else "历史"
            permission = "已授权" if h["teach"] else "未授权"
            prior = previous["value"] if previous else raw
            delta = "文字未变" if prior == h["value"] else "文字变更"
            if previous and previous["teach"] and not h["teach"]:
                delta += "，教学已停止"
            lines.append(f"{when}修订 {h['revision']} · 当时{permission} · {delta}  {h['value']!r}")
        check()
        show(("当前已授权教学" if granted else "当前未授权教学") + "\n" + "\n".join(lines))
        if not pick and len(history) <= 8:
            return
        prompt = ("输入本页较早的修订号预览恢复，0 选原文，N 更早，P 更新，回车取消 > "
                  if pick else "N 更早，P 更新，回车退出只读历史 > ")
        check()
        answer = ask(prompt)
        check()
        if not answer:
            return
        if pick and (answer == "0" or answer in {
                str(i + 1) for i in range(start, end) if i + 1 < len(history)}):
            return int(answer)
        if answer == "N" and start:
            end = start
        elif answer == "P" and end < len(history):
            end += 8
        else:
            show("请选择本页较早的修订号、原文或翻页，未修改。" if pick else "请选择可用的翻页操作，未修改。")


def _teaching_limit(row):
    # append_review reserves the final ordinary speech revision for suspension.
    return 63 if row["channel"] == "speech" else 64


def _warn_limit(row, show):
    revision = row["revision"] + 1
    if revision == 64:
        show("保存后本条不能再编辑或授权教学。")
    elif revision >= _teaching_limit(row):
        show("保存后只剩一次语音校对，不能重新授权教学。")


def _undo(owner, scope, row, selected, term, ask, show, issued, *, target=None):
    """Revert one text change by appending a correction, never by restoring a grant."""
    view = owner._view
    require(view.authority[1] is True, "protected owner gate required")
    with view.transaction() as (_, doc):
        unit = _selected(doc, scope, row)
        current = value(unit)
        history = unit["history"]
        if target is None:
            # Teaching, stopping and repeated saves can all repeat the same value.
            previous = next((h for h in reversed(history) if h["value"] != current), None)
        else:
            # Re-read a canonical revision from the same owner snapshot after selection.
            require(type(target) is int and 0 <= target < len(history))
            previous = history[target - 1] if target else None
        text = previous["value"] if previous else unit["raw"]
        source = f"修订 {previous['revision']}" if previous else "原文"
    if text == current:
        show("本条没有可撤回的文字变更。教学授权保持不变。" if target is None else
             "所选文字与当前相同。未追加记录，教学授权保持不变。")
        return
    try:
        _preview(owner, row, text, term, False, show)
    except ValueError as exc:
        if str(exc) != "library budget":
            raise
        show("项目清单容量不足，无法追加撤回记录。未修改文字或授权。")
        return
    # Output may block while another owner withdraws this material. Recheck
    # between displays and never hold a transaction while awaiting a decision.
    require(owner._view is view, "changed project selection")
    view.current()
    show(f"当前文字 {current!r}\n将恢复到{source} {text!r}")
    show("撤回会新增一条校对，保留历史，不恢复旧教学授权。即使恢复原文，本条仍算已校对。")
    if row["teaching"]:
        show("确认后本条当前的教学授权也会停止。")
    _warn_limit(row, show)
    require(owner._view is view, "changed project selection")
    view.current()
    decision = f"UNDO {selected}" if target is None else f"RESTORE {selected} {target}"
    if not _confirm(ask, decision, issued):
        show("已取消撤回，未修改文字或授权。")
        return
    require(owner._view is view, "changed project selection")
    version = owner.correct(row["item"], row["unit"], row["revision"], text, teach=False)
    show("已撤回本条文字变更，未授权教学。新项目版本 " + version)
    return version


def correct(owner, scope, *, term=None, ask=input, show=print, issued=None):
    require(type(owner._view) is _View, "full local owner required")
    show("校对或授权时仅在本机显示所选单元文字。保存校对不会自动授权教学。")
    view = owner._view

    def choose(prompt):
        answer = ask(prompt)
        require(owner._view is view, "changed project selection")
        return answer

    choice = _select(
        lambda start, size: _listing(view, scope, start, size, grants_only=False),
        "输入编号校对，H 编号只读历史，R 编号选稿预览，U 编号预览撤回一步，W 编号查建议原因，G 编号预览授权，T 编号核对时标",
        "此用途没有可校对的文字单元。", choose, show, prefixes=("G", "H", "R", "T", "U", "W"),
    )
    if not choice:
        return
    page, selected, row, operation = choice
    if operation == "H":
        return _text_history(owner, view, scope, page, row, choose, show)
    if operation == "W":
        return _why(view, scope, row, selected, show)
    if operation == "T":
        return clip_timing.inspect(view, scope, row, ask=choose, show=show)
    if operation == "G":
        return _grant(owner, scope, row, selected, term, choose, show, issued)
    if row["revision"] >= 64:
        show("已达到普通修订上限。如仍有教学授权，可在授权列表单独停教。")
        return
    if operation == "U":
        return _undo(owner, scope, row, selected, term, choose, show, issued)
    if operation == "R":
        target = _text_history(owner, view, scope, page, row, choose, show, pick=True)
        if target is None:
            return
        return _undo(owner, scope, row, selected, term, choose, show, issued, target=target)
    original, saved = _read(owner, scope, row)
    # repr escapes line breaks and terminal control sequences. Never store the rendering.
    show(f"原文 {original!r}" + (f"\n当前校对 {saved!r}" if row["revision"] else ""))
    text = choose("输入新的单行校对，回车取消 > ")
    if not text:
        return
    if not label(text):
        show("校对需为非空文字，最多 2048 字。未保存。")
        return
    if row["revision"] and saved == text:
        show("与已保存文字一致。未增加修订或改变授权。")
        return
    show(f"待保存校对 {text!r}")
    _preview(owner, row, text, term, False, show)
    if row["teaching"]:
        show("保存会停止旧版教学授权，新校对需另行授权。")
    _warn_limit(row, show)
    view.current()
    if not _confirm(choose, f"SAVE {selected}", issued):
        show("已取消校对，未修改。")
        return
    version = owner.correct(row["item"], row["unit"], row["revision"], text, teach=False)
    show("校对已保存，未授权教学。新项目版本 " + version)
    revision = row["revision"] + 1
    if revision >= _teaching_limit(row):
        return version
    # Pin the returned head; never follow a newer head or a migrated authority.
    require(owner._view is view, "changed project selection")
    reopened = _reopen(view, version)
    row = dict(row, revision=revision, teaching=False)
    granted = _grant(reopened, scope, row, selected, term, choose, show, issued)
    return version if granted is None else granted


def _evidence(owner, scope, terms, page, index, ask, show):
    start, size = 0, 8
    while True:
        # Rebuild after every prompt. No transaction or grant survives a page turn.
        try:
            detail = owner.review_evidence(
                scope, terms, page["page"], index, offset=page["offset"], limit=page["limit"],
                source_offset=start, source_limit=size,
            )
        except ValueError:
            show("无法核对当前依据，请用最新项目版本重新选择。未修改项目。")
            return
        show("只读核对。位置来自各自的项目记录，未打开原片。字幕时间未校验同步，时标不能证明动作或声响。")
        show("待核对  " + clip_timing.position(detail["target"]))
        if detail["status"] == "conflict":
            show("建议互相冲突，以下按候选分列，需人工校对。")
        show(f"依据 {start + 1} 至 {start + len(detail['rows'])}，共 {detail['total']} 条引用")
        previous = None
        for row in detail["rows"]:
            group = row["choice"], row["reason"]
            if group != previous:
                name = "同句" if row["kind"] == "exact" else "词条"
                show(f"候选 {group[0]} · 依据 {group[1]}（{name}）  "
                     f"{row['sources']} 份素材，{row['units']} 个单元")
                previous = group
            show("  " + clip_timing.position(row["source"]))
        if not start and not detail["more"]:
            return
        try:
            action = ask("N 下一页，P 上一页，回车退出核对 > ")
        except (EOFError, KeyboardInterrupt):
            show("已退出只读核对。未修改项目。")
            return
        if action == "N" and detail["more"]:
            start += size
        elif action == "P" and start:
            start -= size
        elif not action:
            return
        else:
            show("请选择可用的翻页操作。")


def suggestions(owner, scope, *, term=None, ask=input, show=print, issued=None):
    terms = [] if term is None else [term] if isinstance(term, str) else term

    def page_at(start, size):
        page = owner.review_queue(scope, terms, offset=start, limit=size)
        if page["more"] and start + size > MAX_OFFSET:
            show("已到复核浏览上限。还有未显示的建议，请先核对已有条目。")
            return dict(page, more=False)
        return page

    show("选择后仅在本机显示所选建议。采纳只保存校对，不授权教学。")
    choice = _select(
        page_at,
        "输入编号查看建议文字，E 编号只查出处与时标", "当前没有待核对的建议。", ask, show,
        prefixes=("E",),
    )
    if not choice:
        return
    page, selected, row, evidence_only = choice
    index = int(selected) - page["offset"] - 1
    if evidence_only:
        return _evidence(owner, scope, terms, page, index, ask, show)
    if len(row["alternatives"]) != 1:
        show("建议互相冲突。请在校对入口人工核对，未采纳。")
        return

    def decide(apply):
        return owner.review_picks(scope, terms, page["page"], [index],
                                  offset=page["offset"], limit=page["limit"], apply=apply)

    # Selection may arrive long after the list was rendered. Recheck its authority
    # and page before showing text, then check both again at commit.
    changes = decide(False)["other_proposals"]
    alternative = row["alternatives"][0]
    show("待核对  " + clip_timing.position(dict(row, revision=0)))
    owner._view.current()
    show(f"原文 {row['original']!r}\n建议 {alternative['text']!r}")
    for reason in alternative["evidence"]:
        name = "同句" if reason["rule"] is None else "词条"
        show(f"{name}依据来自 {len({ref[0] for ref in reason['support']})} 份素材")
    show(f"其他建议  移除 {changes['withdrawn']}，新增 {changes['appeared']}，"
         f"变化 {changes['changed']}")
    owner._view.current()
    if not _confirm(ask, f"ADOPT {selected}", issued):
        show("已取消，未采纳。")
        return
    result = decide(True)
    show("已采纳校对，未授权教学。新项目版本 " + result["head"])
    return result["head"]


def _reopen(view, version):
    """Only follow an explicit local commit, never the latest on-disk head."""
    fresh = Project(view.root, version)
    require(fresh._view.authority == view.authority, "changed project authority")
    return fresh


class _InputEnded(Exception):
    """End the whole session even if a single-action prompt handles EOF locally."""


def session(owner, scope, *, term=None, ask=input, show=print, colors=None, study_copy=None):
    """One local project and scope, fresh selections for every decision."""
    from .visual_console import pictures
    from .event_console import review_event

    require(type(owner._view) is _View and owner._view.authority[1] is True,
            "protected local owner required")
    require(label(scope, 64) and (term is None or (label(term, 48) and len(term) >= 2)))
    view = owner._view
    issued = set()

    def read(prompt):
        try:
            reply = ask(prompt)
        except (EOFError, KeyboardInterrupt):
            raise _InputEnded from None
        require(owner._view is view, "changed project selection")
        return reply

    show("连续复核 · 各列表独立编号，列表中回车返回菜单。保存、教学、采纳、撤回和停教分别确认。")
    try:
        while True:
            require(owner._view is view, "changed project selection")
            view.current()
            extra = "D 当前练习备份与核对，" if study_copy else ""
            choice = read("C 校对与授权、查询或撤回，A 核对视听片段，V 画面标注与样例核对，R 复核建议，S 停教，"
                          + extra + "回车退出 > ")
            if not choice:
                show("已结束连续复核。")
                return
            if choice == "D" and study_copy:
                study_copy(owner, read, issued)
                continue
            if choice not in ("C", "R", "S", "V", "A"):
                show(("请选择 C、A、V、R、S 或 D。" if study_copy else "请选择 C、A、V、R 或 S。")
                     + "上一页编号已失效。")
                continue
            if choice == "A":
                review_event(owner, scope, ask=read, show=show, issued=issued)
                continue
            action = {"C": correct, "R": suggestions, "S": console, "V": pictures}[choice]
            options = {"colors": colors} if colors and choice == "V" else {}
            version = action(owner, scope, term=term, ask=read, show=show, issued=issued, **options)
            require(owner._view is view, "changed project selection")
            if version is not None:
                owner = _reopen(view, version)
                view = owner._view
    except _InputEnded:
        show("输入已中断，连续复核结束。已保存的修改保留。")
