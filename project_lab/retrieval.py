"""Scope first. Reuse cached pictures, collapse related sources, return live references.

Only a declared purpose within one owner's public project. No model, network,
index mutation, proposal search or automatic endorsements.
"""

import math
import struct

from media_lab.evidence import bounds
from media_lab.library import _search_rows, source_groups
from media_lab.portable import digest, label, number, require
from media_lab.vision import expected
from . import citations, indexes


def _match(r):
    return {
        name: r[name]
        for name in ("item", "unit", "revision", "channel", "span", "status", "match")
        if name in r
    }


def _anchors(doc, matches, keys):
    """Match an exact OCR parent, owner label or a cue containing the frame PTS.

    Half-open intervals. Scan simultaneous cues once, carrying the furthest end.
    """
    sources = {}
    cues = {}
    for m in matches:
        key, n = m["item"], m["unit"]
        u = doc["items"][key]["units"][n]
        if m["channel"] in ("frame", "image", "ocr"):
            anchor = u["ocr"][0] if "ocr" in u else n
            sources.setdefault((key, anchor), m)
        elif m["channel"] in ("speech", "subtitle") and m["span"]:
            start, end = bounds(m)
            cues.setdefault(key, []).append((start, end, n, m))
    frames = {}
    for k, n in keys:
        if k in cues:
            u = doc["items"][k]["units"][n]
            if u["span"]:
                frames.setdefault(k, []).append((bounds(u)[0], n))
    for key, times in frames.items():
        ordered = sorted(cues[key])
        i, best = 0, None
        for t, n in sorted(times):
            while i < len(ordered) and ordered[i][0] <= t:
                if best is None or ordered[i][1] > best[1]:
                    best = ordered[i]
                i += 1
            if best is not None and t < best[1]:
                sources.setdefault((key, n), best[3])
    return sources


def checked_row(db, key, n, profile):
    row = db.execute(
        """SELECT vec,checksum FROM cache WHERE item=? AND n=? AND profile=?
        AND typeof(vec)='blob' AND length(vec) BETWEEN 4 AND 16384
        AND typeof(checksum)='text' AND length(CAST(checksum AS BLOB))=64""",
        (key, n, profile),
    ).fetchone()
    require(row is not None, "incomplete visual index for purpose")
    b, h = row
    d = len(b) // 4
    require(digest(b) == h and indexes._valid(b, d), "damaged visual index")
    return b, h


def _load(db, key, n, profile):
    b, _ = checked_row(db, key, n, profile)
    return struct.unpack(f"<{len(b) // 4}f", b)


def _similar(db, doc, sample, profile, matches):
    keys = expected(doc)
    require(0 < len(keys) <= 4096)
    origin, _ = source_groups(doc)
    exemplar, slot, _ = sample
    require((exemplar, slot) in keys, "expected a picture or frame")
    q = _load(db, exemplar, slot, profile)
    anchors = None if matches is None else _anchors(doc, matches, keys)
    # Validate all scoped vectors, even if there is no literal match. Never use
    # an unfinished index as if it covered the whole search space.
    winners = {}
    for k, n in keys:
        if (k, n) == (exemplar, slot):
            continue
        v = _load(db, k, n, profile)
        require(len(v) == len(q), "inconsistent dimensions")
        if origin[k] == origin[exemplar] or (
            anchors is not None and (k, n) not in anchors
        ):
            continue
        rank = (-math.fsum(x * y for x, y in zip(q, v, strict=True)), k, n)
        family = origin[k]
        if family not in winners or rank < winners[family]:
            winners[family] = rank
    rows = []
    for negative, k, n in sorted(winners.values()):
        u = doc["items"][k]["units"][n]
        row = dict(
            item=k,
            unit=n,
            revision=len(u["history"]),
            channel=u["channel"],
            span=u["span"],
            status="candidate",
            similarity=round(-negative, 7),
        )
        if anchors is not None:
            row["anchor"] = _match(anchors[k, n])
        rows.append(row)
    return rows


def lookup(view, scope, *, text, sample, profile, offset, limit):
    require(label(scope, 64) and number(offset) and number(limit, 1) and limit <= 15)
    require(
        (sample is None) == (profile is None)
        and (sample is not None or text is not None)
    )
    with view.transaction() as (db, doc):
        selected = {k: v for k, v in doc["items"].items() if v["scope"] == scope}
        scoped = dict(doc, items=selected)
        marks = {}
        if sample is not None:
            indexes._hex(profile)
            citations._entries(view, db, doc, scope, [sample])
            marks[tuple(sample)] = None
        matches = None if text is None else _search_rows(scoped, text)
        if sample is not None:
            rows = _similar(db, scoped, sample, profile, matches)
        else:
            rows = [_match(r) for r in matches]
        batch = rows[offset : offset + limit]
        for row in batch:
            for r in (row, row.get("anchor")):
                if r is not None:
                    marks[(r["item"], r["unit"], r["revision"])] = None
        packet = None
        if batch:
            entries = citations._entries(view, db, doc, scope, list(marks))
            packet = citations._issue(doc, entries)
        return dict(
            rows=batch,
            more=offset + limit < len(rows),
            total=len(rows),
            sources=packet,
            profile=profile,
            model_calls=0,
        )
