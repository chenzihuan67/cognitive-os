"""Local owner review. K stays catalog-only. L requires a separate one-use decision."""

from collections import Counter

from media_lab.portable import label, require
from . import visual
from .project import _View
from .teaching import PICTURES, _describe, _listing, _select


_REASONS = {
    "example count": "请选择 4 至 32 份样例。",
    "distinct labelled sources required": "每份素材只选一个样例，目标素材不能作样例。",
    "related visual sources": "样例之间或样例与目标存在同源记录，请换用独立来源。",
    "rival examples required": "需要 2 至 8 个不同类别。",
    "two sources per class required": "每类至少需要两份独立来源。",
    "invalid visual label": "有标注超过 80 字或首尾含空白，请先核对。",
    "ambiguous class spellings": "不同类别名在统一大小写和字符形式后相同，请先校对。",
}


def _report(view, scope, target, selection, show):
    # Only explain known selection problems. Never interpret a stale version,
    # missing item, changed owner or storage error as a negative prediction.
    with view.transaction() as (_, doc):
        key = target["item"]
        try:
            refs = visual._refs(key, list(selection.values()))
            labels = visual._labels(doc, scope, key, target["unit"], refs)
        except ValueError as error:
            if str(error) not in _REASONS:
                raise
            refs = None
            message = "这组样例暂不可用。" + _REASONS[str(error)]
        else:
            counts = Counter(labels)
            groups = "，".join(f"{name!r} {size} 份" for name, size in sorted(counts.items()))
            message = f"所选标注符合清单条件。{len(refs)} 份独立来源，{len(counts)} 类。{groups}"
    view.current()
    show(message)
    show("未读取原片、核验图像内容或运行识别。此次选择不会保存或授权教学。")
    return refs


def _examples(owner, view, scope, selected_number, target, ask, show, issued, colors=None):
    if colors and target["item"] not in colors.keys[4:]:
        show("色卡练习只对两张目标图提供比对，请按提示选择目标。")
        return
    if target["revision"]:
        show("目标已有标注，请选修订为 0 的图片或视频帧。")
        return
    show("仅核对本次选择。以下只列其他素材的已标注画面，重新编号。每类至少两份独立来源。")
    selected = {}
    offset, limit = 0, 10
    while True:
        page = _listing(view, scope, offset, limit, grants_only=False,
                        pictures=True, labelled=True, exclude_item=target["item"])
        if colors:
            # Never recycle a labelled target as support for the other target.
            require(not page["more"] and not offset)
            page["rows"] = [row for row in page["rows"] if row["item"] in colors.keys[:4]]
        if not page["rows"]:
            show("此用途暂无其他已标注素材。请先标注独立样例。")
            return
        rows = {str(i): row for i, row in enumerate(page["rows"], offset + 1)}
        for n, row in rows.items():
            show(("* " if n in selected else "  ") + _describe(n, row))
        value = ask(f"已选 {len(selected)} 份。输入本页编号（空格分隔）选取或取消，"
                    "N 下一页，P 上一页，K 仅查清单，L 选择已有索引并申请本次比对，回车放弃 > ")
        if not value:
            return
        if value in ("K", "L"):
            refs = _report(view, scope, target, selected, show)
            if value == "L" and refs:
                from .visual_compare import compare

                return compare(owner, view, scope, selected_number, target, refs, ask, show, issued,
                               anchor=colors.anchor if colors else None)
            return
        if value == "N" and page["more"]:
            offset += limit
            continue
        if value == "P" and offset:
            offset -= limit
            continue
        choices = value.split() if len(value) <= 128 else []
        if not choices or len(choices) != len(set(choices)) or not set(choices) <= rows.keys():
            show("请输入不重复的本页编号或可用操作。未改变选择。")
            continue
        if len(set(selected) ^ set(choices)) > 32:
            show("最多选择 32 份样例。未改变选择。")
            continue
        for n in choices:
            if n in selected:
                del selected[n]
            else:
                row = rows[n]
                selected[n] = (row["item"], row["unit"], row["revision"])


