"""Retrospective sign and source checks on the public endpoint snapshots. No inference."""

import argparse
import json
from pathlib import Path

from media_lab.portable import digest, require
from . import state_media as media, state_score as study
from .transitions import _delta, compare


def assess(support, tests):
    """Every query has been oriented by the grader. Only used for retrospective scoring."""
    import numpy as np

    n = len(support)
    require(4 <= n <= 12 and 0 < len(tests) <= 64 and len(tests) % 2 == 0)

    def nonzero(group):
        rows = [_delta(p)[1] for p in group]
        require(
            all(r is not None for r in rows),
            "orientation undefined for unchanged vectors",
        )
        return np.stack(rows)

    q = nonzero(tests)
    x = nonzero(support)
    require(q.ndim == x.ndim == 2 and q.shape[1] == x.shape[1])
    # Exhaust the sign choices of entire demonstration sources, not individual frames.
    signs = 1 - 2 * ((np.arange(2**n)[:, None] >> np.arange(n)) & 1)
    signed = signs @ (x.astype(float) @ q.astype(float).T)
    correct = signed > 0
    per_clip = correct.reshape(2**n, -1, 2)
    both = per_clip.all(axis=2).sum(axis=1)
    counts = correct.sum(axis=1)
    current = np.array([compare(p, support)[0] == 0 for p in tests])
    require(
        np.array_equal(current, correct[0]), "near-zero decision changed with precision"
    )
    forced = []
    guarded = []
    became = []
    before = [compare(p, support)[:2] for p in tests]
    for i in range(n):
        kept = support[:i] + support[i + 1 :]
        after = [compare(p, kept)[:2] for p in tests]
        forced.append(sum(a != b for (a, _), (b, _) in zip(before, after, strict=True)))
        guarded.append(
            sum(
                blocked is None and (other is not None or b != a)
                for (a, blocked), (b, other) in zip(before, after, strict=True)
            )
        )
        became.append(
            sum(
                blocked is not None and other is None
                for (_, blocked), (_, other) in zip(before, after, strict=True)
            )
        )
    loo = [
        compare(p, support[:i] + support[i + 1 :])[:2] for i, p in enumerate(support)
    ]
    return dict(
        references=n,
        queries=len(tests),
        correct=int(counts[0]),
        paired=int(both[0]),
        source_orientations=2**n,
        as_good_or_better=int((counts >= counts[0]).sum()),
        paired_as_good_or_better=int((both >= both[0]).sum()),
        held_out_support_correct=sum(p == 0 for p, _ in loo),
        held_out_support_returned=sum(reason is None for _, reason in loo),
        one_removed=dict(
            max_changed=max(forced),
            calls_changed=sum(forced),
            guarded_lost=sum(guarded),
            guarded_gained=sum(became),
        ),
        model_calls=0,
    )


def run(data, out):
    sig = media.method()
    rows = {k: media.load(out / (k + ".json"), [sig, k]) for k in media.plan()}
    groups = study.split()
    labels = study.gold(data)
    result = {}
    for tag in media.TAGS:
        for task in study.LABELS:
            support = []
            tests = []
            for k, g in sorted(groups.items()):
                if g["task"] != task or rows[k]["mismatch"]:
                    continue
                v = [
                    media.restore(x, 512 if tag == "openclip32" else 768)
                    for x in rows[k]["features"][tag]
                ]

                def orient(i):
                    a, b = v[2 * i : 2 * i + 2]
                    return (a, b) if labels[k][i] == 0 else (b, a)

                if g["group"] == "learn":
                    support.append(
                        orient(int(digest(("example/" + k).encode())[-1], 16) % 2)
                    )
                else:
                    tests.extend([orient(0), orient(1)])
            result[tag + "_" + task] = assess(support, tests)
    return result


if __name__ == "__main__":
    from .xclip import confine

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    confine()
    print(json.dumps(run(args.data, args.out), indent=2))
