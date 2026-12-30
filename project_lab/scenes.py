"""Five displayed observations per source, one vote per independent video.

Suggestions refer to a selected window. Endpoints do not authorize automatic
labelling of the interval, and the inspection never changes a project.
"""

from collections import Counter
from fractions import Fraction
from typing import NamedTuple
import unicodedata

from media_lab.decode import VIDEO
from media_lab.evidence import bounds
from media_lab.lessons import observation
from media_lab.library import independent
from media_lab.portable import digest, encoded, label, number, require
from . import indexes, rehearsal, transitions, visual


def unit(x):
    import numpy as np

    norm = np.linalg.norm(x)
    return x / norm if norm > 1e-9 else None


def feature(x):
    import numpy as np

    m = np.asarray(x, dtype="float64")
    require(m.ndim == 2 and m.shape[0] == 5 and 0 < m.shape[1] <= 4096)
    require(
        np.isfinite(m).all() and np.allclose(np.linalg.norm(m, axis=1), 1, atol=1e-5)
    )
    return m


def classifier(samples, omit=None, *, center=True):
    """Spherical source means, followed by one center per class (equal prior)."""
    import numpy as np

    by_term = {}
    for i, (name, x) in enumerate(samples):
        if i != omit:
            by_term.setdefault(name, []).append(x)
    means = [unit(np.mean(group, axis=0)) for group in by_term.values()]
    if any(x is None for x in means):
        return lambda x: None
    origin = np.mean(means, axis=0) if center else 0
    weights = [unit(x - origin) for x in means]
    if any(x is None for x in weights):
        return lambda x: None
    weights = np.stack(weights)
    labels = list(by_term)

    def choose(x):
        q = unit(x - origin)
        if q is None:
            return None
        scores = weights @ q
        high, second = scores.argsort()[-2:][::-1]
        return labels[high] if scores[high] - scores[second] > 1e-9 else None

    return choose


class _Check(NamedTuple):
    """A tentative class is internal only. Never publish it for withheld results."""

    winner: object
    reason: str | None
    changed: tuple = ()
    dissent: tuple = ()
    withheld: tuple = ()
    fragile: tuple | None = None

    def decision(self):
        return (None if self.reason else self.winner, self.reason)

    def trace(self, positions):
        if self.winner is None:
            return None
        trace = dict(
            changed_source_indexes=list(self.changed),
            withheld_source_indexes=list(self.withheld),
            dissenting_positions=[positions[i] for i in self.dissent],
        )
        if self.fragile is not None:
            trace["fragile_source_indexes"] = list(self.fragile)
        return trace


def predict(examples, targets, *, center=True, middle=False, guarded=True):
    checks = _checks(examples, targets, center=center, middle=middle, guarded=guarded)
    return [c.decision() for c in checks]


