"""Deterministic, same-source temporal checks. No inference of missing actions."""

from fractions import Fraction

from .library import search
from .portable import receipt, require, value


def bounds(row):
    a, b, num, den = row["span"]
    return Fraction(a * num, den), Fraction(b * num, den)


def after(lib, first, second):
    with lib.transaction() as (_, doc):
        left = search(doc, first, limit=100)
        right = search(doc, second, limit=100)
        for a in left:
            for b in right:
                if (
                    a["item"] == b["item"]
                    and a["span"]
                    and b["span"]
                    and bounds(a)[1] <= bounds(b)[0]
                ):
                    return dict(status="ordered", evidence=[a, b], receipt=receipt(doc))
        return dict(status="insufficient", evidence=[])


def replay(lib, key, n, destination):
    """Replay the exact selected frame into a new PNG. No interpolated timestamps."""
    import io
    from pathlib import Path

    from .decode import frames
    from .library import publish_file
    from .portable import number, path_check

    dest = Path(destination).absolute()
    path_check(dest.parent, True)
    require(
        dest.suffix.lower() == ".png"
        and not dest.is_relative_to(lib.root)
        and number(n)
    )
    with lib.transaction() as (db, doc):
        item = doc["items"][key]
        u = item["units"][n]
        require(u["channel"] in ("frame", "image"))
        asset = item["assets"][0]
        blob = lib.asset(db, asset)
        _, image = next(frames(asset, blob, [u]))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        publish_file(dest, buf.getvalue())
        return dict(item=key, unit=n, span=u["span"], status="exported")


def review_answer(doc, refs):
    """Resolve an extractive answer. A provider may only nominate existing IDs."""
    require(type(refs) is list and len(refs) <= 5)
    out = []
    for pair in refs:
        require(type(pair) is list and len(pair) == 2)
        k, n = pair
        require(
            type(k) is str
            and k in doc["items"]
            and type(n) is int
            and 0 <= n < len(doc["items"][k]["units"])
        )
        u = doc["items"][k]["units"][n]
        require(value(u), "no textual evidence")
        out.append(
            dict(
                item=k,
                unit=n,
                quote=value(u),
                span=u["span"],
                revision=len(u["history"]),
            )
        )
    return out


def answer(lib, question, *, selector=None):
    """The host limits a replaceable selector to evidence already retrieved for this query."""
    with lib.transaction() as (_, doc):
        token = receipt(doc)
        rows = search(doc, question, limit=5)
    if not rows:
        return {"status": "insufficient", "evidence": []}
    indexes = (
        selector(question, [dict(r) for r in rows])
        if selector
        else list(range(len(rows)))
    )
    require(
        type(indexes) is list
        and len(indexes) <= 5
        and all(type(i) is int and 0 <= i < len(rows) for i in indexes)
    )
    refs = [[rows[i]["item"], rows[i]["unit"]] for i in indexes]
    with lib.transaction() as (_, current):
        require(receipt(current) == token, "stale citations")
        quotes = review_answer(current, refs)
        return dict(status="extract" if quotes else "insufficient", evidence=quotes)


def strip(lib, key, n, destination, radius=3):
    """Contact sheet from continuous decode, including frames not stored in the index."""
    import io
    from collections import deque
    from pathlib import Path

    from PIL import Image, ImageOps

    from .decode import video
    from .library import publish_file
    from .portable import number, path_check

    dest = Path(destination).absolute()
    path_check(dest.parent, True)
    require(
        dest.suffix.lower() == ".png"
        and not dest.is_relative_to(lib.root)
        and number(n)
        and number(radius, 1)
        and radius <= 6
    )
    with lib.transaction() as (db, doc):
        item = doc["items"][key]
        u = item["units"][n]
        require(u["channel"] == "frame")
        center = u["span"]
        blob = lib.asset(db, item["assets"][0])
        stamp = receipt(doc)

    before = deque(maxlen=radius)
    selected = []
    # Keep just the preceding frames and a bounded set of full-resolution references.
    # Exhaust the decode so a damaged tail still prevents publication.
    for span, frame in video(blob, continuous=True):
        if span[0] < center[0]:
            before.append((span, frame))
        elif span[0] == center[0]:
            require(span == center)
            selected = [*before, (span, frame)]
        elif selected and len(selected) < len(before) + 1 + radius:
            selected.append((span, frame))
    require(selected, "missing anchor")
    require(
        all(
            a[0][1] == b[0][0] and a[0][2:] == b[0][2:]
            for a, b in zip(selected, selected[1:])
        ),
        "non-contiguous evidence",
    )
    sheet = Image.new("RGB", (224 * len(selected), 126))
    for col, (_, frame) in enumerate(selected):
        sheet.paste(ImageOps.pad(frame.to_image(), (224, 126)), (col * 224, 0))
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    with lib.transaction() as (_, current):
        require(receipt(current) == stamp, "stale strip")
        publish_file(dest, out.getvalue())
    return dict(
        item=key,
        unit=n,
        center=len(before),
        spans=[s for s, _ in selected],
        complete=len(selected) == 2 * radius + 1,
        action_confirmed=False,
    )
