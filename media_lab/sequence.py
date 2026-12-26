"""Contrast two user-selected visual queries on a single indexed timeline.

The result describes retrieval preferences at sampled frames. It cannot establish
continuous visibility, activity, causation, identity or a true absence.
"""

from fractions import Fraction
from itertools import groupby
from .portable import digest, encoded, label, number, require, receipt
from .vision import normalized, profile
from .lessons import observation, vector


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
    require(
        type(terms) in (tuple, list)
        and len(terms) == 2
        and all(label(x, 128) for x in terms)
    )
    terms = tuple(t.strip() for t in terms)
    require(terms[0].casefold() != terms[1].casefold())
    return _compare(lib, key, model, terms, margin, references=False)


def contrast_examples(lib, key, model, examples, *, margin=0.05):
    """Use two owner-selected, labeled observations as a one-request visual query.

    Only the exact local item/unit/revision triples supplied by the owner are
    eligible. Labels do not become text teaching grants. No weight changes.
    """
    require(type(examples) in (tuple, list) and len(examples) == 2)
    for row in examples:
        require(
            type(row) in (tuple, list)
            and len(row) == 3
            and label(row[0], 32)
            and number(row[1])
            and number(row[2], 1)
        )
    query = tuple(tuple(row) for row in examples)
    require(len({key, query[0][0], query[1][0]}) == 3, "distinct sources required")
    return _compare(lib, key, model, query, margin, references=True)


def _axes(db, doc, scope, ident, query, dim):
    labels, axes = [], []
    for src, n, revision in query:
        unit, axis = observation(db, doc, scope, src, n, ident, dim)
        history = unit["history"]
        require(len(history) == revision, "expected a current visual correction")
        labels.append(history[-1]["value"].strip().casefold())
        axes.append(axis)
    require(labels[0] != labels[1], "indistinct example labels")
    require(float(axes[0] @ axes[1]) < 0.98, "indistinct example features")
    return axes


def _flat(asset, blob, units):
    """A near-uniform slide can win an image query with no spatial evidence."""
    from .decode import frames

    return {
        unit
        for unit, img in frames(asset, blob, units)
        if max(hi - lo for lo, hi in img.convert("RGB").getextrema()) <= 4
    }


def _compare(lib, key, model, query, margin, *, references):
    require(type(margin) in (float, int) and 0.01 <= margin <= 1)
    ident = profile(model)
    dim = model.dimension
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
        if references:
            axes = _axes(db, doc, item["scope"], ident, query, dim)
            asset = item["assets"][0]
            blob = lib.asset(db, asset)
    if references:
        flat = _flat(asset, blob, item["units"])
    else:
        axes = [normalized(model.text(term), dim) for term in query]
    comparison = axes[0] - axes[1]
    points = []
    for unit, raw, checksum in rows:
        x = vector(raw, checksum, dim)
        gap = float(x @ comparison)
        # Reject a relative win when both image similarities are weak.
        if references and (
            unit in flat or max(float(x @ axis) for axis in axes) < 0.55
        ):
            gap = 0.0
        points.append((unit, spans[unit], gap))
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
        query_fingerprint=digest(encoded(query)),
        observations=len(points),
        runs=runs if complete else [],
        ordered_pair=labels if unique_pair else None,
        semantic_action_confirmed=False,
    )
    if references:
        report.update(examples=query, minimum_similarity=0.55, flat_samples=len(flat))
    with lib.transaction() as (_, doc):
        require(
            receipt(doc) == token and profile(model) == ident,
            "changed during comparison",
        )
        return report
