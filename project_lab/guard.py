"""Explicit reviewed counterexamples for cached, owner-only label proposals."""

from collections import defaultdict

from media_lab.portable import digest, encoded, require
from media_lab.vision import normalized
from . import indexes, rehearsal, visual


def centers(examples):
    import numpy as np

    groups = defaultdict(list)
    for term, x in examples:
        groups[term].append(x)
    require(
        len(groups) >= 2 and min(map(len, groups.values())) >= 2,
        "two independent sources per positive class",
    )

    def center(xs):
        return normalized(np.mean(xs, axis=0), len(xs[0]))

    main = {k: center(v) for k, v in groups.items()}
    variants = [main]
    for k, rows in groups.items():
        for i in range(len(rows)):
            variants.append({**main, k: center(rows[:i] + rows[i + 1 :])})
    return variants


def rank(query, prototypes):
    values = {k: float(query @ x) for k, x in prototypes.items()}
    first, second = sorted(values, key=values.get, reverse=True)[:2]
    return first if values[first] > values[second] else None


def predict(examples, negatives, tests, slot, *, checkpoint=lambda: None):
    """Strictly beat every reviewed negative even after omitting any one positive."""
    checkpoint()
    pos = [(term, v[slot]) for term, v, _ in examples]
    variants = centers(pos)
    reverse = [v[slot] for _, v, _ in negatives]
    require(
        reverse and not set(variants[0]).intersection(name for name, _, _ in negatives),
        "ambiguous example role",
    )
    barriers = [
        {k: max(float(x @ n) for n in reverse) for k, x in option.items()}
        for option in variants
    ]
    refs = [x for _, x in pos] + reverse
    valid = all(ok for _, _, ok in examples + negatives)

    def inspect(q, ok):
        checkpoint()
        if not valid or not ok:
            return None, "blank"
        if not visual._distinct([q, *refs]):
            return None, "duplicate"
        term = rank(q, variants[0])
        if term is None:
            return None, "tie"
        for mapping, barrier in zip(variants, barriers, strict=True):
            if rank(q, mapping) != term:
                return None, "unstable"
            if float(q @ mapping[term]) <= barrier[term]:
                return None, "counterexample"
        return term, None

    return [inspect(v[slot], ok) for v, ok in tests]


def suggest(view, first, second, examples, negatives, targets):
    profiles = [indexes._hex(first), indexes._hex(second)]
    require(first != second, "distinct indexes required")
    require(type(examples) is list and 4 <= len(examples) <= 30)
    require(type(negatives) is list and 2 <= len(negatives) <= 32 - len(examples))
    require(type(targets) is list and 1 <= len(targets) <= 32)
    require(all(type(t) in (list, tuple) and len(t) == 2 for t in targets))

    # Copy the role and address together. No caller-owned list is read after this.
    def snapshot(rows):
        result = []
        for row in rows:
            require(type(row) in (tuple, list) and len(row) == 3)
            result.append(tuple(row))
        return result

    positive_refs = snapshot(examples)
    negative_refs = snapshot(negatives)
    cut = len(positive_refs)
    require(4 <= cut <= 30 and 2 <= len(negative_refs) <= 32 - cut)
    refs, checks = rehearsal._refs(
        positive_refs + negative_refs, [(k, n, 0) for k, n in targets], pending=True
    )
    reject = set(negative_refs)
    refs.sort(key=lambda row: row in reject)
    before, generation, rows = rehearsal._read(
        view, profiles, refs, checks, pending=True, positives=cut
    )
    checkpoint = indexes.review_checkpoint(view, before["receipt"], generation)
    checked = rehearsal._replay(rows, checkpoint)
    positive = checked[:cut]
    outside = checked[cut : len(refs)]
    tests = [(v, ok) for _, v, ok in checked[len(refs) :]]
    a, b = [
        predict(positive, outside, tests, slot, checkpoint=checkpoint)
        for slot in (0, 1)
    ]
    checkpoint()
    results = []
    for (k, n, _), x, y in zip(checks, a, b, strict=True):
        vote = rehearsal._consensus(x, y)
        if x[1] or y[1]:
            vote["blocked_by"] = [x[1], y[1]]
        results.append(dict(item=k, unit=n, confirmed=False, **vote))
    require(
        indexes.inspect(view, expected_review=generation) == before,
        "inventory changed during review",
    )
    return dict(
        receipt=before["receipt"],
        inventory=before["inventory"],
        profiles=profiles,
        references=refs[:cut],
        counterexamples=refs[cut:],
        binding=digest(
            encoded(
                [
                    "guard/3",
                    generation,
                    before["inventory"],
                    profiles,
                    refs[:cut],
                    refs[cut:],
                    checks,
                ]
            )
        ),
        results=results,
        committed=False,
        model_calls=0,
    )
