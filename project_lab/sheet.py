"""Local, explicit plaintext frame export. Trusted public labs only."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unicodedata

from media_lab.align import _ref
from media_lab.evidence import bounds
from media_lab.library import publish_file
from media_lab.marker import fragment
from media_lab.portable import digest, number, path_check, read, receipt, require, value
from .reel import _plan, _stream

CAP = 8 << 20


def _select(doc, marks, text):
    require(type(marks) in (list, tuple) and 1 <= len(marks) <= 8)
    keys = []
    rows = []
    seen = set()
    for point in marks:
        require(type(point) in (list, tuple) and len(point) == 3)
        key, n, rev = point
        require(type(key) is str and number(n) and number(rev) and key in doc["items"])
        items = doc["items"][key]["units"]
        require(n < len(items) and (key, n) not in seen)
        seen.add((key, n))
        u = items[n]
        require(u["span"] and len(u["history"]) == rev, "stale mark")
        if key not in keys:
            keys.append(key)
        start, end = bounds(u)
        require(start < end)
        entry = dict(part=keys.index(key), start=start, end=end, shots={}, **_ref(n, u))
        if text:
            require(
                u["history"] or u["channel"] == "subtitle",
                "only subtitles or reviewed text",
            )
            entry["text"] = value(u)
        rows.append(entry)
    return keys, sorted(rows, key=lambda r: (r["part"], r["start"], r["unit"]))


def _jpeg(frame):
    from PIL import Image, ImageOps

    image = ImageOps.contain(
        frame.to_image(), (400, 240), method=Image.Resampling.LANCZOS
    )
    # Rebuild pixel storage to discard any attached profiles or EXIF.
    fresh = Image.frombytes("RGB", image.size, image.convert("RGB").tobytes())
    out = BytesIO()
    fresh.save(out, format="JPEG", quality=86)
    data = out.getvalue()
    require(len(data) <= 256 << 10)
    return b64encode(data).decode("ascii")


def _gather(view, doc, keys, rows, neighbors):
    plans, rate = _plan(doc, keys)
    parts = []
    proof = sha256(b"reel-yuv420p/1\n")
    prev = None
    for n, (span, frame) in enumerate(_stream(view, doc, plans, rate, proof, parts)):
        part = len(parts)
        _, offset, length = plans[part]
        a, b = bounds(dict(span=span))
        a, b = a - offset, b - offset
        require(0 <= a < b <= length)
        current = [n, frame, None]
        for row in rows:
            if row["part"] != part:
                continue
            start, end = row["start"], row["end"]
            if neighbors and row.get("after") == n:
                _add(row, current, "后一帧")
            if a <= start < b:
                if neighbors and a > 0:
                    _add(row, prev, "前一帧")
                _add(row, current, "起始")
            if a <= (start + end) / 2 < b:
                _add(row, current, "中间")
            if a < end <= b:
                _add(row, current, "末尾")
                if neighbors and b < length:
                    row["after"] = n + 1
        prev = current
    require(len(parts) == len(plans))
    for row in rows:
        roles = {label for v in row["shots"].values() for label in v["at"]}
        require({"起始", "中间", "末尾"} <= roles, "missing selected frame")
        require("after" not in row or "后一帧" in roles)
    return parts, proof.hexdigest()


def _add(row, frame, when):
    n, image, picture = frame
    if picture is None:
        picture = frame[2] = _jpeg(image)
    row["shots"].setdefault(n, dict(jpeg=picture, at=[]))["at"].append(when)


CHANNEL = dict(subtitle="字幕", ocr="画面文字", speech="转写", frame="画面")
STATE = dict(source="来源", candidate="候选", reviewed="已校对")


def _plain(raw):
    # Make embedded bidi controls, joiners and line separators visible.
    return escape(
        "".join(
            f"[U+{ord(c):04X}]"
            if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")
            else c
            for c in raw
        )
    )


def _card(i, row, parts):
    source = row["part"]
    rev = row["revision"]
    channel = CHANNEL[row["channel"]]
    state = STATE[row["status"]]
    interval = fragment(row["span"])[2:].replace(",", " – ")
    title = f"{channel} · {state}"
    content = (
        f'<p class="cue"><bdi dir="auto">{_plain(row["text"])}</bdi></p>'
        if "text" in row
        else ""
    )
    lines = []
    for draft in row.get("draft", []):
        line = f"草稿单元 {draft['unit']} · 修订 {draft['revision']}"
        quoted = (
            f'<bdi dir="auto">{_plain(draft["text"])}</bdi>' if "text" in draft else ""
        )
        lines.append(f'<div class="note"><span>{line}</span>{quoted}</div>')
    images = []
    for n, shot in sorted(row["shots"].items()):
        label = " / ".join(shot["at"])
        local = n - parts[source]["first"]
        images.append(
            f'<figure><img alt="片段 {source + 1}，第 {local} 帧，{label}" src="data:image/jpeg;base64,{shot["jpeg"]}">'
            f"<figcaption>{label}<span>#{local}</span></figcaption></figure>"
        )
    return f"""<article>
    {"".join(lines)}<header><span class="id">{i:02}</span><h2>{title}</h2><span class="badge">片段 {source + 1} · 单元 {row["unit"]} · 修订 {rev}</span></header>
    <p class="clock">{interval} 秒</p>{content}
    <div class="strip">{"".join(images)}</div></article>"""


def render(stamp, parts, rows):
    css = (
        read(Path(__file__).with_name("sheet.css"), 32768)
        .decode("utf8")
        .replace("\r\n", "\n")
    )
    token = b64encode(sha256(css.encode()).digest()).decode("ascii")
    policy = f"default-src 'none'; img-src data:; style-src 'sha256-{token}'; base-uri 'none'; form-action 'none'"
    cards = "".join(_card(i, r, parts) for i, r in enumerate(rows, 1))
    count = sum(p["frames"] for p in parts)
    text = "含选定文字" if "text" in rows[0] else "未导出文字字段"
    linked = "draft" in rows[0]
    heading = "草稿与画面核对" if linked else "视频证据"
    caveat = "关联由人选定，内容是否吻合需核对。" if linked else ""
    raw = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="referrer" content="no-referrer"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{heading} · Cognitive OS</title><style>{css}</style></head>
<body><main>
<div class="brand"><span>COGNITIVE OS</span><span>本地副本 · {text}</span></div>
<h1>{heading}</h1><p class="intro">{len(rows)} 条标记　{len(parts)} 段视频　{count:,} 帧已解码</p>
<aside>{caveat}画面本身可能包含文字和人物。此页是独立的明文副本，源项目撤回或校正后不会更新。</aside>
{cards}
<footer>按片段内的显示时间选帧。帧号从 0 开始。画面是缩略图，不能代替完整录像。<br>项目快照 {digest(stamp.encode())[:16]}</footer>
</main></body></html>"""
    data = raw.encode()
    require(len(data) <= CAP, "sheet too large")
    return data


