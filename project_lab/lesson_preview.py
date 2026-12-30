"""Owner-only trial of an extra group of examples against reviewed video cases.

Selection is explicit for this call only. No persistent visual teaching grants,
labels, vectors or media are returned. Case positions follow the caller's order.
"""

from dataclasses import dataclass
from types import MappingProxyType
from media_lab.lessons import vector
from media_lab.portable import digest, encoded, label, receipt, require
from . import retrieval
from . import event_frames, event_review, indexes, rehearsal, scenes, transitions


def _grade(examples, cases, strict, *, trace=None, checkpoint=None):
    event_review._distinct_evidence([v for _, v, _ in examples])
    known = {k for k, _, _ in examples}
    answers = [k for k, _, _ in cases]
    decisions = []
    for i in (0, 1):
        decisions.append(
            scenes._checks(
                [(name, pair[i], ok) for name, pair, ok in examples],
                [(pair[i], ok) for _, pair, ok in cases],
                strict_frames=strict,
                checkpoint=checkpoint,
            )
        )
        # Keep a completed side local until the grant is rechecked, even
        # when both sides have been computed and only the merge remains.
        if checkpoint is not None:
            checkpoint()
    combined = []
    for left, right in zip(*decisions, strict=True):
        response = rehearsal._consensus(left.decision(), right.decision())
        # Host cancellation or source retirement can finish during one
        # merge. Stop before the next question or the final grade.
        if checkpoint is not None:
            checkpoint()
        combined.append((response.get("text"), response.get("reason")))
    if trace is not None:
        trace.append(tuple(x for x, _ in combined))
    return rehearsal._grade(combined, answers, known)


def _verify_changes(before, after, changes, trace, cases, known):
    """Check both grades and the exact case order before any omission trial.

    Use local answers, not the two sets of derived outcomes. No question
    positions or answer strings are added to the Studio report.
    """

    def check(condition):
        require(condition, "inconsistent trial evidence")

    check(len(trace) == 2)
    correct, wrong = [], []
    for grade, predictions in zip((before, after), trace, strict=True):
        check(len(predictions) == len(cases) == len(grade["cases"]))
        counts = dict(correct=0, wrong=0, held=0, novel_wrong=0, novel_held=0)
        hits, mistakes = set(), set()
        for i, ((truth, _, _), reply, row) in enumerate(
            zip(cases, predictions, grade["cases"], strict=True)
        ):
            check(reply is None or reply in known)
            if reply is None:
                kind = "held"
            elif reply == truth:
                kind = "correct"
                hits.add(i)
            else:
                kind = "wrong"
                mistakes.add(i)
            if truth not in known:
                kind = "novel_" + kind
            check(row["outcome"] == kind)
            counts[kind] += 1
        check(
            type(grade["counts"]) is dict
            and grade["counts"] == counts
            and all(type(n) is int for n in grade["counts"].values())
        )
        correct.append(hits)
        wrong.append(mistakes)
    expected = dict(
        gained=sorted(correct[1] - correct[0]),
        lost=sorted(correct[0] - correct[1]),
        new_errors=sorted(wrong[1] - wrong[0]),
        errors_no_longer_returned=sorted(wrong[0] - wrong[1]),
    )
    check(
        type(changes) is dict
        and changes == expected
        and all(
            type(row) is list and all(type(i) is int for i in row)
            for row in changes.values()
        )
    )


def compare(base, additions, cases, strict, *, trace=None, checkpoint=None):
    require(type(strict) is bool)
    if trace is None:
        trace = []
    known = {k for k, _, _ in base}
    require(
        {k for k, _, _ in additions} <= known, "new classes require a separate trial"
    )
    require(known <= {k for k, _, _ in cases}, "missing reviewed class")
    if checkpoint is not None:
        checkpoint()
    before = _grade(base, cases, strict, trace=trace, checkpoint=checkpoint)
    if checkpoint is not None:
        checkpoint()
    after = _grade(base + additions, cases, strict, trace=trace, checkpoint=checkpoint)
    if checkpoint is not None:
        checkpoint()
    changes = rehearsal.effects(before, after)
    if checkpoint is not None:
        checkpoint()
    _verify_changes(before, after, changes, trace, cases, known)
    return dict(
        before=before["counts"],
        after=after["counts"],
        changes=changes,
        regression_detected=bool(changes["lost"] or changes["new_errors"]),
    )


