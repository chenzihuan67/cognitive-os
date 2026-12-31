"""Synthetic four-case aggregate control for DOUBLE-PLAN.md.

Derive the observable counters directly from legal histories. No grader,
position lists, media, per-question reports, or new grants are needed.
"""

from collections import Counter, defaultdict
from itertools import combinations_with_replacement, product
import json
from media_lab.portable import require
from .studio_lessons import paired_counts


def _pairs(novel):
    # Two simultaneous decisions, ordinary then strict. Capital letters
    # identify previously unseen classes, which cannot become correct.
    states = ("WW", "WH", "HH") if novel else ("cc", "ch", "ww", "wh", "hh")
    return combinations_with_replacement(product(states, repeat=2), 2)


def _record(rows):
    out = dict(cases=4)
    gained = set()
    shared = set(range(4))
    harm = set()
    for i, mode in enumerate(("regular_", "strict_")):
        transitions = [(old[i].lower(), new[i].lower()) for old, new in rows]
        for j, phase in enumerate(("before_", "after_")):
            counts = Counter(row[j][i] for row in rows)
            for letter, field in zip(
                "cwhWH",
                ("correct", "wrong", "held", "novel_wrong", "novel_held"),
                strict=True,
            ):
                out[mode + phase + field] = counts[letter]
            out[mode + phase + "answered"] = 4 - counts["h"] - counts["H"]
        gains = {k for k, (a, b) in enumerate(transitions) if a != "c" and b == "c"}
        gained.update(gains)
        shared.intersection_update(gains)
        lost = {k for k, (a, b) in enumerate(transitions) if a == "c" and b != "c"}
        errors = {k for k, (a, b) in enumerate(transitions) if a != "w" and b == "w"}
        harm.update(lost | errors)
        out[mode + "gained"] = len(gains)
        out[mode + "lost"] = len(lost)
        out[mode + "new_errors"] = len(errors)
        out[mode + "errors_no_longer_returned"] = sum(
            a == "w" and b != "w" for a, b in transitions
        )
        out[mode + "wrong_to_held"] = transitions.count(("w", "h"))
        out[mode + "regression_detected"] = int(bool(lost | errors))
    out.update(
        joint_gained=len(shared),
        one_mode_gained=len(gained - shared),
        regression_detected=int(bool(harm)),
    )
    # Removal of the sole new example returns the baseline predictions.
    returns = sum(old[1].lower() == "w" and new.lower() == "wh" for old, new in rows)
    return tuple(out.items()), (len(harm), returns)


def study():
    histories = defaultdict(set)
    for known, novel in product(_pairs(False), _pairs(True)):
        key, effect = _record(known + novel)
        histories[key].add(effect)
    rows = {}
    for use in (False, True):
        result = Counter(valid=0, invalid=0, missed=0, false_rejection=0)
        for key, feasible in histories.items():
            row = dict(key)
            for harm in range(5):
                row["harmed_cases"] = harm
                for count in range(5) if use else (None,):
                    if use:
                        row.update(
                            returned_errors=count, affected_omissions=int(bool(count))
                        )
                    valid = (
                        (harm, count) in feasible
                        if use
                        else any(h == harm for h, _ in feasible)
                    )
                    result["valid" if valid else "invalid"] += 1
                    try:
                        paired_counts(
                            row, cases=4, additions=1, removals=False, returns=use
                        )
                    except ValueError:
                        if valid:
                            result["false_rejection"] += 1
                    else:
                        if not valid:
                            result["missed"] += 1
        require(
            result["valid"] + result["invalid"] == len(histories) * (25 if use else 5)
        )
        rows["with_returns" if use else "no_returns"] = result
    return dict(known=2, novel=2, distinct_bases=len(histories), rows=rows)


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, sort_keys=True))
