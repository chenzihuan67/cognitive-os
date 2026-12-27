"""Test native plane storage of public learning snapshots. Never export or replace files."""

import argparse
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path

from media_lab import decode
from media_lab.portable import (
    digest,
    encoded,
    read,
    require,
    MAX_FILE,
    MAX_TOTAL,
    path_check,
)
from . import studio_trial, perception_trial as pt, video_trial as video

PLAN = "a522f76047c15fa633867d977ca03d93903d2cb462dfc475b3c108e1b3cb41e8"


def _signals(frame):
    return (
        frame.format.name,
        frame.color_range,
        frame.colorspace,
        frame.color_primaries,
        frame.color_trc,
    )


def native(frames, *, allow_full_range):
    """Validate five uniform observations. Only the fixed public trial uses the bytes."""
    import av

    require(len(frames) == 5)
    signals = _signals(frames[0])
    fmt, level, space, primaries, transfer = signals
    if (fmt, level) not in (("yuv420p", 0), ("yuv420p", 1)) and not (
        allow_full_range is True and (fmt, level) == ("yuvj420p", 2)
    ):
        return None
    if any(
        _signals(im) != signals or im.width % 2 or im.height % 2 or im.rotation
        for im in frames
    ):
        return None
    require(len({(im.width, im.height) for im in frames}) == 1)
    target = BytesIO()
    original = []
    with av.open(target, "w", format="mp4") as out:
        stream = out.add_stream("libx264", rate=1)
        codec = stream.codec_context
        codec.width, codec.height = frames[0].width, frames[0].height
        codec.pix_fmt = fmt
        codec.color_range, codec.colorspace = level, space
        codec.color_primaries, codec.color_trc = primaries, transfer
        codec.thread_count = 1
        codec.max_b_frames = 0
        codec.options = {"crf": "0", "preset": "veryfast"}
        for i, src in enumerate(frames):
            data = src.to_ndarray(format=fmt)
            original.append((digest(data.tobytes()), digest(src.to_image().tobytes())))
            frame = av.VideoFrame.from_ndarray(data, format=fmt)
            frame.color_range = level
            frame.pts = i
            frame.time_base = Fraction(1)
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    blob = target.getvalue()
    count = rgb = planes = 0
    for i, (span, item) in enumerate(decode.video(blob, continuous=True)):
        a, b, n, d = span
        require(
            i < 5
            and a * n == i * d
            and b * n == (i + 1) * d
            and not item.rotation
            and _signals(item) == signals
        )
        require((item.width, item.height) == (frames[0].width, frames[0].height))
        planes += int(original[i][0] == digest(item.to_ndarray(format=fmt).tobytes()))
        rgb += int(original[i][1] == digest(item.to_image().tobytes()))
        count += 1
    require(count == 5)
    return blob, planes, rgb


def compare(frames):
    result = native(frames, allow_full_range=False)
    if result is None:
        return None
    blob, planes, rgb = result
    return len(blob), planes, rgb


def choose(rows):
    require(rows)
    verified = eligible = planes = rgb = all_bytes = min_bytes = selected = oversize = 0
    for original, control in rows:
        require(0 < original <= MAX_FILE)
        size = original
        if control is not None:
            eligible += 1
            n, y, r = control
            all_bytes += n
            planes += y
            rgb += r
            oversize += int(n > MAX_FILE)
            if y == r == 5 and n <= MAX_FILE:
                verified += 1
                if n < original:
                    selected += 1
                    size = n
        min_bytes += size
    complete = verified == len(rows)
    return dict(
        clips=len(rows),
        eligible=eligible,
        verified=verified,
        plane_matches=planes,
        rgb_matches=rgb,
        oversize=oversize,
        trial_bytes=all_bytes,
        all_within=complete and all_bytes <= MAX_TOTAL,
        smaller_controls=selected,
        minimum_bytes=min_bytes,
        minimum_within=min_bytes <= MAX_TOTAL,
    )


def run(clips, reference):
    groups, hashes = studio_trial.roles()
    method = video.cache_id()
    rows = []
    for group in groups:
        for k in group:
            sha = hashes[k]
            item = video.validate(pt.load(reference / (sha + ".json"), [method, sha]))
            blob = read(clips / (k + ".mp4"), 15 << 20)
            require(digest(blob) == sha)
            marks = item["pts"]
            chosen = {
                s[0]: f for s, f in decode.video(blob, continuous=True) if s[0] in marks
            }
            require(list(chosen) == marks)
            rows.append([len(blob), compare(list(chosen.values()))])
    return dict(
        plan=PLAN,
        seal=digest(encoded([PLAN, rows])),
        overall=choose(rows),
        teachers=choose(rows[:30]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("clips", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    video.confine()
    print(
        json.dumps(
            run(
                path_check(args.clips, directory=True),
                path_check(args.reference, directory=True),
            ),
            sort_keys=True,
        )
    )
