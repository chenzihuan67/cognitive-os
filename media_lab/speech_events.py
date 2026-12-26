"""Isolate short speech bursts on a calibrated 16 kHz channel. No prompt or vocabulary hints."""

import io
import wave
from .portable import require
from .decode import checked_model


def bursts(blob):
    import numpy as np

    with wave.open(io.BytesIO(blob)) as f:
        require(
            f.getnchannels() == 1
            and f.getsampwidth() == 2
            and f.getframerate() == 16000
            and 0 < f.getnframes() <= 120 * 16000
        )
        pcm = (
            np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float32)
            / 32768
        )
        require(pcm.size == f.getnframes())
    # 20 ms energy, robust background estimate and a 280 ms hangover.
    frames = np.pad(pcm, (0, -pcm.size % 320)).reshape(-1, 320)
    energy = np.sqrt(np.mean(frames**2, axis=1))
    threshold = max(0.035, 1.8 * float(np.quantile(energy, 0.2)))
    ix = np.flatnonzero(energy > threshold)
    for group in np.split(ix, np.flatnonzero(np.diff(ix) > 14) + 1):
        if len(group) < 4:
            continue
        a = max(0, (int(group[0]) - 3) * 320)
        b = min(len(pcm), (int(group[-1]) + 5) * 320)
        yield [a, b, 1, 16000], pcm[a:b]


class Mandarin:
    def __init__(self, folder):
        checked_model(folder, "asr")
        import onnxruntime as ort

        ort.disable_telemetry_events()
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            str(folder),
            device="cpu",
            compute_type="int8",
            cpu_threads=2,
            local_files_only=True,
        )

    def __call__(self, blob):
        import numpy as np

        result = []
        for span, sound in bursts(blob):
            segments, _ = self.model.transcribe(
                np.pad(sound, (3200, 4800)),
                language="zh",
                beam_size=4,
                temperature=0,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            text = "".join(s.text.strip() for s in segments)
            result.append(dict(span=span, text=text))
        return result


def features(sound):
    """Pitch-tolerant relative band energies for an isolated short utterance."""
    import numpy as np

    require(0 < len(sound) <= 8 * 16000)
    blocks = np.lib.stride_tricks.sliding_window_view(np.pad(sound, 200), 400)[::160]
    power = abs(np.fft.rfft(blocks * np.hanning(400), n=512)) ** 2
    cuts = np.linspace(2, 186, 33, dtype=int)
    f = np.log1p(np.add.reduceat(power, cuts, axis=1)[:, :-1] * 10)
    live = f.max(axis=1) > 0.3
    require(live.sum() >= 6)
    f = f[live]
    f -= np.mean(f, axis=1, keepdims=True)
    return np.ascontiguousarray(
        f / np.maximum(0.0001, np.linalg.norm(f, axis=1, keepdims=True)),
        dtype=np.double,
    )


class ByExample:
    """Closed vocabulary acoustic retrieval, not a transcript. Operator-supplied examples."""

    def __init__(self, refs, *, maximum=0.56, separation=0.045):
        from .portable import label

        require(2 <= len(refs) <= 24 and all(label(k, 48) for k in refs))
        require(0 < maximum <= 1 and 0 < separation <= 1)
        self.maximum, self.separation = maximum, separation
        self.refs = {}
        for name, blob in refs.items():
            ((_, x),) = bursts(blob)
            self.refs[name] = features(x)

    def query(self, sound):
        from dtaidistance import dtw_ndim
        import math

        if len(sound) > 16000 * 8:
            return None
        import numpy as np

        # A rate conversion changes pitch and duration together. Search a fixed
        # bounded grid before DTW, with the same grid for every competing word.
        signals = []
        for ratio in np.arange(0.45, 1.31, 0.05):
            n = round(ratio * len(sound))
            if n > 8 * 16000:
                continue
            try:
                signals.append(
                    features(
                        np.interp(
                            np.linspace(0, len(sound) - 1, n),
                            np.arange(len(sound)),
                            sound,
                        )
                    )
                )
            except ValueError:
                continue
        if not signals:
            return None
        scores = sorted(
            (
                min(
                    dtw_ndim.distance_fast(x, y, window=35)
                    / math.sqrt(max(len(x), len(y)))
                    for x in signals
                ),
                tag,
            )
            for tag, y in self.refs.items()
        )
        best, tag = scores[0]
        if (
            not math.isfinite(best)
            or best > self.maximum
            or scores[1][0] - best < self.separation
        ):
            return None
        return dict(
            candidate=tag, distance=round(best, 4), margin=round(scores[1][0] - best, 4)
        )

    def __call__(self, blob):
        return [dict(span=span, match=self.query(x)) for span, x in bursts(blob)]