def export(view, destination, marks, *, include_text=False, neighbors=False):
    return _export(
        view,
        destination,
        lambda db, doc: _select(doc, marks, include_text),
        include_text,
        neighbors,
    )


def _export(view, destination, select, include_text, neighbors):
    require(type(include_text) is bool and type(neighbors) is bool)
    dest = Path(destination)
    parent = path_check(dest.parent, True)
    require(dest.name not in ("", ".", "..") and dest.name == dest.name.rstrip(" ."))
    require(
        not (parent / dest.name).is_relative_to(view.root)
        and not os.path.lexists(dest)
        and all(not p.samefile(view.root) for p in (parent, *parent.parents))
    )
    if os.name == "nt":
        reserved = (
            os.path.isreserved(dest.name)
            if hasattr(os.path, "isreserved")
            else dest.is_reserved()
        )
        require(":" not in dest.name and not reserved)
    with view.transaction() as (db, doc):
        token = receipt(doc)
        keys, rows = select(db, doc)
    parts, proof = _gather(view, doc, keys, rows, neighbors)
    data = render(token, parts, rows)
    # No plaintext on disk until a second, live owner transaction.
    with view.transaction() as (_, live):
        require(receipt(live) == token)
        dest.mkdir(mode=0o700)
        base = path_check(dest, True)
        with TemporaryDirectory(dir=base) as tmp:
            pending = Path(tmp) / "pending"
            publish_file(pending, data)
            require(read(pending, CAP) == data)
            os.link(pending, base / "index.html")
    return dict(
        receipt=token,
        display_digest=proof,
        marks=len(rows),
        parts=len(parts),
        decoded=sum(p["frames"] for p in parts),
        pictures=sum(len(r["shots"]) for r in rows),
        sha256=digest(data),
        size=len(data),
        text=include_text,
        neighbors=neighbors,
        committed=False,
    )
