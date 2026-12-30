"""Exercise the optional OpenCV backend with constructed, identity-free footage."""

from fractions import Fraction
import json
from pathlib import Path
import tempfile

from media_lab.portable import require
from .__main__ import run
from .project import Project, create, head


def make(path, case):
    import av
    import numpy as np

    rng = np.random.default_rng(142)
    background = rng.integers(0, 256, (144, 256), dtype="uint8")
    replacement = rng.integers(0, 256, (144, 256), dtype="uint8")
    with av.open(str(path), "w") as movie:
        stream = movie.add_stream("mpeg4", rate=16)
        c = stream.codec_context
        c.width, c.height = 256, 144
        c.pix_fmt = "yuv420p"
        c.time_base = Fraction(1, 16)
        c.bit_rate = 4_000_000
        if case == "rotated":
            stream.set_display_rotation(90)
        for tick in range(96):
            offset = 0
            if case in ("pan", "rotated"):
                offset = tick
            if case == "brief":
                offset = 2 * min(11, max(0, tick - 40))
            if case == "shake":
                offset = (tick // 2) % 2 * 4
            pixels = np.roll(background, offset, axis=1)
            if case == "foreground":
                pixels[34:110, 56:200] = np.roll(replacement, 2 * tick, axis=1)[
                    34:110, 56:200
                ]
            if case == "blank":
                pixels[:] = 120
            if case == "cut" and tick >= 48:
                pixels = replacement
            f = av.VideoFrame.from_ndarray(pixels, format="gray")
            f.pts, f.time_base = tick, Fraction(1, 16)
            for packet in stream.encode(f):
                movie.mux(packet)
        for packet in stream.encode():
            movie.mux(packet)


def verify():
    import cv2

    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    truth = dict(
        pan=True,
        rotated=True,
        brief=True,
        static=False,
        foreground=False,
        shake=False,
        cut=False,
        blank=None,
    )
    results = {}
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp).resolve()
        root = folder / "project"
        create(root)
        for case, expected in truth.items():
            file = folder / (case + ".mp4")
            make(file, case)
            key = Project(root, head(root)).add([file])
            version = head(root)
            prediction = run([str(root), "--expected", version, "camera", key])
            results[case] = prediction["moving"]
            require(
                prediction["decoded"] == 96
                and prediction["pairs"] == 47
                and head(root) == prediction["receipt"] == version
                and not prediction["confirmed"]
            )
            require(results[case] is expected, case + " " + str(prediction))
    return dict(cases=results, removed=not folder.exists(), opencv=cv2.__version__)


if __name__ == "__main__":
    print(json.dumps(verify()))
