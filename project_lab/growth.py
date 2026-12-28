"""One profile, one fixed test list, owner-specified teaching order. No fitting or writes."""

from collections import Counter
from copy import deepcopy

from media_lab.portable import digest, encoded, require
from . import indexes, rehearsal


def inspect(view, profile, examples, cases):
    """Check prefixes and single omissions. Do not choose a subset by its test score."""
    ident = indexes._hex(profile)
    canonical, tests = rehearsal._refs(examples, cases)
    order = [tuple(mark) for mark in examples]
    try:
        before, generation, rows = rehearsal._read(view, [ident], canonical, tests)
    except KeyError:
        raise ValueError("lesson source not active") from None
    # Read pixels once. The row order for scoring matches visual.suggest.
    checkpoint = indexes.review_checkpoint(view, before["receipt"], generation)
    verified = rehearsal._replay(rows, checkpoint)
    count = len(order)
    train = dict(zip(canonical, verified[:count], strict=True))
    known = {name for name, _, _ in train.values()}
    questions = [(vectors, ok) for _, vectors, ok in verified[count:]]
    answers = [name for name, _, _ in verified[count:]]
    scored = {}

    def grade(refs):
        key = tuple(sorted(refs))
        if key in scored:
            return scored[key]
        selected = [train[k] for k in key]
        support = Counter(name for name, _, _ in selected)
        if any(support[name] < 2 for name in known):
            # An absent rival cannot turn a previously known test into a novel one.
            return None
        blind = rehearsal._predict(selected, questions, 0, checkpoint=checkpoint)
        checkpoint()
        result = rehearsal._grade(blind, answers, known)
        scored[key] = result
        return result

    def step(report, previous, **fields):
        if report is None:
            return dict(**fields, status="insufficient_sources")
        changes = None if previous is None else rehearsal.effects(previous, report)
        return dict(**fields, status="scored", changes=changes, **deepcopy(report))

    stages = []
    previous = None
    for n in range(4, count + 1):
        result = grade(order[:n])
        stages.append(step(result, previous, examples=n))
        if result is not None:
            previous = result
    require(previous is not None)
    outcomes = [
        step(grade(order[:i] + order[i + 1 :]), previous, omitted=i)
        for i in range(count)
    ]
    require(
        indexes.inspect(view, expected_review=generation) == before,
        "inventory changed during lesson replay",
    )
    return dict(
        profile=ident,
        receipt=before["receipt"],
        inventory=before["inventory"],
        binding=digest(
            encoded(
                [
                    "lesson-effects/2",
                    generation,
                    before["inventory"],
                    ident,
                    order,
                    tests,
                ]
            )
        ),
        examples=count,
        cases=len(tests),
        classes=len(known),
        novel=sum(a not in known for a in answers),
        stages=stages,
        without=outcomes,
        unique_sets=len(scored),
        model_calls=0,
        committed=False,
    )
