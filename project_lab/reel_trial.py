"""Cross a two-minute boundary, remove all sources, then read OTIO in a fresh interpreter."""

from pathlib import Path
from tempfile import TemporaryDirectory
from fractions import Fraction
import json
import sys

from cognitive_os.worker_transport import run_worker
from media_lab.portable import encoded, number, require
from .project import Project, create, head

COLD = r"""
import json,sys
import opentimelineio as o
doc=o.core.deserialize_json_from_string(sys.stdin.buffer.read(65536).decode("ascii"))
track=doc.tracks[0]
if len(doc.tracks)!=1 or len(track)>12 or not isinstance(track,o.schema.Track):
    raise ValueError()
def clock(v):
    if v.value!=int(v.value) or v.rate!=int(v.rate):
        raise ValueError()
    return [int(v.value),int(v.rate)]
out=[]
for i,c in enumerate(track,1):
    if (not isinstance(c,o.schema.Clip) or not isinstance(c.media_reference,o.schema.MissingReference)
            or c.metadata or c.name!=f"{i:02}" or c.source_range.start_time.value!=0):
        raise ValueError()
    r=track.range_of_child(c)
    out.append([clock(r.start_time),clock(r.end_time_exclusive())])
print(json.dumps([o.__version__,clock(doc.duration()),out]))
"""


def cold(data, expected, rate):
    import os

    require(number(rate, 1) and len(data) < 65536 and data.isascii())
    env = dict(PYTHONUTF8="1", LANG="C.UTF-8")
    if sys.platform == "win32":
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR")})
    with TemporaryDirectory() as tmp:
        report = run_worker(
            [sys.executable, "-I", "-B", "-c", COLD],
            input=data,
            cwd=tmp,
            env=env,
            timeout=30,
            stdout_limit=4096,
        )
        require(report.returncode == 0, "offline OTIO reader failed")
        version, duration, bounds = json.loads(report.stdout)
        require(duration == [expected[-1][1], rate])
        require(bounds == [[[a, rate], [b, rate]] for a, b in expected])
    require(not Path(tmp).exists())
    return version


def generate(path, index, fps, n):
    import av
    import numpy as np

    with av.open(str(path), "w") as movie:
        stream = movie.add_stream("mpeg4", rate=fps)
        stream.width, stream.height = 96, 64
        stream.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 1
        for i in range(n):
            pixels = np.full((64, 96, 3), [29, 240, 80][index], dtype=np.uint8)
            pixels[:6, 0 : 5 + i % 85, :] = 100
            f = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            f.pts = i
            f.time_base = Fraction(1, fps)
            for p in stream.encode(f):
                movie.mux(p)
        for p in stream.encode():
            movie.mux(p)


def run():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        root = folder / "empty"
        create(root)
        keys = []
        for i, (fps, n) in enumerate([(2, 124), (3, 180), (5, 103)]):
            src = folder / f"{i}.mp4"
            generate(src, i, fps, n)
            keys.append(Project(root, head(root)).add([src], "experimental"))
        stamp = head(root)
        project = Project(root, stamp)
        proof = project.reel(keys, window=[121999, 122001, 1000])
        require(proof["window"]["coverage"]["count"] == 2 and proof["decoded"] == 407)
        require(all(p["start_change"] for p in proof["parts"][1:]))
        rate = proof["rate"]
        reference = [
            (0, 62 * rate),
            (62 * rate, 122 * rate),
            (122 * rate, 713 * rate // 5),
        ]
        require(
            rate % 5 == 0
            and [(p["start"], p["end"]) for p in proof["parts"]] == reference
        )
        export = encoded(project.reel_otio(keys, reference=proof["display_digest"]))
        require(
            not any(
                t.encode() in export
                for t in [
                    *keys,
                    stamp,
                    "experimental",
                    "target_url",
                    proof["display_digest"],
                ]
            )
        )
        require(head(root) == stamp)
    require(not folder.exists())
    otio = cold(export, reference, rate)
    return dict(
        reel_frames=407,
        rate=rate,
        seconds=[713, 5],
        reopened_parts=len(keys),
        seams=2,
        version=otio,
        temporary_removed=True,
        model_calls=0,
    )


if __name__ == "__main__":
    print(json.dumps(run()))
