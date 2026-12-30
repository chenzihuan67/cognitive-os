"""Transient evidence on the exact display clock. Optional local clap score, no transcription."""

from bisect import bisect_right
from fractions import Fraction
import math

from .decode import video, waveform
from .live import bind_encoder, checked, source_check
from .portable import digest, number, read, receipt, require
from .evidence import bounds


class YamNet:
    """Only the public MediaPipe audio classifier export. The sole returned class is Clapping."""

    identity = "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf"

    def __init__(self, path):
        data = read(path, 4126810)
        require(
            len(data) == 4126810 and digest(data) == self.identity,
            "unexpected audio model",
        )
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        self.runtime = Interpreter(model_content=data, num_threads=1)
        self.runtime.allocate_tensors()
        (x,) = self.runtime.get_input_details()
        (y,) = self.runtime.get_output_details()
        require(
            x["dtype"] == y["dtype"] == np.float32
            and tuple(x["shape"]) == (15600,)
            and tuple(y["shape"]) == (1, 521)
        )
        self.input = x["index"]
        self.output = y["index"]

    def clapping(self, window):
        import numpy as np

        # Bandlimited resampling can overshoot the documented PCM range.
        # Only constrain the classifier input, never the original signal.
        require(
            window.dtype == np.float32
            and window.shape == (15600,)
            and np.isfinite(window).all(),
            "bad sound window",
        )
        self.runtime.set_tensor(self.input, np.clip(window, -1.0, 1.0))
        self.runtime.invoke()
        return float(self.runtime.get_tensor(self.output)[0, 58])


def transients(samples):
    """5 ms spectral flux, 25 ms analysis window. Batches bound FFT storage."""
    import numpy as np
    from scipy.signal import find_peaks

    require(
        samples.ndim == 1
        and 0 < len(samples) <= 121 * 16000
        and np.isfinite(samples).all()
    )
    clips = np.lib.stride_tricks.sliding_window_view(np.pad(samples, 200), 400)[::80]
    curve = []
    window = np.hanning(400)
    for i in range(0, len(clips) - 1, 1024):
        # Exactly one shared analysis frame across neighboring chunks.
        spectrum = np.abs(np.fft.rfft(clips[i : i + 1025] * window, n=512))
        curve.append(
            np.maximum(np.diff(np.log1p(spectrum[:, 8:]), axis=0), 0.0).mean(axis=1)
        )
    if not curve:
        return []
    y = np.concatenate(curve)
    require(np.isfinite(y).all())
    prominence = max(0.015, 0.08 * y.max(), np.median(y) * 5)
    peaks = find_peaks(y, prominence=prominence, distance=32)[0]
    return [int((i + 1) * 80) for i in peaks]


def scores(samples, positions, model, *, checkpoint=lambda: None):
    """Score only windows near detected transients. Share work across nearby peaks."""
    import numpy as np

    if model is None or not positions:
        return {}, 0
    padded = np.pad(samples.astype(np.float32, copy=False), (7800, 7800))
    memo = {}
    result = {}
    for p in positions:
        centers = range(
            max(0, (p - 5760) // 3840 + 1) * 3840, min(len(samples), p + 5760), 3840
        )
        for center in centers:
            if center not in memo:
                checkpoint()
                value = model.clapping(padded[center : center + 15600].copy())
                require(
                    type(value) is float and math.isfinite(value) and 0 <= value <= 1,
                    "invalid sound score",
                )
                memo[center] = value
        result[p] = max(memo[c] for c in centers)
    return result, len(memo)


def link(clock, length, positions):
    """One acoustic point to one displayed interval. No time warping at the end."""
    ends = []
    for span in clock:
        a, b = bounds({"span": span})
        require(a < b and a == (ends[-1] if ends else 0), "discontinuous display clock")
        ends.append(b)
    require(
        ends
        and number(length, 1)
        and abs(ends[-1] - Fraction(length, 16000)) <= Fraction(1, 8),
        "mismatched duration",
    )
    require(
        all(number(p) and p < length for p in positions)
        and positions == sorted(set(positions))
    )
    output = []
    for pos in positions:
        idx = bisect_right(ends, Fraction(pos, 16000))
        mapped = idx < len(ends)
        output.append(
            dict(
                sample=pos,
                index=idx if mapped else None,
                frame=clock[idx] if mapped else None,
            )
        )
    return output


def detect(movie, samples, model=None, *, checkpoint=lambda: None):
    identity = None
    if model is not None:
        identity, checkpoint = bind_encoder(model, checkpoint)
    clock = [s for s, _ in checked(video(movie, continuous=True), checkpoint)]
    points = transients(samples)
    checkpoint()
    pairs = link(clock, len(samples), points)
    strength, calls = scores(samples, points, model, checkpoint=checkpoint)
    checkpoint()
    for row in pairs:
        if model is not None:
            row["clapping_score"] = strength[row["sample"]]
    return dict(
        positions=pairs,
        decoded=len(clock),
        samples=len(samples),
        sample_rate=16000,
        unmapped=sum(r["index"] is None for r in pairs),
        model_windows=calls,
        model=identity,
        confirmed=False,
    )


def inspect(lib, key, *, model=None, offset=0, limit=32):
    require(number(offset) and offset <= 1024 and number(limit, 1) and limit <= 64)
    with lib.transaction() as (db, doc):
        token = receipt(doc)
        item = doc["items"][key]
        asset = item["assets"][0]
        require(asset["kind"] in ("mov", "mp4"))
        movie = lib.asset(db, asset)
    checkpoint = source_check(lib, token)
    checkpoint()
    signal = waveform(movie, asset["kind"])
    checkpoint()
    data = detect(movie, signal, model, checkpoint=checkpoint)
    events = data.pop("positions")
    with lib.transaction() as (_, doc):
        require(token == receipt(doc), "changed during sound analysis")
    return dict(
        data,
        item=key,
        receipt=token,
        offset=offset,
        total=len(events),
        more=offset + limit < len(events),
        events=events[offset : offset + limit],
    )