def _lost_gains(trace, omitted, cases):
    """Count questions, not the number of removals that affect each one."""
    old, new = trace
    gains = {
        i
        for i, (a, b, (answer, _, _)) in enumerate(zip(old, new, cases, strict=True))
        if a != answer and b == answer
    }
    lost, wrong = set(), set()
    for predictions in omitted:
        require(len(predictions) == len(cases))
        for i in gains:
            if predictions[i] != new[i]:
                lost.add(i)
                if predictions[i] is not None:
                    wrong.add(i)
    return dict(fragile_gain=len(lost), gain_lost_to_wrong=len(wrong))


def _review_tag(paired, gains, errors):
    require(type(gains) is bool and type(errors) is bool)
    require(type(paired) is bool and (paired or not (gains or errors)))
    if errors:
        return "removals-with-errors-1" if gains else "withheld-errors-1"
    if gains:
        return "removals-1"
    return "paired-1" if paired else "2"


def _withheld_errors(regular, strict, omitted, cases):
    """Distinct cases and distinct trials, never positions or a ranking."""
    withheld = {
        i
        for i, (a, b, (answer, _, _)) in enumerate(
            zip(regular, strict, cases, strict=True)
        )
        if a is not None and a != answer and b is None
    }
    returned = set()
    affected = 0
    for replies in omitted:
        require(len(replies) == len(cases))
        wrong = {i for i in withheld if replies[i] not in (None, cases[i][0])}
        returned.update(wrong)
        affected += int(bool(wrong))
    return dict(returned_errors=len(returned), affected_omissions=affected)


def _verify_omissions(report, regular, strict, cases, gains, errors):
    """Reconcile approved counts by question before discarding the local traces."""

    def match(actual, **expected):
        require(
            type(actual) is dict
            and all(type(n) is int for n in actual.values())
            and actual == expected,
            "inconsistent trial evidence",
        )

    if errors:
        affected = set()
        returned = 0
        for (truth, _, _), answer, (_, decision, *omitted) in zip(
            cases, regular[1], zip(*strict, strict=True), strict=True
        ):
            if decision is not None or answer in (None, truth):
                continue
            trials = [
                i
                for i, prediction in enumerate(omitted)
                if prediction not in (None, truth)
            ]
            returned += bool(trials)
            affected.update(trials)
        match(
            report["withheld_errors"],
            returned_errors=returned,
            affected_omissions=len(affected),
        )

    if gains:
        for mode, trace in (("regular", regular), ("strict", strict)):
            fragile = wrong = 0
            for (truth, _, _), (old, new, *omitted) in zip(
                cases, zip(*trace, strict=True), strict=True
            ):
                if new == truth and old != truth:
                    fragile += any(x != truth for x in omitted)
                    wrong += any(x not in (None, truth) for x in omitted)
            match(
                report["removals"][mode], fragile_gain=fragile, gain_lost_to_wrong=wrong
            )


def paired(
    base,
    additions,
    cases,
    *,
    check_removals=False,
    check_withheld_errors=False,
    checkpoint=None,
):
    """Use the same decoded evidence twice. No labels or answers leave this call."""
    _review_tag(True, check_removals, check_withheld_errors)
    if check_removals or check_withheld_errors:
        require(additions and callable(checkpoint))
    regular, strict = [], []
    a = compare(base, additions, cases, False, trace=regular, checkpoint=checkpoint)
    b = compare(base, additions, cases, True, trace=strict, checkpoint=checkpoint)
    require(len(regular) == len(strict) == 2)
    if check_removals or check_withheld_errors:
        # Reuse the same authorized in-memory observations. No fresh query,
        # decode, encoding or mutation of the training set is necessary.
        for i in range(len(additions)):
            reduced = base + additions[:i] + additions[i + 1 :]
            for mode, trace in ((False, regular), (True, strict)):
                checkpoint()
                if len(additions) == 1:
                    trace.append(trace[0])
                else:
                    _grade(reduced, cases, mode, trace=trace, checkpoint=checkpoint)
    for left, right in zip(regular, strict, strict=True):
        require(len(left) == len(right) == len(cases))
        require(
            all(y is None or x == y for x, y in zip(left, right, strict=True)),
            "strict changed an answer",
        )
    report = dict(regular=a, strict=b)
    if check_removals or check_withheld_errors:
        require(len(regular) == len(strict) == 2 + len(additions))
    if check_withheld_errors:
        checkpoint()
        report["withheld_errors"] = _withheld_errors(
            regular[1], strict[1], strict[2:], cases
        )
    if check_removals:
        report["removals"] = {}
        for mode, trace in (("regular", regular), ("strict", strict)):
            checkpoint()
            report["removals"][mode] = _lost_gains(trace[:2], trace[2:], cases)
    if check_removals or check_withheld_errors:
        checkpoint()
        _verify_omissions(
            report, regular, strict, cases, check_removals, check_withheld_errors
        )
    return report


