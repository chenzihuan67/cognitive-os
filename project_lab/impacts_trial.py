"""A real synthetic mux with isolated impulses, including an FFT batch boundary."""

from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import tempfile

from media_lab.portable import require
from project_lab.project import create, head, Project

POSITIONS = [8000, 24000, 81920, 118400]


def make(file, *, samples=None, moving=False, still=False):
    import av
    import numpy as np

    memory = isinstance(file, BytesIO)
    with av.open(file if memory else str(file), "w", format="mp4" if memory else None) as out:
        v = out.add_stream("mpeg4", rate=10)
        v.codec_context.width = 96
        v.codec_context.height = 64
        v.codec_context.pix_fmt = "yuv420p"
        v.codec_context.time_base = Fraction(1, 10)
        a = out.add_stream("alac", rate=16000)
        a.codec_context.layout = "mono"
        ticks = 80
        if samples is not None:
            require(
                samples.ndim == 1
                and samples.dtype == np.dtype("<i2")
                and len(samples) % 1600 == 0
                and 0 < len(samples) <= 128000
            )
            ticks = len(samples) // 1600
        for tick in range(ticks):
            pixels = np.full((64, 96, 3), 0 if still else tick * 3, dtype=np.uint8)
            if moving:
                left = 4 + (tick * 3) % 60
                pixels[8:56, left : left + 28] = [220, 14, 40]
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts, frame.time_base = tick, Fraction(1, 10)
            for packet in v.encode(frame):
                out.mux(packet)
            pcm = np.zeros((1, 1600), dtype="<i2")
            for t in POSITIONS:
                if t // 1600 == tick:
                    pcm[0, t % 1600] = 22500
            if samples is not None:
                pcm[0, :] = samples[tick * 1600 : (tick + 1) * 1600]
            sound = av.AudioFrame.from_ndarray(pcm, format="s16", layout="mono")
            sound.pts, sound.time_base, sound.sample_rate = (
                tick * 1600,
                Fraction(1, 16000),
                16000,
            )
            for packet in a.encode(sound):
                out.mux(packet)
        for stream in (a, v):
            for packet in stream.encode():
                out.mux(packet)


def verify():
    import numpy as np
    from scipy import __version__ as scipy_version
    from media_lab.impacts import transients
    from project_lab.__main__ import run

    require(not transients(np.zeros(16000, dtype=np.float32)))
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td).resolve()
        file = folder / "signal.mp4"
        make(file)
        root = folder / "video"
        key = Project(root, create(root)).add([file])
        stamp = head(root)
        cmd = [str(root), "--expected", stamp, "impacts", key, "--limit", "2"]
        first = run(cmd)
        second = run(cmd + ["--offset", "2"])
        require(
            first["more"]
            and not second["more"]
            and first["total"] == second["total"] == 4
        )
        require(
            first["model_windows"] == 0
            and first["model"] is None
            and not first["confirmed"]
        )
        # A constant color sequence cannot provide visual action evidence.
        # Select one of the four real muxed impulses, with no classifier.
        focused = Project(root, stamp).action(
            key, 1000, 3000, "contact", None, peaks=True
        )
        (local,) = focused["sound"]["events"]
        require(
            focused["reason"] == "blank"
            and focused["sound_relation"] == "no_support"
            and focused["sound"]["span"] == [16000, 48000]
            and focused["sound"]["windows"] == 0
            and abs(local["sample"] - POSITIONS[1]) <= 160
            and local["index"] == local["sample"] // 1600
        )
        points = first["events"] + second["events"]
        errors = [
            abs(p["sample"] - target)
            for p, target in zip(points, POSITIONS, strict=True)
        ]
        require(
            max(errors) <= 160 and head(root) == stamp and first["samples"] == 128000
        )
        for p in points:
            start, end, num, den = p["frame"]
            require(p["index"] == p["sample"] // 1600)
            require(start * num * 16000 <= p["sample"] * den < end * num * 16000)
    return dict(
        hits=len(points),
        scoped_audio_hits=1,
        max_error_samples=max(errors),
        frames=first["decoded"],
        model_calls=0,
        removed=not folder.exists(),
        scipy=scipy_version,
    )


if __name__ == "__main__":
    print(json.dumps(verify()))
