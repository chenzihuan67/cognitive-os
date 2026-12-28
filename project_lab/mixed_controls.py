"""Synthetic position controls from OUTLIER-PLAN.md, independent of media."""

from collections import Counter
from itertools import product
import json

from media_lab.portable import require
from . import studio_lessons

# Uppercase states belong to a question outside the known classes.
_FIELDS = dict(c="correct", w="wrong", h="held", W="novel_wrong", H="novel_held")


def _signature(moves):
    before, after = zip(*moves, strict=True)

    def counts(row):
        return tuple(row.count(k) for k in _FIELDS)

    # Only change positions survive. An unchanged state does not identify
    # which group that question belonged to.
    return (
        counts(before),
        counts(after),
        tuple((a.lower(), b.lower()) if a != b else None for a, b in moves),
    )


def _side(key):
    before, after, moves = key
    diff = dict(lost=[], gained=[], new_errors=[], errors_no_longer_returned=[])
    for i, change in enumerate(moves):
        if change is None:
            continue
        a, b = change
        if a == "c":
            diff["lost"].append(i)
        if b == "c":
            diff["gained"].append(i)
        if a == "w":
            diff["errors_no_longer_returned"].append(i)
        if b == "w":
            diff["new_errors"].append(i)
    return dict(
        before=dict(zip(_FIELDS.values(), before, strict=True)),
        after=dict(zip(_FIELDS.values(), after, strict=True)),
        changes=diff,
        regression_detected=bool(diff["lost"] or diff["new_errors"]),
    )


def _states(letters):
    return [(a, b) for a, b in product(letters, repeat=2) if a == b or b.lower() == "h"]


def _reference():
    # Strict keeps or withholds. Both phases preserve group membership.
    known = list(product(_states("cwh"), repeat=2))
    novel = list(product(_states("WH"), repeat=2))
    for group in product((known, novel), repeat=3):
        if all(g is known for g in group):
            continue
        for three in product(*group):
            yield tuple(
                _signature([(old[i], new[i]) for old, new in three]) for i in range(2)
            )


def _candidates():
    # Generate each side separately, then pair summaries independently.
    choices = list(product("cwh", repeat=2)) + list(product("WH", repeat=2))
    pool = {}
    for rows in product(choices, repeat=3):
        n = sum(a.isupper() for a, _ in rows)
        if n:
            k = _signature(rows)
            pool.setdefault(n, {})[k] = _side(k)
    for n, records in pool.items():
        for first, second in product(records, repeat=2):
            if all(first[p][i] >= second[p][i] for p in (0, 1) for i in (0, 1, 3)):
                yield (
                    n,
                    (first, second),
                    dict(
                        regular=records[first],
                        strict=records[second],
                        committed=False,
                        model_calls=0,
                    ),
                )


def study():
    reference = set(_reference())
    seen = set()
    rows = {}
    for n, key, report in _candidates():
        row = rows.setdefault(
            n, Counter(valid=0, invalid=0, missed=0, false_rejection=0)
        )
        valid = key in reference
        if valid:
            seen.add(key)
        row["valid" if valid else "invalid"] += 1
        try:
            totals = studio_lessons.joint(report, 3)
            studio_lessons.paired_counts(
                totals, cases=3, additions=1, removals=False, returns=False
            )
        except ValueError:
            if valid:
                row["false_rejection"] += 1
        else:
            if not valid:
                row["missed"] += 1
    require(seen == reference)
    return dict(questions=3, by_novel_count=rows)


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True, indent=2))