def _checks(
    examples,
    targets,
    *,
    center=True,
    middle=False,
    guarded=True,
    strict_frames=False,
    checkpoint=None,
):
    """Each example is (term, matrix, visible), each target (matrix, visible)."""
    import numpy as np

    require(type(strict_frames) is bool and (not strict_frames or guarded))
    counts = Counter(term for term, _, _ in examples)
    require(2 <= len(counts) <= 8 and min(counts.values()) >= 2 and len(examples) <= 32)
    require(1 <= len(targets) <= 32)

    def pool(m):
        return m[2] if middle else unit(np.mean(m, axis=0))

    train = [(name, pool(feature(x))) for name, x, _ in examples]
    refs = [x for _, x in train]
    if not all(ok for _, _, ok in examples):
        return [_Check(None, "blank")] * len(targets)
    if any(x is None for x in refs):
        return [_Check(None, "degenerate")] * len(targets)
    if not visual._distinct(refs):
        return [_Check(None, "duplicate")] * len(targets)

    def prepare(omit=None):
        if checkpoint is not None:
            checkpoint()
        return classifier(train, omit, center=center)

    choose = prepare()
    omissions = [prepare(i) for i in range(len(train))] if guarded else []

    def one(x, visible):
        if not visible:
            return _Check(None, "blank")
        m = feature(x)
        q = pool(m)
        if q is None:
            return _Check(None, "degenerate")
        if any(float(q @ r) > 0.99995 for r in refs):
            return _Check(None, "duplicate")
        name = choose(q)
        if name is None:
            return _Check(None, "tie")
        if not guarded:
            return _Check(name, None)
        # The pooled vote, source sensitivity and frame sensitivity are
        # distinct stages. A checkpoint can cancel the rest of this target.
        # Keep each numerical batch bounded (at most 32 sources, 5 frames).
        if checkpoint is not None:
            checkpoint()
        alternatives = [fn(q) for fn in omissions]
        changed = tuple(
            i
            for i, label in enumerate(alternatives)
            if label is not None and label != name
        )
        withheld = tuple(i for i, label in enumerate(alternatives) if label is None)
        if checkpoint is not None:
            checkpoint()
        dissent = tuple(i for i, row in enumerate(m) if choose(row) != name)
        reason = None
        if changed or withheld:
            reason = "source_sensitive"
        elif len(dissent) > 1:
            reason = "time_sensitive"
        fragile = None
        if strict_frames:
            if checkpoint is not None:
                checkpoint()
            # A stable pooled winner can hide a frame-level change. Use only
            # current references, even if a previous request had more material.
            fragile = tuple(
                i
                for i, fn in enumerate(omissions)
                if sum(fn(row) == name for row in m) < 4
            )
            if fragile and not reason:
                reason = "frame_source_sensitive"
        return _Check(name, reason, changed, dissent, withheld, fragile)

    checks = []
    for row in targets:
        # Preparing classifiers and scoring a target can each outlive the
        # host grant. Do not start even the first target on stale approval.
        if checkpoint is not None:
            checkpoint()
        checks.append(one(*row))
    return checks


def slots(units, first, last):
    return _sampling(units, first, last)["positions"]


def _sampling(units, first, last):
    """Prefer the displayed frame at each mark, then the nearest eligible midpoint."""
    require(number(first) and number(last) and first + 4 <= last < len(units))
    window = units[first : last + 1]
    require(all(u["channel"] == "frame" for u in window))
    require(all(u["span"][2:] == window[0]["span"][2:] for u in window), "mixed clocks")
    clock = [bounds(u) for u in window]
    require(
        all(a < b for a, b in clock)
        and all(a[1] <= b[0] for a, b in zip(clock, clock[1:]))
    )
    begin, end = clock[0][0], clock[-1][1]
    left = 0
    selected = []
    hit = []
    for i in range(5):
        when = begin + (end - begin) * Fraction(2 * i + 1, 10)
        j = min(
            range(left, len(clock) - 4 + i),
            key=lambda n: (
                not (clock[n][0] <= when < clock[n][1]),
                abs(sum(clock[n]) / 2 - when),
            ),
        )
        hit.append(clock[j][0] <= when < clock[j][1])
        selected.append(first + j)
        left = j + 1
    return dict(
        window=[first, last],
        window_spans=[units[first]["span"], units[last]["span"]],
        positions=selected,
        spans=[units[n]["span"] for n in selected],
        displayed_at_mark=hit,
    )


def _alternate(units, proof):
    """Pick a second, disjoint target set without extending the original window."""
    first, last = proof["window"]
    start = bounds(units[first])[0]
    width = (bounds(units[last])[1] - start) / 5
    used = set(proof["positions"])
    bins = [[] for _ in range(5)]
    for i in range(first, last + 1):
        if i in used:
            continue
        offset = sum(bounds(units[i])) / 2 - start
        slot = offset // width
        bins[slot].append((abs(offset - (slot * width + width / 2)), i))
    if not all(bins):
        return None
    positions = [min(group)[1] for group in bins]
    return dict(positions=positions, spans=[units[i]["span"] for i in positions])