def report_binding(
    tag, generation, scope, inventory, revision, profiles, groups, strict, deadline
):
    """Keep the owner preview format, including test order and grant scope."""
    return digest(
        encoded(
            [
                "scene-preview/" + tag,
                generation,
                scope,
                inventory,
                revision,
                profiles,
                *groups,
                strict,
                deadline,
            ]
        )
    )


def index_tag(generation, inventory):
    return digest(encoded([generation, inventory]))


def preflight(doc, scope, rows):
    for key, *_ in rows:
        item = doc["items"].get(key)
        require(
            item is not None
            and item["scope"] == scope
            and item["assets"][0]["kind"] in scenes.VIDEO,
            "wrong scope or medium",
        )


@dataclass(frozen=True)
class Selection:
    """Owner memory only. A grant is never a catalog-wide integrity check."""

    scope: str
    profiles: tuple
    slots: tuple
    generation: tuple

    @classmethod
    def choose(cls, db, doc, scope, profiles, rows, *, evidence=None):
        preflight(doc, scope, rows)
        keys = [r[0] for r in rows]
        require(
            len(scenes.independent(doc, keys[0], "frame", keys[1:])) == len(keys) - 1,
            "related sources",
        )
        selected = []
        canon = {}
        for key, a, ra, b, rb in rows:
            units = doc["items"][key]["units"]
            proof = dict(item=key, **scenes._sampling(units, a, b))
            picks = proof["positions"]
            name = scenes._term(units, a, ra, b, rb, canon)
            if evidence is not None:
                # Freeze before calling the observer. Its proof shares span
                # objects with the local manifest. Never retain this on a job.
                evidence.append((key, tuple(picks), encoded([name, proof])))
            selected.extend((key, n) for n in picks)
        return cls(
            scope, tuple(profiles), tuple(selected), indexes.review_generation(db)
        )

    def snapshot(self, db, doc, check, *, vectors=None):
        require(
            indexes.review_generation(db) == self.generation, "lesson index changed"
        )
        stamps = []
        dimensions = {}
        for key, n in self.slots:
            item = doc["items"][key]
            require(
                item["scope"] == self.scope and item["units"][n]["channel"] == "frame"
            )
            for ident in self.profiles:
                check()
                raw, checksum = retrieval.checked_row(db, key, n, ident)
                size = len(raw) // 4
                require(
                    dimensions.setdefault(ident, size) == size,
                    "mixed vector dimensions",
                )
                stamps.append([key, n, ident, size, checksum])
                if vectors is not None:
                    vectors[key, n, ident] = vector(raw, checksum, size).tobytes()
        check()
        return dict(
            receipt=receipt(doc),
            dimensions=dimensions,
            inventory=digest(encoded(["lesson-selection/1", self.scope, stamps])),
        )


