"""Owner-only comparison of explicitly selected events against current scene examples."""

from collections import Counter
import re

from media_lab import decode, vision
from media_lab.evidence import bounds
from media_lab.library import independent
from media_lab.portable import HEX, ID, digest, encoded, label, require
from . import event_frames, indexes, rehearsal, scenes, transitions
from .reel import _plan, _ratio


def _distinct_evidence(pairs):
    """Reject equivalent cosine evidence even across different vector spaces.

    Matching on the selected examples is enough to abstain. Different
    similarities do not prove that the encoders make independent mistakes.
    """
    import numpy as np

    def gram(i):
        x = np.concatenate([scenes.feature(pair[i]) for pair in pairs])
        x = x / np.linalg.norm(x, axis=1, keepdims=True)
        return x @ x.T

    require(
        not np.allclose(gram(0), gram(1), rtol=0, atol=1e-6),
        "equivalent example features",
    )


def _veto(support, controls):
    """Only withhold existing answers. No fit, relabel or fallback to other sources."""

    def pool(vectors):
        return [scenes.unit(scenes.feature(m).mean(axis=0)) for m in vectors]

    positives = [(name, pool(v)) for name, v, _ in support]
    reviewed = [(name, pool(v)) for name, v, _ in controls]
    require(
        all(clear for _, _, clear in controls)
        and all(x is not None for _, pair in reviewed for x in pair),
        "unusable challenge",
    )

    def check(vote, vectors):
        if vote["status"] != "suggestion":
            return vote
        label = vote["text"]
        for slot, q in enumerate(pool(vectors)):
            # A base suggestion already passed visibility and norm checks.
            nearest = max(
                float(q @ pair[slot]) for name, pair in positives if name == label
            )
            if any(
                name != label and float(q @ pair[slot]) >= nearest - 1e-9
                for name, pair in reviewed
            ):
                return dict(status="insufficient", reason="review_conflict")
        return vote

    return check


def _prepare(
    view,
    scope,
    key,
    windows,
    refs,
    controls,
    profiles,
    expected,
    deadline,
    cross_sample,
):
    with view.transaction() as (db, doc):
        sources = [r[0] for r in refs + controls]
        require(all(k in doc["items"] for k in [key, *sources]), "missing source")
        item = doc["items"][key]
        require(item["scope"] == scope, "wrong purpose")
        require(
            len(independent(doc, key, "frame", sources)) == len(sources),
            "related sources",
        )
        plans, _ = _plan(doc, [key])
        require(all(b <= plans[0][2] for _, b in windows), "event outside video")
        frames = [u for u in item["units"] if u["channel"] == "frame"]
        for u in frames:
            if u["history"]:
                start, stop = bounds(u)
                require(
                    all(b <= start or stop <= a for a, b in windows), "already reviewed"
                )
        state, rows = scenes._observations(db, doc, scope, profiles, refs + controls)
        teachers = rows[: len(refs)]
        counts = Counter(r[0] for r in teachers)
        require(
            2 <= len(counts) <= 8 and min(counts.values()) >= 2,
            "independent examples required",
        )
        generation = indexes.review_generation(db)
        binding = digest(
            encoded(
                [
                    "owner-event-review/2/strict-frames",
                    view.authority,
                    generation,
                    state["inventory"],
                    profiles,
                    scope,
                    key,
                    refs,
                    [[_ratio(a), _ratio(b)] for a, b in windows],
                    *deadline.binding,
                    *(["early-grid/1"] if cross_sample else []),
                    *([["challenges/1", controls]] if controls else []),
                ]
            )
        )
        require(expected is None or binding == expected, "request changed")
        _distinct_evidence([vectors for _, vectors, _, _ in teachers])
        deadline.check()
        asset = item["assets"][0]
        return (
            state,
            generation,
            binding,
            rows,
            asset,
            [u["span"] for u in frames],
            view.asset(db, asset),
        )


def _encode(asset, blob, good, encoders, guard):
    """Replay only complete sets. Overlapping windows share one encoding per PTS."""
    spans = sorted({tuple(s) for event in good for s in event["spans"]})
    units = [dict(channel="frame", span=list(s)) for s in spans]
    evidence = {}
    guard()
    for n, picture in decode.frames(asset, blob, units):
        rgb = picture.convert("RGB")
        stamp = event_frames._rgb(*rgb.size, rgb.tobytes())
        visible = max(hi - lo for lo, hi in rgb.getextrema()) > 4
        vectors = []
        for encoder in encoders:
            guard()
            vectors.append(
                vision.normalized(encoder.image(rgb.copy()), encoder.dimension)
            )
        # Advancing the iterator can consume the entire remaining video, even
        # after the last selected frame. Check the last encoder's return first.
        guard()
        evidence[spans[n]] = stamp, visible, vectors
    require(len(evidence) == len(spans), "missing event frame")
    targets = []
    for row in good:
        selected = [evidence[tuple(s)] for s in row["spans"]]
        stamp = event_frames._summary(
            [(s, x[0]) for s, x in zip(row["spans"], selected, strict=True)]
        )
        require(stamp == row["digest"], "event pixels changed")
        targets.append(
            (
                list(zip(*(r[2] for r in selected), strict=True)),
                all(x[1] for x in selected),
            )
        )
    return targets, len(spans) * len(encoders)


