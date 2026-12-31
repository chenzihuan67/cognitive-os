"""Cold reader for a public lab export. Copy this file alone, no project or models required.

A current trusted receipt MUST come from outside the backup. Digests detect
corruption, they cannot identify an owner or prevent full-machine rollback.
"""

import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path

MAX_FILE = 32 << 20
MAX_MANIFEST = 4 << 20
MAX_TOTAL = 160 << 20
MAX_UNITS = 4096
HEX = r"[0-9a-f]{64}"
ID = r"[0-9a-f]{32}"
CHANNELS = ("text", "subtitle", "speech", "ocr", "frame", "image")


def require(test, reason="invalid evidence"):
    if not test:
        raise ValueError(reason)


def encoded(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def label(value, limit=2048):
    return (
        type(value) is str
        and 0 < len(value) <= limit
        and bool(value.strip())
        and "\0" not in value
    )


def number(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**62 - 1


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate field")
    return dict(pairs)


def path_check(path, directory=False):
    """Reject aliases in the full path. Use only in a trusted, single-owner lab."""
    p = Path(path)
    require(
        ".." not in p.parts and not str(p).startswith(("//", "\\\\")),
        "local paths only",
    )
    p = p.absolute()
    if os.name == "nt":
        require(
            re.fullmatch("[A-Za-z]:", p.drive)
            and all(":" not in s for s in p.parts[1:])
        )
        import ctypes

        require(
            ctypes.windll.kernel32.GetDriveTypeW(p.anchor) == 3,
            "fixed local drive required",
        )
    for part in (*reversed(p.parents), p):
        s = part.lstat()
        require(
            not stat.S_ISLNK(s.st_mode)
            and not (getattr(s, "st_file_attributes", 0) & 0x400),
            "linked path",
        )
    require(
        stat.S_ISDIR(s.st_mode)
        if directory
        else stat.S_ISREG(s.st_mode) and s.st_nlink == 1,
        "not a unique regular file or directory",
    )
    return p


def read(path, cap=MAX_FILE):
    p = path_check(path)
    before = p.lstat()
    require(0 < before.st_size <= cap, "file budget")
    with p.open("rb") as stream:
        info = os.fstat(stream.fileno())
        require(os.path.samestat(before, info) and info.st_nlink == 1)
        data = stream.read(cap + 1)
        after = os.fstat(stream.fileno())
        require(
            before.st_size == len(data) == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
            and os.path.samestat(after, p.lstat()),
            "changed input",
        )
    return data


def _stopped(history):
    """Only the last two logical revisions may share one copy of their text."""
    return (
        len(history) >= 2
        and history[-2]["teach"] is True
        and history[-1]["teach"] is False
        and history[-2]["value"] == history[-1]["value"]
    )


def pack_item(item):
    """Losslessly encode a final grant plus its suspension. Never mutate a view."""
    units = []
    for u in item["units"]:
        h = u["history"]
        if _stopped(h):
            u = dict(u, history=[*h[:-2], {"suspended": h[-1]["value"]}])
        units.append(u)
    return dict(item, units=units)


def unpack_item(item):
    """Expand a freshly parsed item before validation or any use as evidence."""
    require(type(item) is dict and type(item.get("units")) is list)
    for u in item["units"]:
        require(type(u) is dict)
        h = u.get("history")
        require(type(h) is list and len(h) <= 64)
        if h and type(h[-1]) is dict and set(h[-1]) == {"suspended"}:
            text = h.pop()["suspended"]
            require(label(text) and u.get("channel") not in ("frame", "image"))
            for teach in (True, False):
                h.append(dict(revision=len(h) + 1, value=text, teach=teach))
    return item


def manifest_bytes(doc):
    """Keep legacy bytes whenever possible. No unbounded decompression."""
    raw = encoded(doc)
    if len(raw) <= MAX_MANIFEST and all(
        len(u["history"]) <= 64 for item in doc["items"].values() for u in item["units"]
    ):
        return raw
    # A separate, shorter header also leaves room for the epoch's decimal
    # carry when a byte-full archive is paused/restored without any grants.
    # Ordinary readers cannot mistake this representation for a v1 export.
    compact = encoded(
        dict(
            cos=2,
            library=doc["library"],
            epoch=doc["epoch"],
            items={k: pack_item(v) for k, v in doc["items"].items()},
            denied=doc["denied"],
        )
    )
    # An ordinary edit must not consume the next decimal digit of the clock.
    require(
        len(compact) + 19 - len(str(doc["epoch"])) <= MAX_MANIFEST, "library budget"
    )
    return compact


def load_manifest(raw):
    require(len(raw) <= MAX_MANIFEST, "library budget")
    doc = json.loads(raw, object_pairs_hook=unique)
    require(type(doc) is dict and type(doc.get("items")) is dict)
    if "cos" in doc:
        require(set(doc) == {"cos", "library", "epoch", "items", "denied"})
        version = doc.pop("cos")
        require(type(version) is int and version == 2)
        doc["format"] = "cos-media-public/1"
        for item in doc["items"].values():
            unpack_item(item)
    require(_validated_bytes(doc) == raw, "noncanonical manifest")
    return doc


def validate(doc):
    _validated_bytes(doc)
    return doc


def _validated_bytes(doc):
    require(
        type(doc) is dict
        and set(doc) == {"format", "library", "epoch", "items", "denied"}
    )
    require(
        doc["format"] == "cos-media-public/1"
        and re.fullmatch(ID, doc["library"])
        and number(doc["epoch"])
    )
    blocked = doc["denied"]
    require(
        type(blocked) is list
        and len(blocked) <= 4096
        and all(re.fullmatch(HEX, s) for s in blocked)
        and blocked == sorted(set(blocked))
    )
    items = doc["items"]
    require(type(items) is dict and len(items) <= 128)
    total = 0
    hashes = set()
    events = {}
    transitions = {}
    for key, item in items.items():
        require(
            re.fullmatch(ID, key)
            and type(item) is dict
            and set(item) - {"empty_ocr", "origins"}
            == {"scope", "assets", "units", "profile"}
        )
        require(label(item["scope"], 64) and label(item["profile"], 256))
        if "origins" in item:
            history = item["origins"]
            require(type(history) is list and 1 <= len(history) <= 64)
            prior = None
            seen = set()
            for index, entry in enumerate(history):
                require(type(entry) is list and len(entry) == 2)
                kind, group = entry
                if kind == "separated":
                    require(group is None and prior is not None)
                else:
                    require(
                        kind in ("declared", "display")
                        and type(group) is str
                        and re.fullmatch(ID, group)
                        and group not in seen
                    )
                    context = (kind, item["scope"])
                    require(
                        events.setdefault(group, context) == context,
                        "conflicting origin event",
                    )
                    following = history[index + 1] if index + 1 < len(history) else None
                    require(
                        transitions.setdefault(group, following) == following,
                        "incomplete origin transition",
                    )
                    seen.add(group)
                prior = group
        assets = item["assets"]
        require(type(assets) is list and 1 <= len(assets) <= 2)
        if any(kind == "display" for kind, _ in item.get("origins", [])):
            require(type(assets[0]) is dict and assets[0].get("kind") in ("mov", "mp4"))
        for asset in assets:
            require(type(asset) is dict and set(asset) == {"sha", "kind", "size"})
            h = asset["sha"]
            require(
                re.fullmatch(HEX, h) and h not in blocked and h not in hashes,
                "duplicate or revoked content",
            )
            hashes.add(h)
            require(
                asset["kind"]
                in (
                    "txt",
                    "srt",
                    "vtt",
                    "mp4",
                    "mov",
                    "png",
                    "jpg",
                    "jpeg",
                    "wav",
                    "flac",
                )
            )
            require(number(asset["size"], 1) and asset["size"] <= MAX_FILE)
            total += asset["size"]
        units = item["units"]
        require(type(units) is list and 1 <= len(units) <= MAX_UNITS)
        empty = item.get("empty_ocr", [])
        require(type(empty) is list and len(empty) <= MAX_UNITS)
        for row in empty:
            require(
                type(row) is list
                and len(row) == 3
                and number(row[0])
                and row[0] < len(units)
                and units[row[0]]["channel"] in ("frame", "image")
                and row[1] in ("chi_sim", "eng", "jpn")
                and label(row[2], 64)
            )
        for index, u in enumerate(units):
            fields = {"channel", "raw", "span", "history", "asset"}
            if u.get("channel") == "ocr":
                fields.add("ocr")
                require(type(u.get("ocr")) is list and len(u["ocr"]) == 5)
                anchor, lang, rev, box, engine = u["ocr"]
                require(
                    number(anchor)
                    and anchor < index
                    and units[anchor]["channel"] in ("image", "frame")
                    and units[anchor]["span"] == u["span"]
                    and lang in ("eng", "chi_sim", "jpn")
                    and label(rev, 64)
                    and label(engine, 100)
                    and type(box) is list
                    and len(box) == 4
                    and all(number(v) for v in box)
                    and box[0] < box[2]
                    and box[1] < box[3]
                )
            require(set(u) == fields)
            require(
                number(u["asset"])
                and u["asset"] < len(assets)
                and u["channel"] in CHANNELS
            )
            kind = assets[u["asset"]]["kind"]
            require(
                kind
                in {
                    "text": ("txt",),
                    "subtitle": ("srt", "vtt"),
                    "image": ("png", "jpg", "jpeg"),
                    "frame": ("mp4", "mov"),
                    "speech": ("mp4", "mov", "flac", "wav"),
                    "ocr": ("png", "jpg", "jpeg", "mp4", "mov"),
                }[u["channel"]]
            )
            visual = u["channel"] in ("frame", "image")
            require(u["raw"] == "" if visual else label(u["raw"]))
            span = u["span"]
            if span is None:
                require(u["channel"] in ("image", "text", "ocr"))
            else:
                require(
                    type(span) is list
                    and len(span) == 4
                    and all(number(n) for n in span)
                )
                a, b, num, den = span
                require(a < b and num and den and b * num <= 3600 * den)
            require(type(u["history"]) is list and len(u["history"]) <= 65)
            for rev, h in enumerate(u["history"], 1):
                require(
                    type(h) is dict
                    and set(h) == {"revision", "value", "teach"}
                    and number(h["revision"])
                    and h["revision"] == rev
                )
                require(
                    label(h["value"])
                    and type(h["teach"]) is bool
                    and not (visual and h["teach"])
                )
            require(len(u["history"]) <= 64 or _stopped(u["history"]), "review limit")
    require(total <= MAX_TOTAL, "library budget")
    data = manifest_bytes(doc)
    require(len(data) <= MAX_MANIFEST, "library budget")
    return data


def _read_version(raw):
    """Bind only immutable canonical bytes from this read to their receipt."""
    require(type(raw) is bytes)
    doc = load_manifest(raw)
    return doc, _version(doc, raw)


def _version(doc, data):
    return f"{doc['library']}.{doc['epoch']}.{digest(data)}"


def receipt(doc):
    # Some read-only adapters bind a partial snapshot without a catalog schema.
    # Its existing digest never required traversal of individual units.
    data = (
        manifest_bytes(doc)
        if doc.get("format") == "cos-media-public/1"
        else encoded(doc)
    )
    return _version(doc, data)


def value(u):
    return u["history"][-1]["value"] if u["history"] else u["raw"]


def inspect_bundle(folder, expected):
    base = path_check(folder, True)
    data = read(base / "evidence.json", MAX_MANIFEST)
    require(
        expected and expected.split(".")[-1] == digest(data),
        "untrusted or stale snapshot",
    )
    doc = load_manifest(data)
    require(receipt(doc) == expected, "wrong library or revision")
    expected_files = {"evidence.json"}
    for item in doc["items"].values():
        for asset in item["assets"]:
            blob = read(base / asset["sha"])
            require(
                len(blob) == asset["size"] and digest(blob) == asset["sha"],
                "asset mismatch",
            )
            expected_files.add(asset["sha"])
    require({p.name for p in base.iterdir()} == expected_files, "unexpected payload")
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--find")
    args = parser.parse_args()
    current = inspect_bundle(args.folder, args.expected)
    hits = [
        {"item": k, "unit": idx, "record": u, "value": value(u)}
        for k, item in current["items"].items()
        for idx, u in enumerate(item["units"])
        if args.find and args.find in value(u)
    ]
    print(
        json.dumps(
            dict(
                library=current["library"],
                epoch=current["epoch"],
                items=len(current["items"]),
                revoked=len(current["denied"]),
                hits=hits,
            )
        )
    )
