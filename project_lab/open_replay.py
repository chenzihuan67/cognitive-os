"""Read-only comparison of fixed public features with and without reviewed negatives."""

import argparse
from bisect import bisect_left
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, require
from . import guard, indexes, rehearsal, visual
from .perception_trial import plan, load, binding, fingerprint
from .open_trial import PIN, TAGS, BANKS, KNOWN, catalog, split, opened, confine

PROFILES = (
    "ed78d71d7cb220e6c3524c9af723a28a0093f3b8cbf819f41df2abba7580cf83",
    "a062bce4a0c272cc8daa27ab2f07f0b6e10fa6bf3851a2b3ca16ab39c4646bad",
)


def pick(scores):
    best = max(scores)
    if scores.count(best) != 1:
        return None
    i = scores.index(best)
    return KNOWN[i] if i < len(KNOWN) else None


def reference(source):
    method = fingerprint("place")
    names = plan()["groups"]["comparison"]
    require(len(names) == len(set(names)) == 30)
    rows = [
        load(source / (name + "-place.json"), binding(method, "comparison", name))
        for name in names
    ]
    return {
        tag: [sorted(row[tag]["mean"][i] for row in rows) for i in range(4)]
        for tag in TAGS
    }


def controls(positive, tests, slot, words, reference):
    base = guard.centers([(name, v[slot]) for name, v, _ in positive])[0]
    text = [(words @ v[slot]).tolist() for v, _ in tests]
    return dict(
        center=[guard.rank(v[slot], base) for v, _ in tests],
        original=[x for x, _ in rehearsal._predict(positive, tests, slot)],
        prompts=[pick(t) for t in text],
        relative=[
            pick(
                [
                    bisect_left(row, value)
                    for row, value in zip(reference, t, strict=True)
                ]
            )
            for t in text
        ],
    )


def predict(work, ref):
    import numpy as np

    owner, saved = opened(work)
    ids = saved["ids"]
    items = catalog()
    groups, queries = split(items)
    with owner._view.transaction() as (db, doc):
        before = indexes.snapshot(db, doc)
        generation = indexes.review_generation(db)
        require(set(ids.values()) == set(doc["items"]) and len(doc["items"]) == 96)
        for k, uid in ids.items():
            item = doc["items"][uid]
            require(
                item["scope"] == "open" and item["assets"][0]["sha"] == items[k]["sha"]
            )
            expected = [] if k in queries else [items[k]["group"]]
            require([r["value"] for r in item["units"][0]["history"]] == expected)
    words = []
    for tag, ident in zip(TAGS, PROFILES, strict=True):
        values = load(work / (tag + ".json"), [PIN, ident, saved["head"]])
        x = np.frombuffer(bytes.fromhex(values["f32"]), dtype="<f4").reshape(4, -1)
        require(
            x.shape == (4, before["profiles"][ident]["dimension"])
            and np.isfinite(x).all()
        )
        words.append(x)

    def refs(labels):
        return [(ids[k], 0, 1) for label in labels for k in groups[label]]

    pos = refs(KNOWN)
    preds = {tag: {} for tag in TAGS}
    for start in range(0, len(queries), 24):
        targets = [(ids[k], 0) for k in queries[start : start + 24]]
        refs_all = pos + refs(BANKS[0]) + refs(BANKS[1])
        status, current, rows = rehearsal._read(
            owner._view,
            PROFILES,
            refs_all,
            [(k, n, 0) for k, n in targets],
            pending=True,
        )
        require(before == status and current == generation)
        checked = [
            (term, vectors, visual._check_image(*media))
            for term, vectors, media in rows
        ]
        positive = checked[:8]
        tests = [(v, ok) for _, v, ok in checked[24:]]
        local = {}
        for slot, tag in enumerate(TAGS):
            local[tag] = controls(positive, tests, slot, words[slot], ref[tag])
            for i in range(2):
                outside = checked[8 + 8 * i : 16 + 8 * i]
                local[tag]["reject" + str(i)] = [
                    x for x, _ in guard.predict(positive, outside, tests, slot)
                ]
            for m, values in local[tag].items():
                preds[tag].setdefault(m, []).extend(values)
        for i, bank in enumerate(BANKS):
            actual = owner.guard_lessons(*PROFILES, pos, refs(bank), targets)
            require(not actual["committed"] and actual["model_calls"] == 0)
            for r, a, b in zip(
                actual["results"],
                *(local[tag]["reject" + str(i)] for tag in TAGS),
                strict=True,
            ):
                require(r.get("text") == (a if a == b else None) and not r["confirmed"])
    require(before == indexes.inspect(owner._view, expected_review=generation))
    first, second = preds.values()
    preds["agreement"] = {
        m: [a if a == b else None for a, b in zip(v, second[m], strict=True)]
        for m, v in first.items()
    }
    return preds, queries


def counts(values, truth):
    outcome = rehearsal._grade([(p, None) for p in values], truth, set(KNOWN))
    return dict(
        total=outcome["counts"],
        by_group={
            k: dict(
                Counter(
                    r["outcome"]
                    for r, t in zip(outcome["cases"], truth, strict=True)
                    if t == k
                )
            )
            for k in sorted(set(truth))
        },
    )


def effects(ids, truth, rows):
    """Show paired losses and gains even when aggregate scores look the same."""

    def classify(values):
        return rehearsal._grade([(p, None) for p in values], truth, set(KNOWN))

    old = classify(rows["original"])
    return {
        name: {
            k: [ids[i] for i in indexes]
            for k, indexes in rehearsal.effects(old, classify(values)).items()
        }
        for name, values in rows.items()
        if name != "original"
    }


def run(work, prior):
    ref = reference(prior)
    pred, ids = predict(work, ref)
    checksum = digest(encoded([ids, pred]))
    items = catalog()
    truth = [items[k]["group"] for k in ids]
    require(Counter(truth) == {k: 12 for k in (*KNOWN, *BANKS[0], *BANKS[1])})
    return dict(
        samples=PIN,
        profiles=PROFILES,
        banks=BANKS,
        reference=digest(encoded(ref)),
        predictions=checksum,
        model_calls=0,
        owner_matches=len(ids) * len(BANKS),
        comparisons=effects(ids, truth, pred["agreement"]),
        results={
            tag: {m: counts(values, truth) for m, values in rows.items()}
            for tag, rows in pred.items()
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("prior", type=Path)
    args = parser.parse_args()
    confine()
    print(json.dumps(run(args.work, args.prior), indent=2))