def suggest(
    view,
    scope,
    key,
    events,
    encoders,
    examples,
    *,
    allow_full_decode,
    expires,
    allow_local_encode,
    challenges,
    cross_sample,
    expected_binding,
    cancel,
):
    """Encoders are trusted local code. Never construct one from an untrusted request."""
    require(
        allow_full_decode is True and allow_local_encode is True,
        "owner authorization required",
    )
    require(label(scope, 64) and type(key) is str and re.fullmatch(ID, key))
    require(
        expected_binding is None
        or type(expected_binding) is str
        and re.fullmatch(HEX, expected_binding)
    )
    cancel = event_frames._Deadline(view, expires, cancel)
    windows = event_frames._windows(events)
    require(type(cross_sample) is bool, "invalid event sampling mode")
    require(len(windows) * (2 if cross_sample else 1) <= 32, "review budget")
    seen = {key}
    refs = sorted(scenes._rows(examples, True, seen))
    controls = (
        []
        if challenges is None
        else sorted(scenes._rows(challenges, True, seen, minimum=1))
    )
    require(len(refs) + len(controls) <= 32, "combined source budget")
    profiles = [vision.profile(e) for e in encoders]
    require(len(profiles) == len(set(profiles)) == 2, "two different encoders required")

    def checkpoint():
        require(cancel() is False, "event review cancelled")
        require(profiles == [vision.profile(e) for e in encoders], "encoder changed")

    checkpoint()
    state, generation, binding, rows, asset, indexed, blob = _prepare(
        view,
        scope,
        key,
        windows,
        refs,
        controls,
        profiles,
        expected_binding,
        cancel,
        cross_sample,
    )

    def check_source():
        with view.transaction() as (db, _):
            require(
                indexes.review_generation(db) == generation,
                "index retired during review",
            )

        cancel.check()

    def guard():
        checkpoint()
        check_source()

    check_source()
    decoded, sampled = event_frames._observe(
        blob,
        indexed,
        windows,
        cancel,
        cross_sample=cross_sample,
        check_source=check_source,
    )
    good = [r for r in sampled if r["status"] == "sampled"]
    results = [dict(r, confirmed=False) for r in sampled]
    calls = 0
    if good:
        support = []
        for name, vectors, _, (source, units) in rows:
            checkpoint()
            with view.transaction() as (db, _):
                require(
                    indexes.review_generation(db) == generation,
                    "index retired during review",
                )
                cancel.check()
                data = view.asset(db, source)
            check_source()
            support.append((name, vectors, transitions.usable(source, data, units)))
            del data
        veto = None
        if controls:
            support, reviewed = support[: len(refs)], support[len(refs) :]
            veto = _veto(support, reviewed)
        # Encode each presentation time only once, even across overlapping events.
        batches = good + [r["alternate"] for r in good] if cross_sample else good
        targets, calls = _encode(asset, blob, batches, encoders, guard)

        def vote(i):
            guard()
            return scenes._checks(
                [(name, v[i], ok) for name, v, ok in support],
                [(v[i], ok) for v, ok in targets],
                strict_frames=True,
                checkpoint=guard,
            )

        decisions = []
        for left, right, (vectors, _) in zip(vote(0), vote(1), targets, strict=True):
            guard()
            decision = rehearsal._consensus(left.decision(), right.decision())
            if veto:
                decision = veto(decision, vectors)
            if left.reason or right.reason:
                decision["blocked_by"] = [left.reason, right.reason]
            decisions.append(decision)

        valid = (row for row in results if row["status"] == "sampled")
        for i, row in enumerate(valid):
            decision = decisions[i]
            if cross_sample:
                # Expose only the second timing/pixel proof, never its label.
                decision = scenes._cross_vote(decision, decisions[i + len(good)])
            row.update(decision)
    checkpoint()
    require(
        indexes.inspect(view, expected_review=generation) == state,
        "inventory changed during event review",
    )
    cancel.check()
    return dict(
        receipt=state["receipt"],
        inventory=state["inventory"],
        binding=binding,
        profiles=profiles,
        references=refs,
        **({"challenges": controls} if controls else {}),
        item=key,
        decoded=decoded,
        encoder_calls=calls,
        results=results,
        committed=False,
    )
