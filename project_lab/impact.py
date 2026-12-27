"""Predict changes to review suggestions. No mutation, inferred consent, or model."""

from copy import deepcopy

from media_lab.library import append_review, proposals, remove_active
from media_lab.portable import digest, encoded, receipt, require, validate
from media_lab.transfer import iter_proposals


def _state(doc, term):
    # Keep bounded fingerprints of the evidence, not a duplicate support
    # list per result. Support revisions matter even when the answer is stable.
    exact = {
        (key, unit): (value, digest(encoded(refs)))
        for key, unit, value, refs in proposals(doc)
    }
    rules = {}
    if term is not None:
        for row in iter_proposals(doc, term):
            rules[row["item"], row["unit"]] = (
                row["text"],
                digest(encoded(sorted(row["support"]))),
            )
    return exact, rules


def _measure(state):
    exact, rules = state
    common = exact.keys() & rules.keys()
    return dict(
        exact=len(exact),
        term=len(rules),
        overlap=len(common),
        conflicts=sum(exact[k][0] != rules[k][0] for k in common),
        unique=len(exact.keys() | rules.keys()),
    )


def _diff(old, new):
    counts = dict(added=0, removed=0, changed_answer=0, changed_support=0)
    examples = []
    for k in sorted(old.keys() | new.keys()):
        if k not in old:
            kind = "added"
        elif k not in new:
            kind = "removed"
        elif old[k][0] != new[k][0]:
            kind = "changed_answer"
        elif old[k][1] != new[k][1]:
            kind = "changed_support"
        else:
            continue
        counts[kind] += 1
        if len(examples) < 20:
            examples.append(dict(item=k[0], unit=k[1], change=kind))
    return dict(
        counts=counts, examples=examples, truncated=sum(counts.values()) > len(examples)
    )


def preview(view, key, *, edit, term):
    """Read-only what-if for live suggestions. A real operation checks storage separately."""
    with view.transaction() as (_, doc):
        require(key in doc["items"], "no active item")
        candidate = deepcopy(doc)
    if edit is None:
        _, suspended = remove_active(candidate, key)
    else:
        unit, revision, text, teach = edit
        append_review(candidate, key, unit, revision, text, teach=teach)
    result = compare(
        view, doc, candidate, term, "remove_from_active" if edit is None else "correct"
    )
    if edit is None:
        result["suspended_speech"] = suspended
    return result


def compare(view, doc, candidate, term, operation):
    token = receipt(doc)
    candidate["epoch"] += 1
    validate(candidate)
    before = _state(doc, term)
    after = _state(candidate, term)
    result = dict(
        receipt=token,
        operation=operation,
        term_evaluated=term is not None,
        before=_measure(before),
        after=_measure(after),
        exact=_diff(before[0], after[0]),
        term=_diff(before[1], after[1]),
        committed=False,
    )
    require(view.current() == token, "stale impact")
    return result
