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
