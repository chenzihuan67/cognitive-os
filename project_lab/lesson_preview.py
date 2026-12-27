"""Owner-only trial of an extra group of examples against reviewed video cases.

Selection is explicit for this call only. No persistent visual teaching grants,
labels, vectors or media are returned. Case positions follow the caller's order.
"""

from media_lab.portable import digest, encoded, label, require
from . import event_frames, event_review, indexes, rehearsal, scenes, transitions


def _grade(examples, cases, strict):
    event_review._distinct_evidence([v for _, v, _ in examples])
    known = {k for k, _, _ in examples}
    answers = [k for k, _, _ in cases]
    decisions = [
        scenes._checks(
            [(name, pair[i], ok) for name, pair, ok in examples],
            [(pair[i], ok) for _, pair, ok in cases],
            strict_frames=strict,
        )
        for i in (0, 1)
    ]
    combined = []
    for left, right in zip(*decisions, strict=True):
        response = rehearsal._consensus(left.decision(), right.decision())
        combined.append((response.get("text"), response.get("reason")))
    return rehearsal._grade(combined, answers, known)


def compare(base, additions, cases, strict):
    require(type(strict) is bool)
    known = {k for k, _, _ in base}
    require(
        {k for k, _, _ in additions} <= known, "new classes require a separate trial"
    )
    require(known <= {k for k, _, _ in cases}, "missing reviewed class")
    before = _grade(base, cases, strict)
    after = _grade(base + additions, cases, strict)
    changes = rehearsal.effects(before, after)
    return dict(
        before=before["counts"],
        after=after["counts"],
        changes=changes,
        regression_detected=bool(changes["lost"] or changes["new_errors"]),
    )


def index_tag(generation, state):
    return digest(encoded([generation, state["inventory"]]))


def preflight(doc, scope, rows):
    for key, *_ in rows:
        item = doc["items"].get(key)
        require(
            item is not None
            and item["scope"] == scope
            and item["assets"][0]["kind"] in scenes.VIDEO,
            "wrong scope or medium",
        )


def preview(
    view,
    scope,
    first,
    second,
    examples,
    additions,
    cases,
    *,
    allow_full_decode,
    expires,
    strict_frames,
    expected_binding,
    cancel,
    expected_index=None,
    studio_expiry=None,
):
    require(allow_full_decode is True, "full video access required")
    require(label(scope, 64) and type(strict_frames) is bool and callable(cancel))
    require(first != second, "two profiles required")
    profiles = [indexes._hex(x) for x in (first, second)]
    if expected_binding is not None:
        indexes._hex(expected_binding)
    deadline = event_frames._Deadline(
        view, expires, cancel, studio_expiry=studio_expiry
    )

    def live():
        require(deadline() is False, "lesson preview cancelled")

    live()
    seen = set()
    base = sorted(scenes._rows(examples, True, seen))
    extra = sorted(scenes._rows(additions, True, seen, minimum=1))
    tests = scenes._rows(cases, True, seen, minimum=1)
    require(len(base) + len(extra) <= 32, "combined source budget")
    with view.transaction() as (db, doc):
        deadline.check()
        preflight(doc, scope, base + extra + tests)
        generation = indexes.review_generation(db)
        state, rows = scenes._observations(
            db, doc, scope, profiles, base + extra + tests
        )
        if expected_index is not None:
            require(
                index_tag(generation, state) == expected_index, "lesson index changed"
            )
        binding = digest(
            encoded(
                [
                    "scene-preview/1",
                    generation,
                    scope,
                    state["inventory"],
                    state["receipt"],
                    profiles,
                    base,
                    extra,
                    tests,
                    strict_frames,
                    deadline.binding,
                ]
            )
        )
        require(
            expected_binding is None or binding == expected_binding, "request changed"
        )
    checked = []
    for name, vectors, _, (asset, selected) in rows:
        live()
        with view.transaction() as (db, doc):
            require(indexes.review_generation(db) == generation, "index retired")
            deadline.check()
            blob = view.asset(db, asset)
        live()
        clear = transitions.usable(asset, blob, selected)
        del blob
        live()
        checked.append((name, vectors, clear))
    a = len(base)
    b = a + len(extra)
    result = compare(checked[:a], checked[a:b], checked[b:], strict_frames)
    live()
    with view.transaction() as (db, doc):
        deadline.check()
        require(indexes.review_generation(db) == generation, "index retired")
        require(indexes.snapshot(db, doc) == state, "inventory changed")
    deadline.check()
    return dict(
        **result,
        binding=binding,
        receipt=state["receipt"],
        model_calls=0,
        committed=False,
    )
