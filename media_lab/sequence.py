"""Contrast two user-selected visual search terms on a single indexed timeline.

The result describes retrieval preferences at sampled frames. It cannot establish
continuous visibility, activity, causation, identity or a true absence.
"""

from fractions import Fraction
from itertools import groupby
from .portable import digest, encoded, label, number, require, receipt
from .vision import normalized, profile


def _clock(span):
    a, b, n, d = span
    require(all(number(v) for v in span) and b > a and n and d)
    return Fraction(a * n, d), Fraction(b * n, d)


def _runs(points, margin):
    """At least two adjacent observations. Unknowns and large clock gaps split runs."""
    stream = []
    previous = None
    for unit, span, gap in points:
        start, end = _clock(span)
        if previous:
            require(start >= previous[1], "overlapping visual observations")
            if start - previous[0] > Fraction(5, 4):
                stream.append((None, None))
        previous = (start, end)
        require(-2.0001 <= gap <= 2.0001)
        side = (0 if gap > 0 else 1) if abs(gap) >= margin else None
        stream.append((side, (unit, span, abs(gap))))
    runs = []
    for side, events in groupby(stream, key=lambda row: row[0]):
        if side is None:
            continue
        evidence = [e[1] for e in events]
        if len(evidence) < 2:
            continue
        start, end = evidence[0], evidence[-1]
        runs.append(
            dict(
                term_index=side,
                first=dict(unit=start[0], frame=start[1]),
                last=dict(unit=end[0], frame=end[1]),
                samples=len(evidence),
                minimum_gap=round(min(e[2] for e in evidence), 6),
            )
        )
    return runs


def contrast(lib, key, model, terms, *, margin=0.015):
    """Compare independent text queries without granting a model access to the library."""
    import numpy as np

    require(
        type(terms) in (tuple, list)
        and len(terms) == 2
        and all(label(x, 128) for x in terms)
    )
    terms = tuple(t.strip() for t in terms)
    require(terms[0].casefold() != terms[1].casefold())
    require(type(margin) in (float, int) and 0.01 <= margin <= 1)
    ident = profile(model)
    with lib.transaction() as (db, doc):
        token = receipt(doc)
        item = doc["items"][key]
        require(item["assets"][0]["kind"] in ("mp4", "mov"))
        spans = {
            i: u["span"] for i, u in enumerate(item["units"]) if u["channel"] == "frame"
        }
        rows = db.execute(
            "SELECT n,vec,checksum FROM cache WHERE profile=? AND item=? ORDER BY n LIMIT 4097",
            (ident, key),
        ).fetchall()
        require(
            spans and list(spans) == [n for n, _, _ in rows],
            "missing or incomplete model index",
        )
    axes = [normalized(model.text(term), model.dimension) for term in terms]
    comparison = axes[0] - axes[1]
    points = []
    for unit, raw, checksum in rows:
        require(digest(raw) == checksum, "damaged cache")
        x = normalized(np.frombuffer(raw, dtype="<f4"), model.dimension)
        points.append((unit, spans[unit], float(x @ comparison)))
    runs = _runs(points, margin)
    labels = [r["term_index"] for r in runs]
    complete = len(runs) <= 32 and len(set(labels)) == 2
    unique_pair = complete and len(runs) == 2
    report = dict(
        status="candidate" if complete else "insufficient",
        item=key,
        receipt=token,
        profile=ident,
        margin=margin,
        query_fingerprint=digest(encoded(terms)),
        observations=len(points),
        runs=runs if complete else [],
        ordered_pair=labels if unique_pair else None,
        semantic_action_confirmed=False,
    )
    with lib.transaction() as (_, doc):
        require(
            receipt(doc) == token and profile(model) == ident,
            "changed during comparison",
        )
        return report
