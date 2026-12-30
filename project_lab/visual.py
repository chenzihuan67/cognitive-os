"""Recompute a visual suggestion from explicit active examples. No persistent classifier."""

from collections import Counter, defaultdict
import unicodedata

from media_lab.decode import frames
from media_lab.lessons import observation
from media_lab.library import independent
from media_lab.portable import label, number, receipt, require
from media_lab.vision import normalized, profile
from .indexes import local_generation, review_checkpoint


def _scores(q, groups):
    """Diagnostic ranking is separate from the return gate used by the owner API."""
    import numpy as np

    def similarity(rows):
        return float(q @ normalized(np.mean(rows, axis=0), len(q)))

    scores = {term: similarity(rows) for term, rows in groups.items()}
    ranking = sorted(scores, key=scores.get, reverse=True)
    first, second = ranking[:2]
    margin = scores[first] - scores[second]
    winner = first if margin > 0 else None
    reason = None
    if scores[first] < 0.7 or margin < 0.04:
        reason = "weak"
    elif sum(float(q @ x) >= 0.55 for x in groups[first]) < 2:
        reason = "few_neighbors"
    else:
        # A suggestion cannot depend on one example, even from a rival class.
        for term, rows in groups.items():
            for pos in range(len(rows)):
                v = similarity(rows[:pos] + rows[pos + 1 :])
                if (term == first and v <= scores[second]) or (
                    term != first and v >= scores[first]
                ):
                    reason = "unstable"
                    break
            if reason:
                break
    return winner, reason, scores[first], margin


def _check_image(asset, blob, unit):
    ((slot, picture),) = frames(asset, blob, [unit])
    require(slot == 0)
    return max(hi - lo for lo, hi in picture.convert("RGB").getextrema()) > 4


def _refs(key, examples):
    require(type(examples) is list and 4 <= len(examples) <= 32, "example count")
    refs = []
    seen = {key}
    for row in examples:
        require(type(row) in (tuple, list) and len(row) == 3)
        src, n, rev = row
        require(
            label(src, 32) and src not in seen and number(n) and number(rev, 1),
            "distinct labelled sources required",
        )
        seen.add(src)
        refs.append((src, n, rev))
    return sorted(refs)


def _labels(doc, scope, key, index, refs):
    """Common catalog checks. Never read assets, vectors or a model here."""
    terms, labels = {}, []
    for src, n, rev in [(key, index, 0), *refs]:
        item = doc["items"][src]
        require(item["scope"] == scope, "wrong example scope")
        require(number(n) and n < len(item["units"]))
        unit = item["units"][n]
        require(unit["channel"] in ("frame", "image"))
        require(len(unit["history"]) == rev, "stale or reviewed observation")
        if rev:
            term = unit["history"][-1]["value"]
            require(label(term, 80) and term.strip() == term, "invalid visual label")
            canon = unicodedata.normalize("NFKC", term).casefold()
            require(terms.setdefault(canon, term) == term, "ambiguous class spellings")
            labels.append(term)
    require(
        len(independent(doc, key, "frame", (s for s, _, _ in refs))) == len(refs),
        "related visual sources",
    )
    require(2 <= len(terms) <= 8, "rival examples required")
    require(min(Counter(labels).values()) >= 2, "two sources per class required")
    return labels


def _read(lib, model, key, index, refs, *, pictures):
    """Read one bounded set of verified vectors and (on first pass) their exact sources."""
    ident = profile(model)
    with lib.transaction() as (db, doc):
        stamp = receipt(doc)
        generation = local_generation(lib, db)
        scope = doc["items"][key]["scope"]
        labels = _labels(doc, scope, key, index, refs)
        rows = []
        blobs = []
        for (src, n, _), term in zip([(key, index, 0), *refs], [None, *labels], strict=True):
            unit, x = observation(db, doc, scope, src, n, ident, model.dimension)
            asset = doc["items"][src]["assets"][0]
            if pictures:
                blobs.append((asset, lib.asset(db, asset), unit))
            rows.append((term, x))
    return generation, stamp, ident, rows, blobs


def _distinct(vectors):
    return all(
        float(x @ y) <= 0.99995 for i, x in enumerate(vectors) for y in vectors[:i]
    )


def _decision(refs, rows, blobs, checkpoint):
    """Shared abstention, replay and evidence rules for verified observations."""
    def usable(media):
        checkpoint()
        return _check_image(*media)

    q = rows[0][1]
    groups = defaultdict(list)
    for term, x in rows[1:]:
        groups[term].append(x)
    reason = "duplicate"
    if _distinct([x for term, x in rows]):
        reason = "blank"
        if all(usable(p) for p in blobs):
            checkpoint()
            winner, reason, score, gap = _scores(q, groups)
    if reason:
        return dict(status="insufficient", reason=reason)
    return dict(
        status="suggestion",
        text=winner,
        similarity=score,
        margin=gap,
        references=refs,
        support=[r for r, (t, _) in zip(refs, rows[1:], strict=True) if t == winner],
    )


def suggest(lib, model, key, index, examples):
    refs = _refs(key, examples)
    generation, stamp, ident, rows, blobs = _read(
        lib, model, key, index, refs, pictures=True
    )
    decision = _decision(refs, rows, blobs, review_checkpoint(lib, stamp, generation))
    # A cache can be dropped without changing the project version.
    latest, new, again, check, _ = _read(lib, model, key, index, refs, pictures=False)
    require(
        generation == latest
        and stamp == new
        and again == ident
        and all(
            a == b and x.tobytes() == y.tobytes()
            for (a, x), (b, y) in zip(rows, check, strict=True)
        ),
        "examples or model changed",
    )
    return dict(item=key, unit=index, receipt=stamp, profile=ident, confirmed=False, **decision)
