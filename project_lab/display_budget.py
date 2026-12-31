"""Public CPU probe of lossless, full-geometry display storage. No export."""

import argparse
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path

from media_lab.portable import (
    digest,
    encoded,
    read,
    require,
    MAX_FILE,
    MAX_TOTAL,
    path_check,
)
from . import studio_trial, perception_trial as pt, video_trial


def lossless(images):
    import av

    require(
        len(images) == 5
        and len({i.size for i in images}) == 1
        and all(im.mode == "RGB" for im in images)
    )
    target = BytesIO()
    with av.open(target, "w", format="mp4") as out:
        s = out.add_stream("libx264rgb", rate=1)
        c = s.codec_context
        c.width, c.height = images[0].size
        c.pix_fmt = "rgb24"
        c.thread_count = 1
        c.max_b_frames = 0
        c.options = {"crf": "0", "preset": "veryfast"}
        for i, im in enumerate(images):
            frame = av.VideoFrame.from_image(im)
            frame.pts = i
            frame.time_base = Fraction(1)
            for packet in s.encode(frame):
                out.mux(packet)
        for packet in s.encode():
            out.mux(packet)
    return target.getvalue()


def matches(images, blob):
    frames = pt.select(blob)
    require(len(set(t for t, _ in frames)) == len(frames) == len(images) == 5)
    return sum(
        a.size == b.size and a.mode == b.mode and a.tobytes() == b.tobytes()
        for a, (_, b) in zip(images, frames, strict=True)
    )


def run(clips):
    roles, hashes = studio_trial.roles()
    rows = []
    for group in roles:
        for name in group:
            blob = read(clips / (name + ".mp4"), 15 << 20)
            require(digest(blob) == hashes[name])
            selected = pt.select(blob)
            require(len(selected) == len(set(k for k, _ in selected)) == 5)
            images = [im for _, im in selected]
            control = lossless(images)
            rows.append([len(blob), len(control), matches(images, control)])
    source, derived, identical = zip(*rows, strict=True)
    return dict(
        clips=len(rows),
        source_bytes=sum(source),
        lossless_bytes=sum(derived),
        teacher_bytes=sum(derived[:30]),
        display_matches=sum(identical),
        per_file_oversize=sum(k > MAX_FILE for k in derived),
        total_budget=MAX_TOTAL,
        within_byte_budget=max(derived) <= MAX_FILE and sum(derived) <= MAX_TOTAL,
        seal=digest(encoded(rows)),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("clips", type=Path)
    args = parser.parse_args()
    video_trial.confine()
    print(json.dumps(run(path_check(args.clips, directory=True)), sort_keys=True))