def _observations(db, doc, selection, requests, evidence, state, vectors, check):
    """Reconcile the rows in the owner transaction before opening any media."""
    import numpy as np

    _, rows = scenes._observations(
        db,
        doc,
        selection.scope,
        selection.profiles,
        requests,
        selected=state,
        selected_vectors=MappingProxyType(vectors),
        check=check,
    )
    check()
    require(
        len(rows) == len(evidence) and receipt(doc) == state["receipt"],
        "lesson observation source changed",
    )
    for (key, picks, expected), (name, pair, proof, (asset, units)) in zip(
        evidence, rows, strict=True
    ):
        item = doc["items"][key]
        require(
            encoded([name, proof]) == expected
            and asset is item["assets"][0]
            and len(units) == len(picks)
            and all(
                unit is item["units"][n] for unit, n in zip(units, picks, strict=True)
            ),
            "lesson observation order or material changed",
        )
        require(
            len(pair) == len(selection.profiles), "lesson observation profiles changed"
        )
        for matrix, ident in zip(pair, selection.profiles, strict=True):
            require(
                type(matrix) is np.ndarray
                and matrix.dtype == np.dtype("float32")
                and matrix.shape == (len(picks), state["dimensions"][ident])
                and all(
                    row.tobytes() == vectors[key, n, ident]
                    for row, n in zip(matrix, picks, strict=True)
                ),
                "lesson observation vector changed",
            )
    check()
    return rows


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
    expected_selection=None,
    compare_modes=False,
    check_removals=False,
    check_withheld_errors=False,
    studio_expiry=None,
):
    require(allow_full_decode is True, "full video access required")
    require(label(scope, 64) and type(strict_frames) is bool and callable(cancel))
    require(first != second, "two profiles required")
    require(type(compare_modes) is bool and not (compare_modes and strict_frames))
    tag = _review_tag(compare_modes, check_removals, check_withheld_errors)
    profiles = [indexes._hex(x) for x in (first, second)]
    if expected_binding is not None:
        indexes._hex(expected_binding)
    deadline = event_frames._Deadline(
        view, expires, cancel, studio_expiry=studio_expiry
    )

    def live():
        require(deadline() is False, "lesson preview cancelled")

    seen = set()
    base = sorted(scenes._rows(examples, True, seen))
    extra = sorted(scenes._rows(additions, True, seen, minimum=1))
    tests = scenes._rows(cases, True, seen, minimum=1)
    require(len(base) + len(extra) <= 32, "combined source budget")
    live()
    with view.transaction() as (db, doc):
        deadline.check()
        evidence, vectors = [], {}
        requests = base + extra + tests
        selection = Selection.choose(
            db, doc, scope, profiles, requests, evidence=evidence
        )
        require(
            expected_selection is None or selection == expected_selection,
            "lesson index changed",
        )
        generation = selection.generation
        state = selection.snapshot(db, doc, deadline.check, vectors=vectors)
        if expected_index is not None:
            require(
                index_tag(generation, state["inventory"]) == expected_index,
                "lesson index changed",
            )
        rows = _observations(
            db, doc, selection, requests, evidence, state, vectors, deadline.check
        )
        del evidence, vectors
        binding = report_binding(
            tag,
            generation,
            scope,
            state["inventory"],
            state["receipt"],
            profiles,
            (base, extra, tests),
            strict_frames,
            deadline.binding,
        )
        require(
            expected_binding is None or binding == expected_binding, "request changed"
        )

    def source_checkpoint():
        # An in-memory blob or grade can outlive the revision that supplied it.
        # Check host, deadline, owner generation and source revision without
        # keeping a database lock during decode or scoring or re-reading any vector.
        live()
        with view.transaction() as (db, _):
            require(indexes.review_generation(db) == generation, "index retired")
        deadline.check()

    checked = []
    for name, vectors, _, (asset, selected) in rows:
        live()
        with view.transaction() as (db, doc):
            require(indexes.review_generation(db) == generation, "index retired")
            deadline.check()
            blob = view.asset(db, asset)
        source_checkpoint()
        clear = transitions.usable(asset, blob, selected)
        del blob
        live()
        checked.append((name, vectors, clear))

    a = len(base)
    b = a + len(extra)
    result = (
        paired(
            checked[:a],
            checked[a:b],
            checked[b:],
            check_removals=check_removals,
            check_withheld_errors=check_withheld_errors,
            checkpoint=source_checkpoint,
        )
        if compare_modes
        else compare(
            checked[:a],
            checked[a:b],
            checked[b:],
            strict_frames,
            checkpoint=source_checkpoint,
        )
    )
    live()
    with view.transaction() as (db, doc):
        deadline.check()
        require(indexes.review_generation(db) == generation, "index retired")
        require(
            selection.snapshot(db, doc, deadline.check) == state, "inventory changed"
        )
    deadline.check()
    return dict(
        **result,
        binding=binding,
        receipt=state["receipt"],
        model_calls=0,
        committed=False,
    )
