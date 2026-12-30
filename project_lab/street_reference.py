"""Verify a whole-source FFmpeg framehash before comparing the two bounded reads."""

import argparse
from fractions import Fraction
from pathlib import Path

from media_lab.portable import digest, read, require
from . import framecheck, street_trial


def check(raw):
    """Keep every original timestamp check before rebasing either part to zero."""
    cfg = street_trial.plan()
    require(type(raw) is bytes and 0 < len(raw) <= 6 << 20 and raw.endswith(b"\n"))
    rows = raw.splitlines()
    require(len(rows) == 10 + sum(cfg["frames"]), "frame count mismatch")
    header, frames = rows[:10], rows[10:]
    require(header[4] == b"#tb 0: 100/2997")
    require(header[7] == b"#dimensions 0: 320x240")
    start = 0
    for i, expected in enumerate(cfg["reference"]):
        count = sum(cfg["frames"][i * 5 : (i + 1) * 5])
        chunk = header.copy()
        for local, line in enumerate(frames[start : start + count]):
            require(len(line) <= 256)
            parts = [x.strip() for x in line.split(b",")]
            stamp = str(start + local).encode("ascii")
            require(
                len(parts) == 6 and parts[:5] == [b"0", stamp, stamp, b"1", b"115200"],
                "discontinuous original",
            )
            tick = str(local).encode("ascii")
            chunk.append(b",".join([b"0", tick, tick, *parts[3:]]))
        result = framecheck.parse(b"\n".join(chunk) + b"\n")
        require(
            result["reference"] == expected
            and result["frames"] == count
            and Fraction(*result["seconds"]) == count * street_trial.TICK,
            "original reference mismatch",
        )
        start += count
    require(start == len(frames))
    return start


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("framehash", type=Path)
    args = parser.parse_args()
    # Both files are predetermined public inputs. Never decode a supplied original here.
    require(
        digest(read(args.source, 60 << 20)) == street_trial.plan()["source"],
        "unknown source",
    )
    print(check(read(args.framehash, 6 << 20)))


if __name__ == "__main__":
    main()
