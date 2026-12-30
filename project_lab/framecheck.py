"""Offline reference from a single FFmpeg framehash v2 SHA256 raw YUV420P video."""

from fractions import Fraction
from hashlib import sha256
import io
import json
import re

from media_lab.portable import HEX, read, require
from .reel import MAX_FRAMES, MAX_PIXELS, MAX_SECONDS


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 6 << 20)
    src = io.StringIO(raw.decode("ascii"), newline=None)

    def line():
        s = src.readline(257)
        require(0 < len(s) <= 256 and s.endswith("\n"))
        return s.rstrip("\n")

    require(
        line() == "#format: frame checksums"
        and line() == "#version: 2"
        and line() == "#hash: SHA256"
    )
    require(re.fullmatch(r"#software: Lavf[0-9.]+", line()))
    rate = re.fullmatch(r"#tb 0: ([1-9][0-9]{0,9})/([1-9][0-9]{0,9})", line())
    require(rate)
    tick = Fraction(*map(int, rate.groups()))
    require(line() == "#media_type 0: video" and line() == "#codec_id 0: rawvideo")
    size = re.fullmatch(r"#dimensions 0: ([1-9][0-9]{0,3})x([1-9][0-9]{0,3})", line())
    require(size)
    w, h = map(int, size.groups())
    require(w % 2 == h % 2 == 0 and max(w, h) <= 3840 and min(w, h) <= 2160)
    require(re.fullmatch(r"#sar 0: [0-9]+/[1-9][0-9]*", line()))
    require(
        [k.strip() for k in line().split(",")]
        == ["#stream#", "dts", "pts", "duration", "size", "hash"]
    )
    state = sha256(b"reel-yuv420p/1\n")
    at = 0
    count = 0
    for r in src:
        count += 1
        require(count <= MAX_FRAMES and w * h * count <= MAX_PIXELS and len(r) <= 256)
        fields = [k.strip() for k in r.split(",")]
        require(
            len(fields) == 6
            and fields[0] == "0"
            and all(re.fullmatch("[0-9]{1,17}", x) for x in fields[1:5])
            and re.fullmatch(HEX, fields[5])
        )
        dts, pts, duration, n = map(int, fields[1:5])
        require(dts == pts == at and duration > 0 and n == w * h * 3 // 2)
        at += duration
        require(at * tick <= MAX_SECONDS)
        row = [
            (pts * tick).as_integer_ratio(),
            (at * tick).as_integer_ratio(),
            w,
            h,
            fields[5],
        ]
        state.update((json.dumps(row, separators=(",", ":")) + "\n").encode("ascii"))
    require(count)
    return dict(
        reference=state.hexdigest(),
        frames=count,
        seconds=list((at * tick).as_integer_ratio()),
    )


if __name__ == "__main__":
    import argparse
    import sys

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("checksums")
    args = p.parse_args()
    try:
        print(json.dumps(parse(read(args.checksums, 6 << 20))))
    except (OSError, ValueError):
        print("Invalid or unsupported reference", file=sys.stderr)
        raise SystemExit(2)
