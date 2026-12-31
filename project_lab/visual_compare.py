"""One local comparison of an owner's chosen pictures. No encoder or persistent grant."""

from contextlib import contextmanager
from datetime import datetime, timezone

from media_lab.lessons import vector
from media_lab.library import append_review
from media_lab.portable import label, require
from . import indexes, visual
from .coverage import _Expiry, _owner_clock
from .project import _View
from .retrieval import checked_row
from .review import unit_position
from .sample_console import _confirm
from .teaching import _describe


_HELD = {
    "duplicate": "选中画面过于相似，不能算独立证据。",
    "blank": "至少一张画面的明暗或颜色变化不足。",
    "weak": "相似度不足或类别过于接近。",
    "few_neighbors": "相近的同类样例不足两份。",
    "unstable": "移除一份样例就可能改变结论。",
}


def _profile(view, key, n, ask, show):
    # Never enumerate an unrelated item's profiles or give any meaning to a path.
    after, offset, generation = "", 0, None
    while True:
        with view.transaction() as (db, _):
            current = indexes.review_generation(db)
            require(generation is None or generation == current, "retired index")
            generation = current
            ids = [indexes._hex(row[0]) for row in db.execute(
                """SELECT profile FROM cache WHERE item=? AND n=? AND profile>?
                   AND typeof(profile)='text' AND length(CAST(profile AS BLOB))=64
                   ORDER BY profile LIMIT 9""", (key, n, after))]
        if not ids:
            show("目标没有本机画面索引。未打开原件，也不会自动建索引。")
            return
        menu = dict(zip(map(str, range(offset + 1, offset + 9)), ids))
        for number, ident in menu.items():
            show(f"索引 {number}  {ident}")
        answer = ask("仅选已知来源的目标索引编号，N 下一页，回车取消 > ")
        if answer in menu:
            return menu[answer], generation
        if answer != "N" or len(ids) <= 8:
            show("未选择本页索引，已取消比对。")
            return
        after, offset = ids[7], offset + 8


def compare(owner, view, scope, number, target, examples, ask, show, issued, *, anchor=None):
    """The same immutable selection must survive every prompt and the final write."""
    def active():
        require(type(view) is _View and view.authority[1] is True and owner._view is view,
                "protected local owner required")

    active()
    issued = set() if issued is None else issued
    key, n = target["item"], target["unit"]
    refs = visual._refs(key, examples)
    selected = [(key, n, 0), *refs]
    with view.transaction() as (_, doc):
        labels = visual._labels(doc, scope, key, n, refs)
        positions = [unit_position(k, i, doc["items"][k]["units"][i]) for k, i, _ in selected]
    choice = _profile(view, key, n, ask, show)
    if not choice:
        return
    ident, generation = choice
    clock = _owner_clock(view)
    expires = clock.now() // 10**9 + 300
    deadline = _Expiry(clock, expires, active=active)

    def snapshot(db, doc):
        deadline.check()
        require(indexes.review_generation(db) == generation, "retired index")
        if anchor is not None:
            # The original practice profile must survive both user decisions.
            entry = indexes.snapshot(db, doc)["profiles"].get(ident)
            require(entry and entry["status"] == "ready" and indexes.retirement(db) == 0
                    and (ident, entry["digest"]) == anchor, "practice index changed")
        require(visual._labels(doc, scope, key, n, refs) == labels, "changed labels")
        cache = [checked_row(db, k, i, ident) for k, i, _ in selected]
        require(len({len(raw) for raw, _ in cache}) == 1, "mixed visual dimensions")
        return cache

    try:
        with view.transaction() as (db, doc):
            frozen = snapshot(db, doc)
    except ValueError as error:
        if str(error) == "practice index changed":
            show("所选索引与新建时的色卡索引不符。未打开原件，不会自动重建。")
            return
        if str(error) not in ("incomplete visual index for purpose", "damaged visual index",
                              "mixed visual dimensions"):
            raise
        show("所选索引不完整、已损坏或维度不一致。未打开原件，不会换用其他索引。")
        return

    @contextmanager
    def verified():
        with view.transaction() as (db, doc):
            require(snapshot(db, doc) == frozen, "changed visual evidence")
            deadline.check()
            yield db, doc
            deadline.check()

    def check():
        with verified():
            pass

    try:
        # Fail before asking to open any originals in the standard-library kit.
        from PIL import Image  # noqa: F401
        if any(row["channel"] == "frame" for row in positions):
            import av  # noqa: F401
        dim = len(frozen[0][0]) // 4
        rows = [(term, vector(raw, checksum, dim))
                for term, (raw, checksum) in zip([None, *labels], frozen, strict=True)]
    except (ImportError, OSError):
        show("当前环境缺少可用的本机图像或向量组件。未打开原件，仍可使用 K 核对清单。")
        return
    check()
    until = datetime.fromtimestamp(expires, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    show(f"本次用途 {scope!r}，索引 {ident}，截止 {until}")
    show(_describe("目标 " + number, positions[0]))
    for row, term in zip(positions[1:], labels, strict=True):
        show(_describe("样例", row) + f"  {term!r}")
    show("仅本次读取上列原图或完整视频，视频可能从头解码到结尾。"
         "只检查选中画面并比较已有向量，不调用模型，不保存结果。")
    check()
    if not _confirm(ask, "DECODE " + number, issued):
        show("已取消比对，未读取原件。")
        return

    # Don't hold a database transaction across decoding or any user prompt.
    def sources():
        for k, i, _ in selected:
            with verified() as (db, doc):
                item = doc["items"][k]
                asset = item["assets"][0]
                blob = view.asset(db, asset)
                unit = item["units"][i]
            yield asset, blob, unit

    try:
        result = visual._decision(refs, rows, sources(), check)
    except (ImportError, OSError, RuntimeError, OverflowError) as error:
        raise ValueError("could not verify selected pictures") from error
    check()
    if result["status"] != "suggestion":
        show("未给出建议。" + _HELD[result["reason"]])
        return
    predicted = result["text"]
    lines = [f"待核对建议 {predicted!r}，相似度 {result['similarity']:.3f}，"
             f"领先差值 {result['margin']:.3f}。仅据所选缓存，不代表识别置信度。"]
    for ref, row in zip(refs, positions[1:], strict=True):
        lines.append(_describe("同类依据" if ref in result["support"] else "对照", row))
    check()
    show("\n".join(lines))
    decision = ask("A 采纳建议，C 改为自己的标注，回车不保存 > ")
    if decision not in ("A", "C"):
        show("未保存画面建议。")
        return
    check()
    text = predicted if decision == "A" else ask("输入单行类别名，回车取消 > ")
    if not label(text, 80) or text.strip() != text or not text.isprintable():
        show("未提供有效标注，未保存。")
        return
    check()
    owner.preview(key, n, 0, text, teach=False)
    check()
    show(_describe("仅标注目标 " + number, positions[0]) + f" 为 {text!r}，不授权教学。")
    action = "ADOPT" if decision == "A" else "LABEL"
    if not _confirm(ask, f"{action} {number}", issued):
        show("已取消画面标注。")
        return
    with verified() as (db, doc):
        append_review(doc, key, n, 0, text, teach=False)
        version = view.commit(db, doc)
    show("画面标注已保存，未授权教学。新项目版本 " + version)
    return version
