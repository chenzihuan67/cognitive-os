"""Cross-check an action contrast against sound in the same time interval. No label writes."""

from fractions import Fraction
from math import ceil

from media_lab import decode, impacts
from media_lab.portable import receipt, require
from . import action

RATE = 16000
SUPPORTED = ("impact", "contact")


def crop(samples, start, end, make_sound=None):
    """Only samples in the requested half-open interval reach flux and score functions."""
    require(
        isinstance(start, Fraction)
        and isinstance(end, Fraction)
        and 0 <= start < end <= 120
    )
    a, b = ceil(start * RATE), ceil(end * RATE)
    if a >= b or b > len(samples):
        return {"state": "missing_coverage"}
    audio = samples[a:b].copy()
    peaks = impacts.transients(audio)
    model = make_sound() if peaks and make_sound is not None else None
    values, calls = impacts.scores(audio, peaks, model)
    records = [{"sample": p + a, "clapping_score": values.get(p)} for p in peaks]
    return dict(
        state="measured",
        sample_rate=RATE,
        span=[a, b],
        events=records,
        windows=calls,
        encoder=model.identity if model is not None else None,
    )


def cue(sound):
    if sound["state"] != "measured":
        return False
    return any(
        x["clapping_score"] is not None and x["clapping_score"] >= 0.1
        for x in sound["events"]
    )


def relation(pick, sound):
    """Absence, disagreement and agreement cannot identify the source of a sound."""
    if not cue(sound):
        return "no_support"
    if pick is None:
        return "sound_only"
    return "coincident" if pick == 0 else "conflict"


def review(view, comparison, make_sound):
    key = comparison["item"]
    token = comparison["receipt"]
    require(comparison["task"] in SUPPORTED)
    with view.transaction() as (db, doc):
        require(receipt(doc) == token, "stale contrast")
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in decode.VIDEO)
        blob = view.asset(db, asset)
    with decode.opened(blob, "mov") as container:
        has_sound = bool(container.streams.audio)
    if has_sound:
        samples = decode.waveform(blob, asset["kind"])
        clock = action.clock(blob)
        start, end = (Fraction(t, 1000) for t in comparison["window_ms"])
        data = crop(samples, start, end, make_sound)
        events = data.get("events", [])
        refs = impacts.link(clock, len(samples), [e["sample"] for e in events])
        for event, ref in zip(events, refs, strict=True):
            require(ref["index"] is not None)
            event.update(ref)
    else:
        data = dict(state="no_audio_stream")
    require(view.current() == token, "stale contrast")
    pick = comparison.get("comparison", {}).get("forward", {}).get("choice")
    return dict(comparison, sound=data, sound_relation=relation(pick, data))