def _history(history, read, show, check, *, readonly=False):
    """Browse a single unit newest first. Never infer who made a revision."""
    if not history:
        check()
        show("此画面尚无修订。" if readonly else "此画面尚无修订，直接选画面编号可以首次标注。")
        return
    show("只查看所选画面的修订。历史没有记录标注是手写还是采纳。" +
         ("此处只读，历史标注不代表当前结果。" if readonly else
          "不能清空首条标注，改正后旧修订不再作为当前样例。"))
    end = len(history)
    while True:
        start = max(0, end - 8)
        page = {str(h["revision"]): h["value"] for h in reversed(history[start:end])}
        lines = []
        for revision, value in page.items():
            marker = "当前" if revision == str(len(history)) else "历史"
            lines.append(f"{marker}修订 {revision}  {value!r}")
        check()
        show("\n".join(lines))
        if readonly:
            edit = ""
        elif len(history) >= 64:
            show("画面修订额度已用完，仅可查看。")
            edit = ""
        else:
            edit = "C 改正标注，R 修订号预览恢复本页标注，"
        answer = read(edit + "N 更早，P 更新，回车退出 > ")
        if not answer:
            return
        if answer == "N" and start:
            end -= 8
        elif answer == "P" and end < len(history):
            end += 8
        elif edit and answer == "C":
            text = read("输入改正后的单行类别名，回车取消 > ")
            return (text, None) if text else None
        elif edit and answer.startswith("R ") and answer[2:] in page:
            return page[answer[2:]], answer[2:]
        else:
            show("请选择本页可用操作，未修改。")


def pictures(owner, scope, *, term=None, ask=input, show=print, issued=None, colors=None):
    from .sample_console import _confirm

    view = owner._view
    require(type(view) is _View and view.authority[1] is True, "protected local owner required")

    def check():
        require(owner._view is view, "changed project selection")
        view.current()

    def read(prompt):
        answer = ask(prompt)
        check()
        return answer

    show("画面记录 · 标注不授权教学。默认只查当前用途的清单，只有 L 比对另行确认后才读原件。")
    if colors:
        colors.guide(show)
    choice = _select(
        lambda offset, limit: _listing(view, scope, offset, limit, grants_only=False, pictures=True),
        "输入编号查看或修改标注，H 编号查历史与纠错，U 编号恢复上个不同标注，Q 编号为未标注目标核对样例",
        "此用途没有图片或视频帧。", read, show, prefixes=("Q", "U", "H"),
    )
    if not choice:
        return
    _, selected, row, operation = choice
    if operation == "Q":
        return _examples(owner, view, scope, selected, row, read, show, issued, colors)

    key, n, rev = row["item"], row["unit"], row["revision"]
    with view.transaction() as (_, doc):
        item = doc["items"][key]
        unit = item["units"][n]
        history = unit["history"]
        require(item["scope"] == scope and unit["channel"] in PICTURES and len(history) == rev)
        current = history[-1]["value"] if history else None
    check()
    restored = None
    if operation == "H":
        show(_describe("已选 " + selected, row))
        change = _history(history, read, show, check)
        if not change:
            return
        text, restored = change
    else:
        show("尚无标注。" if current is None else f"当前画面标注 {current!r}")
        if rev >= 64:
            show("画面修订额度已用完，未写入。")
            return
        if operation == "U":
            prior = next((h for h in reversed(history) if h["value"] != current), None)
            if prior is None:
                show("没有可恢复的不同标注。未修改。" +
                     (f"首条标注不能清空，可用 H {selected} 选 C 改正。" if rev else ""))
                return
            text, restored = prior["value"], str(prior["revision"])
        else:
            text = read("输入单行类别名，回车取消 > ")
            if not text:
                return
    if not label(text, 80) or text.strip() != text or not text.isprintable():
        show("类别名须为 1 至 80 个可显示字符，首尾不能有空白。未保存。")
        return
    if text == current:
        show("标注未变化，没有新增修订。")
        return
    require(owner._view is view, "changed project selection")
    owner.preview(key, n, rev, text, teach=False)
    check()
    source = f"沿用修订 {restored} 的文字。" if restored else ""
    before = f"原标注 {current!r}。" if rev else ""
    show(_describe("目标 " + selected, row) + f"\n{before}{source}将追加画面标注 {text!r}。"
         f"原历史保留，旧选择失效。还可修订 {63 - rev} 次。")
    check()
    decision = "REVERT" if restored else "LABEL"
    if not _confirm(read, f"{decision} {selected}", issued):
        show("已取消画面标注。")
        return
    version = owner.correct(key, n, rev, text, teach=False)
    show("画面标注已保存，未授权教学。新项目版本 " + version)
    return version
