"""Optional, standalone staging of fixed DeepMind public fixtures. Never called by project commands."""

import argparse
import io
import json
import os
from pathlib import Path
import tempfile
from urllib import request
import zipfile

from media_lab.portable import digest, path_check, read, require
from .perception_score import CUT
from .perception_trial import plan


STORAGE = "https://storage.googleapis.com/dm-perception-test/"
VIDEOS = (
    "valid_videos",
    75375143328,
    "020bedf17dfbe0f19d0969bb67d722978efb3340fe7823257ba1a288e5258383",
)
META = (
    "mc_question_valid_annotations",
    "mc_question_valid.json",
    "3f3ebb388b042e35d5c07fa6e2404d78feb63e4e477740948fc92dfc83c480ad",
)
TAIL = 1 << 20
MEMBER = 6 << 20


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("unexpected redirect")


def _download(suffix, start=None, end=None, total=None):
    req = request.Request(STORAGE + suffix, headers={"Accept-Encoding": "identity"})
    cap = 1 << 20
    if start is not None:
        # The additional four fixed object clips exceed the normal 6 MiB cap.
        max_size = (
            (8 << 20)
            if suffix == "zip_data/point_tracking_valid_videos.zip"
            else MEMBER
        )
        require(0 <= start < end <= total and end - start <= max_size + 2048)
        cap = end - start
        req.add_header("Range", f"bytes={start}-{end - 1}")
    with request.build_opener(_NoRedirect).open(req, timeout=60) as response:
        if start is None:
            require(response.status == 200)
        else:
            require(
                response.status == 206
                and response.headers.get("Content-Range")
                == f"bytes {start}-{end - 1}/{total}",
                "exact byte range required",
            )
        blob = response.read(cap + 1)
        require(0 < len(blob) <= cap and (start is None or len(blob) == cap))
        return blob


def _store(dest, blob, sha):
    require(digest(blob) == sha, "changed public data")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        pending = Path(tmp) / "sample"
        pending.write_bytes(blob)
        os.link(pending, dest)
    require(digest(read(dest)) == sha)


def _missing(path, sha):
    if not path.exists():
        return True
    require(digest(read(path)) == sha, "unexpected existing file")
    return False


class _Ranges(io.RawIOBase):
    """Only pinned ZIP64 tail and a single prefetched member. seek never uses the network."""

    def __init__(self, size, tail):
        self.total = size
        self.pos = 0
        self.index = (size - len(tail), tail)
        self.block = (0, b"")

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        pos = (0, self.pos, self.total)[whence] + offset
        require(0 <= pos <= self.total)
        self.pos = pos
        return self.pos

    def read(self, n=-1):
        a = self.pos
        b = min(self.total, a + n) if n >= 0 else self.total
        for start, data in (self.block, self.index):
            if start <= a and b <= start + len(data):
                self.pos = b
                return data[a - start : b - start]
        raise ValueError("range not staged")


def _members(root, archive, folder, pins, *, max_size=MEMBER):
    require(
        max_size == MEMBER
        or (
            max_size in (14 << 20, 15 << 20)
            and archive == VIDEOS
            and folder == "videos"
        )
        or (max_size == 8 << 20 and archive[0] == "point_tracking_valid_videos")
    )
    todo = [key for key in pins if _missing(root / key, pins[key])]
    if not todo:
        return 0
    name, size, sha = archive
    suffix = "zip_data/" + name + ".zip"
    tail = _download(suffix, size - TAIL, size, size)
    require(digest(tail) == sha, "index changed")
    raw = _Ranges(size, tail)
    with zipfile.ZipFile(raw) as z:
        for key in todo:
            info = z.getinfo(folder + "/" + key)
            require(
                0 < info.file_size <= max_size and 0 < info.compress_size <= max_size
            )
            a = info.header_offset
            b = min(size, a + info.compress_size + 2048)
            if max_size in (14 << 20, 15 << 20):
                block = b"".join(
                    _download(suffix, j, min(j + MEMBER, b), size)
                    for j in range(a, b, MEMBER)
                )
            else:
                block = _download(suffix, a, b, size)
            raw.block = (a, block)
            with z.open(info) as member:
                data = member.read(max_size + 1)
            require(len(data) == info.file_size)
            _store(root / key, data, pins[key])
    return len(todo)


def _labels(root, meta, expected):
    name, member, sha = meta
    dest = root / (name + ".json")
    if _missing(dest, expected):
        data = _download("zip_data/" + name + ".zip")
        require(digest(data) == sha)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            require(0 < z.getinfo(member).file_size < 16 << 20)
            _store(dest, z.read(member), expected)
    dest = root / "cut_frame_mapping_valid.json"
    if _missing(dest, CUT):
        _store(dest, _download("misc/cut_frame_mapping_valid.json"), CUT)


def stage(root, fetch):
    root = path_check(root, directory=True)
    data = plan()
    folder = root / "clips"
    pins = {name + ".mp4": data["clips"][name] for name in data["groups"]["comparison"]}
    if not fetch:
        for name, sha in pins.items():
            require(not _missing(folder / name, sha), "clip missing")
        require(
            not _missing(
                root / "mc_question_valid_annotations.json", data["annotation"]
            )
        )
        require(not _missing(root / "cut_frame_mapping_valid.json", CUT))
        return {"verified": len(pins), "fetched": 0}
    folder.mkdir(exist_ok=True)
    path_check(folder, directory=True)
    _labels(root, META, data["annotation"])
    count = _members(folder, VIDEOS, "videos", pins)
    return {"verified": len(pins), "fetched": count}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--fetch-public",
        action="store_true",
        help="Download only missing public validation samples and labels from Google Cloud Storage",
    )
    args = parser.parse_args()
    print(json.dumps(stage(args.folder, args.fetch_public)))