def _cross_vote(primary, other):
    """An additional set can only withhold. Never return either blocked guess."""
    if primary["status"] != "suggestion":
        return primary
    if other is None:
        return dict(status="insufficient", reason="missing_alternate_frames")
    if other["status"] != "suggestion" or primary["text"] != other["text"]:
        return dict(status="insufficient", reason="sample_sensitive")
    return primary


def _rows(source, teach, seen, *, minimum=None):
    if minimum is None:
        minimum = 4 if teach else 1
    require(type(source) is list and minimum <= len(source) <= 32)
    out = []
    for entry in source:
        require(type(entry) in (tuple, list))
        fields = tuple(entry)
        require(len(fields) == (5 if teach else 3))
        k = fields[0]
        require(label(k, 32) and k not in seen, "one window per source")
        seen.add(k)
        if teach:
            _, a, ra, b, rb = fields
            require(number(ra, 1) and number(rb, 1))
        else:
            _, a, b = fields
            ra = rb = 0
        require(number(a) and number(b) and b >= a + 4)
        out.append((k, a, ra, b, rb))
    return out


def _requests(examples, targets):
    seen = set()
    return sorted(_rows(examples, True, seen)), _rows(targets, False, seen)


def _term(units, a, ra, b, rb, canon):
    histories = [u["history"] for u in units[a : b + 1]]
    require(len(histories[0]) == ra and len(histories[-1]) == rb, "stale endpoints")
    values = [h[-1]["value"] for h in histories if h]
    if not ra:
        require(not values, "already reviewed")
        return None
    text = values[0]
    require(
        label(text, 80) and text.strip() == text and all(v == text for v in values),
        "conflicting window",
    )
    key = unicodedata.normalize("NFKC", text).casefold()
    require(canon.setdefault(key, text) == text, "ambiguous labels")
    return text


def _observations(
    db,
    doc,
    scope,
    profiles,
    requests,
    *,
    cross_sample=False,
    selected=None,
    check=None,
    selected_vectors=None,
):
    import numpy as np

    if selected is None:
        require(selected_vectors is None)
        state = indexes.snapshot(db, doc)
        dims = []
        for ident in profiles:
            info = state["profiles"].get(ident)
            require(info and info["status"] == "ready", "incomplete index")
            dims.append(info["dimension"])
    else:
        require(not cross_sample and callable(check) and selected_vectors is not None)
        state = selected
        dims = [state["dimensions"][ident] for ident in profiles]

    def read(key, n, profile, dim):
        if check is not None:
            check()
        if selected is not None:
            # Trial snapshots already verified the selected index rows. A
            # different slot must not fall through to a fresh cache query.
            raw = selected_vectors.get((key, n, profile))
            require(
                type(n) is int and raw is not None and len(raw) == dim * 4,
                "unselected lesson observation",
            )
            return np.frombuffer(raw, dtype="<f4")
        return observation(db, doc, scope, key, n, profile, dim)[1]

    keys = [row[0] for row in requests]
    require(
        len(independent(doc, keys[0], "frame", keys[1:])) == len(keys) - 1,
        "related sources",
    )
    canon = {}
    rows = []
    for k, a, ra, b, rb in requests:
        item = doc["items"][k]
        asset = item["assets"][0]
        require(
            item["scope"] == scope and asset["kind"] in VIDEO,
            "wrong scope or medium",
        )
        units = item["units"]
        proof = dict(item=k, **_sampling(units, a, b))
        picks = proof["positions"]
        if cross_sample and not ra:
            proof["alternate"] = _alternate(units, proof)
            if proof["alternate"] is not None:
                picks = picks + proof["alternate"]["positions"]
        name = _term(units, a, ra, b, rb, canon)
        vectors = [
            np.stack([read(k, n, p, d) for n in picks])
            for p, d in zip(profiles, dims, strict=True)
        ]
        units_used = [units[n] for n in picks]
        rows.append((name, vectors, proof, (asset, units_used)))
    return state, rows


