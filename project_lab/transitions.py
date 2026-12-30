"""Reversible directional examples. No learned state is stored outside verified observations."""

import unicodedata

from media_lab.decode import VIDEO
from media_lab.sequence import _flat
from media_lab.evidence import bounds
from media_lab.lessons import observation
from media_lab.library import independent
from media_lab.portable import label, number, receipt, require
from media_lab.vision import normalized, profile
from .indexes import local_generation, review_checkpoint


def _delta(pair):
    import numpy as np

    a, b = pair
    length = len(a)
    d = normalized(b, length) - normalized(a, length)
    strength = float(np.linalg.norm(d))
    return strength, d / strength if strength > 1e-6 else None


def compare(target, references):
    """Orient every example from state 0 to state 1. One vector per independent source."""
    import numpy as np

    require(3 <= len(references) <= 16)
    change, q = _delta(target)
    examples = [_delta(pair) for pair in references]
    if q is None or any(v is None for _, v in examples):
        return None, "unchanged", None
    vectors = np.stack([v for _, v in examples])
    require(vectors.ndim == 2 and vectors.shape[1] == len(q))
    total = np.sum(vectors, axis=0)

    def score(x):
        return float(q @ normalized(x, len(q))) if np.linalg.norm(x) > 1e-5 else 0.0

    value = score(total)
    pick = 0 if value > 0 else (1 if value < 0 else None)
    if change < 0.08 or min(n for n, _ in examples) < 0.08:
        return pick, "weak_change", value
    if pick is None or abs(value) < 0.12:
        return pick, "weak_match", value
    all_rows = np.vstack([q, vectors])
    if (np.abs(np.triu(all_rows @ all_rows.T, k=1)) >= 0.99995).any():
        return pick, "repeated_change", value
    sign = 1 if pick == 0 else -1
    support = sign * (vectors @ q)
    if min(support) < -0.2 or 3 * int((support >= 0.08).sum()) < 2 * len(support):
        return pick, "disagreement", value
    if any(sign * score(total - v) < 0.08 for v in vectors):
        return pick, "unstable", value
    return pick, None, value


def _options(key, first, last, examples):
    require(label(key, 32) and number(first) and number(last) and first < last)
    require(type(examples) is list and 3 <= len(examples) <= 16)
    refs = []
    seen = {key}
    for row in examples:
        require(type(row) in (tuple, list) and len(row) == 5)
        k, a, ra, b, rb = row
        require(
            label(k, 32)
            and k not in seen
            and number(a)
            and number(b)
            and a < b
            and number(ra, 1)
            and number(rb, 1)
        )
        seen.add(k)
        refs.append((k, a, ra, b, rb))
    return sorted(refs)


def _bound(view, ident, dim, key, first, last, refs, pictures):
    pairs = []
    media = []
    classes = {}
    with view.transaction() as (db, doc):
        stamp = receipt(doc)
        generation = local_generation(view, db)
        scope = doc["items"][key]["scope"]
        require(
            len(independent(doc, key, "frame", (r[0] for r in refs))) == len(refs),
            "related teaching sources",
        )
        for k, a, ra, b, rb in [(key, first, 0, last, 0), *refs]:
            asset = doc["items"][k]["assets"][0]
            require(asset["kind"] in VIDEO)
            units = []
            vectors = []
            names = []
            for n, expected in [(a, ra), (b, rb)]:
                u, x = observation(db, doc, scope, k, n, ident, dim)
                require(
                    u["channel"] == "frame"
                    and u["asset"] == 0
                    and len(u["history"]) == expected,
                    "stale pair",
                )
                units.append(u)
                vectors.append(x)
                if expected:
                    text = u["history"][-1]["value"]
                    require(label(text, 80) and text == text.strip())
                    name = unicodedata.normalize("NFKC", text).casefold()
                    require(classes.setdefault(name, text) == text, "ambiguous states")
                    names.append(name)
            require(bounds(units[0])[1] <= bounds(units[1])[0], "unordered states")
            if pictures:
                media.append((asset, view.asset(db, asset), units))
            if names:
                require(
                    names[0] != names[1] and len(classes) == 2,
                    "two rival states required",
                )
                if names[0] > names[1]:
                    vectors.reverse()
            pairs.append(vectors)
    require(len(classes) == 2)
    return generation, stamp, [classes[k] for k in sorted(classes)], pairs, media


def usable(asset, blob, units):
    return not _flat(asset, blob, units)


def _decision(pairs, usable_rows, labels, omit=None):
    kept = [p for n, p in enumerate(pairs) if n != omit]
    if len(kept) < 4:
        return dict(status="insufficient", reason="sources")
    if any(not ok for n, ok in enumerate(usable_rows) if n != omit):
        return dict(status="insufficient", reason="blank")
    pick, reason, score = compare(kept[0], kept[1:])
    if reason:
        return dict(status="insufficient", reason=reason)
    return dict(
        status="suggestion",
        before=labels[pick],
        after=labels[1 - pick],
        similarity=abs(score),
    )


def _effect(original, alternative):
    if original["status"] == "insufficient":
        return "held" if alternative["status"] == "insufficient" else "new"
    if alternative["status"] == "insufficient":
        return "lost"
    return "same" if original["before"] == alternative["before"] else "changed"


def suggest(view, model, key, first, last, examples, *, preview=False):
    """Use current versions of label pairs, rechecking the read after replay outside SQL."""
    require(type(preview) is bool)
    refs = _options(key, first, last, examples)
    ident = profile(model)
    args = (view, ident, model.dimension, key, first, last, refs)
    generation, before, labels, pairs, proof = _bound(*args, True)
    checkpoint = review_checkpoint(view, before, generation)
    usable_rows = []
    for row in proof:
        checkpoint()
        usable_rows.append(usable(*row))

    def verify():
        checkpoint()
        latest, after, current, again, _ = _bound(*args, False)
        require(
            profile(model) == ident
            and generation == latest
            and before == after
            and current == labels
            and all(
                (x == y).all()
                for p, q in zip(pairs, again, strict=True)
                for x, y in zip(p, q, strict=True)
            ),
            "observation changed",
        )

    verify()
    result = dict(
        receipt=before,
        profile=ident,
        item=key,
        units=[first, last],
        references=refs,
        confirmed=False,
        committed=False,
    )
    result.update(_decision(pairs, usable_rows, labels))
    if preview:
        result["without"] = []
        for n, ref in enumerate(refs, 1):
            checkpoint()
            alt = _decision(pairs, usable_rows, labels, n)
            result["without"].append(
                dict(omitted=ref[0], effect=_effect(result, alt), **alt)
            )
    verify()
    return result
