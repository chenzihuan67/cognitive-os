"""Replay explicitly reviewed cases on two exact cached profiles. Never switch models."""

from collections import Counter, defaultdict
import unicodedata

from media_lab.lessons import observation
from media_lab.library import independent
from media_lab.portable import digest, encoded, label, number, require

from . import indexes, visual


def _refs(examples, cases, *, pending=False):
    require(type(examples) is list and 4 <= len(examples) <= 32)
    require(type(cases) is list and (1 if pending else 2) <= len(cases) <= 32)
    seen = set()

    def ref(v, minimum=1):
        require(type(v) in (list, tuple) and len(v) == 3)
        key, n, rev = v
        require(
            label(key, 32) and key not in seen and number(n) and number(rev, minimum)
        )
        seen.add(key)
        return key, n, rev

    return sorted(ref(v) for v in examples), [
        ref(v, 0 if pending else 1) for v in cases
    ]


def _read(view, profiles, examples, cases, *, pending=False, positives=None):
    with view.transaction() as (db, doc):
        status = indexes.snapshot(db, doc)
        generation = indexes.review_generation(db)
        dims = []
        for ident in profiles:
            entry = status["profiles"].get(ident)
            require(
                entry and entry["status"] == "ready", "missing or incomplete profile"
            )
            dims.append(entry["dimension"])
        if pending:
            require(all(rev == 0 for _, _, rev in cases), "unreviewed targets required")
        first = examples[0][0]
        other = [r[0] for r in examples[1:] + cases]
        require(
            len(independent(doc, first, "frame", other)) == len(other), "related cases"
        )
        scope = doc["items"][first]["scope"]
        terms = {}
        records = []
        for k, n, rev in examples + cases:
            vectors = []
            for ident, dim in zip(profiles, dims, strict=True):
                unit, x = observation(db, doc, scope, k, n, ident, dim)
                vectors.append(x)
            require(len(unit["history"]) == rev, "review has changed")
            term = None
            if rev:
                term = unit["history"][-1]["value"]
                require(label(term, 80) and term.strip() == term)
                canon = unicodedata.normalize("NFKC", term).casefold()
                require(terms.setdefault(canon, term) == term, "ambiguous labels")
            asset = doc["items"][k]["assets"][0]
            records.append((term, vectors, (asset, view.asset(db, asset), unit)))
        # Counterexamples are individual vetoes, never positive class prototypes.
        if positives is None:
            positives = len(examples)
        require(number(positives, 4) and positives <= len(examples))
        support = Counter(r[0] for r in records[:positives])
        test = Counter(r[0] for r in records[len(examples) :])
        require(
            2 <= len(support) <= 8 and min(support.values()) >= 2,
            "two sources per class",
        )
        if not pending:
            require(set(support) <= set(test), "missing known class in cases")
    return status, generation, records


def _replay(rows, checkpoint):
    checked = []
    for name, vectors, media in rows:
        checkpoint()
        checked.append((name, vectors, visual._check_image(*media)))
    checkpoint()
    return checked


def _predict(support, tests, slot, *, checkpoint=lambda: None):
    """The query side receives no label, history, source key or position."""
    groups = defaultdict(list)
    for name, vec, ok in support:
        groups[name].append(vec[slot])
    refs = [vec[slot] for _, vec, _ in support]
    clear = all(ok for _, _, ok in support)

    def predict(vec, ok):
        checkpoint()
        q = vec[slot]
        if not visual._distinct([q, *refs]):
            return None, "duplicate"
        if not clear or not ok:
            return None, "blank"
        term, reason, _, _ = visual._scores(q, groups)
        return (None if reason else term), reason

    return [predict(*test) for test in tests]


def _paired(train, tests, checkpoint):
    predictions = []
    for slot in range(2):
        predictions.append(_predict(train, tests, slot, checkpoint=checkpoint))
        checkpoint()
    return predictions


