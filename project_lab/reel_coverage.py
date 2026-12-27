"""Owner-only projection of an ordered reel onto explicit, per-item index grants."""

from fractions import Fraction

from media_lab.portable import number, require
from . import coverage, reel


def _cut(window):
    require(type(window) in (tuple, list) and len(window) == 3)
    start, stop, rate = window
    require(number(start) and number(stop) and number(rate, 1) and start < stop)
    return Fraction(start, rate), Fraction(stop, rate)


def _project(plans, cuts, allowed):
    """Never join cuts or grants. Any ungranted portion rejects the whole request."""
    require(cuts[-1][1] <= plans[-1][1] + plans[-1][2], "outside reel")
    parts = {}
    count = 0
    for key, offset, length in plans:
        grants = [(Fraction(*a), Fraction(*b)) for a, b in allowed[key]]
        require(grants[-1][1] <= length, "outside indexed video")
        for left, right in cuts:
            start = max(left - offset, Fraction())
            stop = min(right - offset, length)
            if start >= stop:
                continue
            cursor = start
            for a, b in grants:
                if b <= cursor:
                    continue
                require(a <= cursor, "ungranted reel interval")
                end = min(stop, b)
                # Preserve both cuts even where adjacent grants meet inside a frame.
                count += 1
                require(count <= 128, "too many projected windows")
                parts.setdefault(key, []).append((cursor, end))
                cursor = end
                if cursor == stop:
                    break
            require(cursor == stop, "ungranted reel interval")
    return parts


def _terms(scope, keys, windows, grants):
    require(type(keys) in (list, tuple) and 2 <= len(keys) <= reel.MAX_PARTS)
    keys = tuple(keys)
    require(all(type(k) is str for k in keys) and len(set(keys)) == len(keys))
    _, ranges = coverage._windows(scope, grants, separate_windows=True)
    allowed = dict(ranges)
    require(set(keys) == set(allowed), "explicit grants required")
    require(type(windows) in (list, tuple) and 1 <= len(windows) <= 128)
    cuts = sorted(map(_cut, windows))
    require(
        all(x[1] <= y[0] for x, y in zip(cuts, cuts[1:])), "overlapping reel intervals"
    )
    return keys, cuts, allowed


def _selection(owner, scope, keys, windows, grants, deadline, *, frames_only):
    keys, cuts, allowed = _terms(scope, keys, windows, grants)
    view = owner._view
    with view.transaction() as (_, doc):
        items = doc["items"]
        require(
            all(k in items and items[k]["scope"] == scope for k in keys),
            "unavailable selection",
        )
        if frames_only:
            # Only the display clock places the joins. In particular, a cue
            # on an unrequested channel must not influence the choice of cuts.
            clocks = {}
            for key in keys:
                deadline.check()
                item = items[key]
                clocks[key] = dict(
                    scope=scope,
                    assets=item["assets"],
                    units=[u for u in item["units"] if u["channel"] == "frame"],
                )
            doc = dict(items=clocks)
        plans, _ = reel._plan(doc, keys)
    parts = _project(plans, cuts, allowed)
    # Use the exact same representation, expiry, identity and access checks as
    # direct grants. The public integer limits still apply at both inputs,
    # but exact differences can need more bits than either input individually.
    selection = coverage._grouped_windows(scope, parts)
    deadline.check()
    return selection


def submit(
    jobs,
    owner,
    scope,
    keys,
    windows,
    *,
    grants,
    expires,
    duration=False,
    cancel=lambda: False,
):
    """All listed keys grant metadata inspection. Only covered cuts can be counted.

    Explicit owner-side input only. No timeline, grant or file identifier is sent
    to the temporary Studio. Equivalent local selections share its revocation.
    """
    require(type(duration) is bool)
    deadline = jobs._expiry(owner, expires)
    selection = _selection(
        owner, scope, keys, windows, grants, deadline, frames_only=False
    )
    return jobs._submit(owner, selection, cancel, expiry=deadline, duration=duration)


def submit_cues(
    jobs,
    owner,
    scope,
    keys,
    windows,
    *,
    grants,
    expires,
    channel,
    compare_frames,
    allow_channel_presence=False,
    allow_frame_breakdown=False,
    allow_interior_gaps=False,
    cancel=lambda: False,
):
    """Project one explicit channel onto separate local cuts without decoding."""
    from .cue_windows import Cues

    cues = Cues(
        channel,
        compare_frames,
        allow_channel_presence,
        allow_frame_breakdown,
        allow_interior_gaps,
    )
    deadline = jobs._expiry(owner, expires)
    selection = _selection(
        owner, scope, keys, windows, grants, deadline, frames_only=True
    )
    return jobs._submit(owner, selection, cancel, expiry=deadline, cues=cues)
