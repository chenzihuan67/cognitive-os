"""Exact point projection inside one complete source, with no resampling."""

from bisect import bisect_left, bisect_right
from fractions import Fraction as F
from .pulse_origin import RATE
from media_lab.portable import number, require


def edges(clock):
    require(1 <= len(clock) <= 7200)
    boundaries = [F(0)]
    for a, b, n, d in clock:
        require(number(a) and number(b) and number(n, 1) and number(d, 1))
        require(a < b and F(a * n, d) == boundaries[-1])
        boundaries.append(F(b * n, d))
    require(boundaries[-1] <= 120)
    return boundaries


def quarters(times):
    require(len(times) >= 5, "four displays required")
    marks = [
        0,
        *[bisect_left(times, times[-1] * k / 4) for k in (1, 2, 3)],
        len(times) - 1,
    ]
    require(all(a < b for a, b in zip(marks, marks[1:])), "duplicate display boundary")
    return marks


def project(clock, size, samples, marks):
    """Map a full sample to exactly one display partition, or withhold it."""
    times = edges(clock)
    require(number(size, 1) and abs(times[-1] - F(size, RATE)) <= F(1, 8))
    require(
        2 <= len(marks) <= 129
        and marks[0] == 0
        and marks[-1] == len(clock)
        and all(number(n) for n in marks)
        and all(a < b for a, b in zip(marks, marks[1:]))
    )
    limits = [times[i] for i in marks]
    require(
        len(samples) <= 4096
        and all(number(p) and p < size for p in samples)
        and samples == sorted(set(samples))
    )
    results = []
    for p in samples:
        left, right = F(p, RATE), F(p + 1, RATE)
        k = bisect_right(limits, left) - 1
        if right > limits[-1]:
            results.append(dict(sample=p, status="outside"))
        elif right > limits[k + 1]:
            results.append(dict(sample=p, status="straddle"))
        else:
            frame = bisect_right(times, left) - 1
            require(marks[k] <= frame < marks[k + 1])
            local = left - limits[k]
            results.append(
                dict(
                    sample=p,
                    status="mapped",
                    part=k,
                    local=[local.numerator, local.denominator],
                    frame=frame - marks[k],
                    display=frame,
                )
            )
    return results


def cuts(splits):
    require(type(splits) in (tuple, list) and 1 <= len(splits) <= 127)
    splits = tuple(splits)
    require(
        all(number(i, 1) and i < 7200 for i in splits)
        and tuple(sorted(set(splits))) == splits
    )
    return splits


def measure(
    owner,
    scope,
    key,
    splits,
    *,
    expires,
    allow_full_decode=False,
    expected_binding=None,
    cancel=lambda: False,
):
    """Read one complete public recording under an explicit owner grant.

    Splits are ordinal display frame starts. They do not limit permission.
    Never concatenate multiple assets, move samples, infer actions or retain PCM.
    """
    import re
    from media_lab.portable import ID, HEX, label
    from . import event_frames

    require(
        allow_full_decode is True and number(expires, 1) and callable(cancel),
        "full grant required",
    )
    require(label(scope, 64) and type(key) is str and re.fullmatch(ID, key))
    splits = cuts(splits)
    require(
        expected_binding is None
        or type(expected_binding) is str
        and re.fullmatch(HEX, expected_binding)
    )
    view = owner._view
    deadline = event_frames._Deadline(view, expires, cancel)

    def detail(clock, size, points, _checkpoint):
        return dict(
            frames=len(clock),
            samples=size,
            parts=len(splits) + 1,
            events=project(clock, size, points, (0, *splits, len(clock))),
            model_calls=0,
            committed=False,
            semantic_action_confirmed=False,
        )

    stamp, binding, report = _scan(
        view, scope, key, (splits,), deadline, expected_binding, detail, expires=expires
    )
    return dict(receipt=stamp, binding=binding, **report)


def _scan(
    view,
    scope,
    key,
    plans_to_check,
    deadline,
    expected_binding,
    summary,
    *,
    expires=None,
):
    """Run the detector once and expose only the requested owner projection."""
    from hashlib import sha256
    from media_lab import impacts
    from media_lab.portable import digest, encoded, receipt
    from . import reel

    def live():
        require(deadline() is False, "projection cancelled")

    live()
    with view.transaction() as (_, doc):
        require(
            key in doc["items"] and doc["items"][key]["scope"] == scope,
            "source or scope mismatch",
        )
        plans, rate = reel._plan(doc, [key])
        stamp = receipt(doc)
        binding = None
        if expires is not None:
            (splits,) = plans_to_check
            binding = digest(
                encoded(
                    [
                        "pulse-partitions/1",
                        view.authority,
                        stamp,
                        scope,
                        key,
                        splits,
                        expires,
                    ]
                )
            )
        require(
            expected_binding is None or binding == expected_binding, "request changed"
        )
    live()
    tracks = []

    def checkpoint():
        # A stage may finish after the owner withdrew the source. Recheck the
        # bound project as well as the caller and both expiry clocks. No user
        # callback runs inside the transaction used by current().
        live()
        require(view.current() == stamp)
        deadline.check()

    def collect(item, samples):
        require(item == key and not tracks)
        checkpoint()
        tracks.append(samples)

    proof = sha256(b"reel-yuv420p/1\n")
    stream = reel._stream(
        view, doc, plans, rate, proof, [], audio_scan=collect, primary_deadline=deadline
    )
    clock = []
    try:
        for span, _ in stream:
            # A callback can withdraw this source while returning False.
            # Do not resume the decoder until its revision is still current.
            checkpoint()
            clock.append(span)
    finally:
        stream.close()
    require(
        all(group[-1] < len(clock) for group in plans_to_check) and len(tracks) == 1,
        "outside original",
    )
    checkpoint()
    samples = tracks.pop()
    points = impacts.transients(samples)
    checkpoint()
    rows = summary(clock, len(samples), points, checkpoint)
    checkpoint()
    return stamp, binding, rows