def _read(
    view,
    scope,
    profiles,
    refs,
    checks,
    strict_frames,
    expected_binding,
    cross_sample=False,
):
    with view.transaction() as (db, doc):
        state, rows = _observations(
            db, doc, scope, profiles, refs + checks, cross_sample=cross_sample
        )
        generation = indexes.review_generation(db)
        proofs = [p for _, _, p, _ in rows]
        mode = "scene-review/4/strict-frames" if strict_frames else "scene-review/4"
        if cross_sample:
            mode += "/cross-sample-1"
        binding = digest(
            encoded(
                [
                    mode,
                    generation,
                    scope,
                    state["inventory"],
                    profiles,
                    refs,
                    checks,
                    proofs,
                ]
            )
        )
        if expected_binding is not None:
            require(binding == expected_binding, "request changed")
        # Refuse a stale replay before opening any of the original videos.
        material = [
            (name, vectors, (asset, view.asset(db, asset), selected))
            for name, vectors, _, (asset, selected) in rows
        ]
        return state, generation, binding, proofs, material


def suggest(
    view,
    scope,
    first,
    second,
    examples,
    targets,
    *,
    expected_binding=None,
    strict_frames=False,
    cross_sample=False,
):
    require(type(strict_frames) is bool and type(cross_sample) is bool)
    require(label(scope, 64) and first != second)
    profiles = [indexes._hex(first), indexes._hex(second)]
    refs, checks = _requests(examples, targets)
    state, generation, binding, proofs, rows = _read(
        view,
        scope,
        profiles,
        refs,
        checks,
        strict_frames,
        expected_binding,
        cross_sample,
    )

    def checkpoint():
        # The views already bind revision and authority. Retirement need not
        # change either. Never hold the transaction while decoding or voting.
        with view.transaction() as (db, _):
            require(
                indexes.review_generation(db) == generation,
                "inventory changed (index retired during review)",
            )

    checked = []
    for term, vectors, media in rows:
        checkpoint()
        checked.append((term, vectors, transitions.usable(*media)))

    def votes(i):
        support = [(name, v[i], ok) for name, v, ok in checked[: len(refs)]]
        queries = [(v[i], ok) for _, v, ok in checked[len(refs) :]]
        checkpoint()
        primary = _checks(
            support,
            [(m[:5], ok) for m, ok in queries],
            strict_frames=strict_frames,
            checkpoint=checkpoint,
        )
        additional = [
            (j, m[5:], ok) for j, (m, ok) in enumerate(queries) if len(m) == 10
        ]
        extra = {}
        if additional:
            checkpoint()
            values = _checks(
                support,
                [(m, ok) for _, m, ok in additional],
                strict_frames=strict_frames,
                checkpoint=checkpoint,
            )
            extra = {v[0]: c for v, c in zip(additional, values, strict=True)}
        return primary, extra

    left, extra_left = votes(0)
    right, extra_right = votes(1)
    checkpoint()
    results = []
    for j, (proof, x, y) in enumerate(
        zip(proofs[len(refs) :], left, right, strict=True)
    ):
        vote = rehearsal._consensus(x.decision(), y.decision())
        if cross_sample:
            other = None
            if proof["alternate"] is not None:
                other = rehearsal._consensus(
                    extra_left[j].decision(), extra_right[j].decision()
                )
            vote = _cross_vote(vote, other)
        if x.reason or y.reason:
            vote["blocked_by"] = [x.reason, y.reason]
        vote["review"] = [c.trace(proof["positions"]) for c in (x, y)]
        vote["center_agreement"] = (
            None if x.winner is None or y.winner is None else x.winner == y.winner
        )
        results.append(dict(**proof, confirmed=False, **vote))
    require(
        indexes.inspect(view, expected_review=generation) == state,
        "inventory changed during scene review",
    )
    return dict(
        receipt=state["receipt"],
        inventory=state["inventory"],
        profiles=profiles,
        binding=binding,
        references=refs,
        sources=proofs[: len(refs)],
        results=results,
        model_calls=0,
        committed=False,
    )
