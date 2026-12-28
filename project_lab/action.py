"""Review two explicit alternatives in one time interval. Never write a lesson."""

from fractions import Fraction
from math import isfinite
from typing import Protocol

from media_lab.align import _cover
from media_lab.decode import VIDEO, video
from media_lab.evidence import bounds
from media_lab.live import bind_encoder, checked, source_check
from media_lab.portable import number, receipt, require, label

CHOICES = {
    "impact": ("clapping hands", "hitting an object with something"),
    "direction": ("opening something", "closing something"),
    "contact": ("clapping hands", "pretending to clap hands"),
}
COUNT = 8


class Encoder(Protocol):
    identity: str

    def score(self, frames: tuple, prompts: tuple[str, str]) -> tuple[float, float]:
        """Take ordered RGB images and return two raw comparable scores."""


def clock(blob, *, checkpoint=lambda: None):
    return [span for span, _ in checked(video(blob, continuous=True), checkpoint)]


def indices(spans, window):
    """Sample display time, never average FPS. Check the complete presentation clock."""
    a, b = window
    require(isinstance(a, Fraction) and isinstance(b, Fraction) and 0 <= a < b <= 120)
    coverage = _cover(spans, window)
    targets = [a + (b - a) * Fraction(2 * i + 1, 2 * COUNT) for i in range(COUNT)]
    mid = (a + b) / 2
    where = []
    center = None
    for n, span in enumerate(spans):
        left, right = bounds({"span": span})
        if left <= mid < right:
            center = n
        while len(where) < COUNT and left <= targets[len(where)] < right:
            where.append(n)
    require(len(where) == COUNT and center is not None)
    return coverage, where, center


def sample(blob, spans, window, *, checkpoint=lambda: None):
    import numpy as np

    coverage, where, center = indices(spans, window)
    info = dict(
        coverage=coverage, samples=[spans[i] for i in where], middle=spans[center]
    )
    if len(set(where)) != COUNT:
        return dict(info, reason="few_distinct_frames"), None
    lookup = {spans[i][0]: i for i in set(where + [center])}
    selected = {}
    for span, frame in checked(video(blob, targets=set(lookup)), checkpoint):
        n = lookup[span[0]]
        require(spans[n] == span and n not in selected)
        selected[n] = frame.to_image().convert("RGB")
    require(len(selected) == len(lookup))
    frames = tuple(selected[i] for i in where)
    # Flat fields (including fades) and identical views are uninformative controls.
    tiny = np.stack(
        [np.asarray(im.resize((32, 32)), dtype=np.float32) for im in frames]
    )
    if (tiny.std(axis=(1, 2)).mean(axis=1) >= 3).sum() < 2:
        return dict(info, reason="blank"), None
    if np.abs(np.diff(tiny, axis=0)).mean(axis=(1, 2, 3)).max() < 1:
        return dict(info, reason="still"), None
    return info, (frames, selected[center])


def compare(model: Encoder, views, task, *, checkpoint=lambda: None):
    """Run forward, repeated true midpoint and reversed sequences independently."""
    require(task in CHOICES and label(model.identity, 256))
    prompts = tuple("a video of a person " + x for x in CHOICES[task])
    frames, middle = views
    require(type(frames) is tuple and len(frames) == COUNT)

    def run(items):
        batch = tuple(im.copy() for im in items)
        checkpoint()
        scores = model.score(batch, prompts)
        require(
            type(scores) is tuple
            and len(scores) == 2
            and all(type(s) is float and isfinite(s) and abs(s) < 1e6 for s in scores)
        )
        a, b = scores
        choice = None if a == b else int(b > a)
        return dict(scores=list(scores), choice=choice)

    return dict(
        forward=run(frames), static=run((middle,) * COUNT), reverse=run(frames[::-1])
    )


def contrast(result, task):
    """Even a change in ranking is only a reason to inspect the original clip."""
    pick = result["forward"]["choice"]
    still = result["static"]["choice"]
    backwards = result["reverse"]["choice"]
    if pick is None:
        return "tie"
    if task == "direction" and backwards != 1 - pick:
        return "order_not_demonstrated"
    if still == pick or still is None:
        return "static_not_excluded"
    return "inspect"


def review(view, key, start_ms, end_ms, task, make_model):
    require(
        task in CHOICES
        and number(start_ms)
        and number(end_ms)
        and start_ms < end_ms <= 120000
    )
    with view.transaction() as (db, doc):
        token = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in VIDEO)
        blob = view.asset(db, asset)
    window = Fraction(start_ms, 1000), Fraction(end_ms, 1000)
    checkpoint = source_check(view, token)
    checkpoint()
    spans = clock(blob, checkpoint=checkpoint)
    info, frames = sample(blob, spans, window, checkpoint=checkpoint)
    if frames is not None:
        require(view.current() == token, "stale video")
        model = make_model()
        checkpoint()
        identity, active = bind_encoder(model, checkpoint)
        result = compare(model, frames, task, checkpoint=active)
        active()
        info.update(encoder=identity, comparison=result, reason=contrast(result, task))
    require(view.current() == token, "stale video")
    return dict(
        info,
        item=key,
        receipt=token,
        task=task,
        alternatives=list(CHOICES[task]),
        window_ms=[start_ms, end_ms],
        committed=False,
        verified=False,
    )