def _grade(rows, answers, known):
    counts = Counter()
    cases = []
    for (pred, reason), expected in zip(rows, answers, strict=True):
        if expected not in known:
            state = "novel_held" if pred is None else "novel_wrong"
        elif pred is None:
            state = "held"
        else:
            state = "correct" if pred == expected else "wrong"
        counts[state] += 1
        cases.append(dict(outcome=state, reason=reason))
    return dict(
        counts={
            k: counts[k]
            for k in ("correct", "wrong", "held", "novel_held", "novel_wrong")
        },
        cases=cases,
    )


def effects(a, b):
    left = a["cases"]
    right = b["cases"]
    lost = []
    gained = []
    new_errors = []
    fixed_errors = []
    for i, (old, new) in enumerate(zip(left, right, strict=True)):
        x, y = old["outcome"], new["outcome"]
        if x == "correct" and y != "correct":
            lost.append(i)
        if x != "correct" and y == "correct":
            gained.append(i)
        if not x.endswith("wrong") and y.endswith("wrong"):
            new_errors.append(i)
        if x.endswith("wrong") and not y.endswith("wrong"):
            fixed_errors.append(i)
    return dict(
        lost=lost,
        gained=gained,
        new_errors=new_errors,
        errors_no_longer_returned=fixed_errors,
    )


def compare(view, old, new, examples, cases):
    """Report ordinal changes, keeping novel classes separate and answer text local."""
    profiles = [indexes._hex(old), indexes._hex(new)]
    require(old != new, "distinct indexes required")
    refs, checks = _refs(examples, cases)
    before, generation, rows = _read(view, profiles, refs, checks)
    # Replay pixels once across both encoders, with no database locks during decoding.
    checkpoint = indexes.review_checkpoint(view, before["receipt"], generation)
    checked = _replay(rows, checkpoint)
    train = checked[: len(refs)]
    tests = [(v, ok) for _, v, ok in checked[len(refs) :]]
    predictions = _paired(train, tests, checkpoint)
    answers = [name for name, _, _ in checked[len(refs) :]]
    known = {r[0] for r in train}
    a, b = [_grade(preds, answers, known) for preds in predictions]
    require(
        indexes.inspect(view, expected_review=generation) == before,
        "inventory changed during rehearsal",
    )
    return dict(
        receipt=before["receipt"],
        inventory=before["inventory"],
        binding=digest(
            encoded(
                [
                    "visual-rehearsal/2",
                    generation,
                    before["inventory"],
                    profiles,
                    refs,
                    checks,
                ]
            )
        ),
        baseline=dict(profile=old, **a),
        candidate=dict(profile=new, **b),
        examples=len(refs),
        cases=len(checks),
        classes=len(known),
        novel=sum(v not in known for v in answers),
        changes=effects(a, b),
        model_calls=0,
        committed=False,
    )


def _consensus(left, right):
    if left[1] or right[1] or left[0] is None or right[0] is None:
        return dict(status="insufficient", reason="withheld")
    if left[0] != right[0]:
        return dict(status="insufficient", reason="disagreement")
    return dict(status="suggestion", text=left[0])


def agree(view, baseline, candidate, examples, targets):
    profiles = [indexes._hex(baseline), indexes._hex(candidate)]
    require(baseline != candidate, "distinct indexes required")
    require(type(targets) is list and 1 <= len(targets) <= 32)
    require(all(type(row) in (list, tuple) and len(row) == 2 for row in targets))
    refs, checks = _refs(examples, [(k, n, 0) for k, n in targets], pending=True)
    before, generation, rows = _read(view, profiles, refs, checks, pending=True)
    checkpoint = indexes.review_checkpoint(view, before["receipt"], generation)
    checked = _replay(rows, checkpoint)
    train = checked[: len(refs)]
    tests = [(v, ok) for _, v, ok in checked[len(refs) :]]
    left, right = _paired(train, tests, checkpoint)
    results = [
        dict(item=k, unit=n, confirmed=False, **_consensus(a, b))
        for (k, n, _), a, b in zip(checks, left, right, strict=True)
    ]
    require(
        indexes.inspect(view, expected_review=generation) == before,
        "inventory changed during agreement",
    )
    return dict(
        receipt=before["receipt"],
        inventory=before["inventory"],
        profiles=profiles,
        references=refs,
        results=results,
        model_calls=0,
        committed=False,
    )
