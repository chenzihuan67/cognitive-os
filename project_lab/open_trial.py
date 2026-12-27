"""Public COCO caption-proxy trial. No search, training service or automatic downloads."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, path_check, read, require, unique
from media_lab.vision import Onnx, profile
from .perception_trial import checkpoint, load, locations
from .place_trial import TAGS
from .project import Project, create, head
from .xclip import confine

PIN = "b15439c37253e49dbe4b3aa9a7d554a0f039fda9eb53a4527acb3c0fd988b7fa"
KNOWN = ("living", "kitchen")
BANKS = (("street", "food"), ("animals", "sport"))


def catalog():
    blob = read(Path(__file__).with_name("open_photos.json"))
    require(digest(blob.replace(b"\r\n", b"\n")) == PIN)
    items = json.loads(blob, object_pairs_hook=unique)
    require(
        Counter(v["group"] for v in items.values())
        == {k: 16 for k in (*KNOWN, *BANKS[0], *BANKS[1])}
    )
    require(len(set(v["sha"] for v in items.values())) == 96)
    return items


def split(items):
    groups = {}
    queries = []
    for key, item in items.items():
        group = groups.setdefault(item["group"], [])
        if len(group) < 4:
            group.append(key)
        else:
            queries.append(key)
    return groups, queries


def stage(directory, fetch=False):
    directory = path_check(directory, directory=True)
    count = 0
    for k, v in catalog().items():
        name = f"{int(k):012d}.jpg"
        slot = directory / name
        if fetch and not slot.exists():
            from urllib import request
            from .public_samples import _NoRedirect, _store

            req = request.Request(
                "https://s3.amazonaws.com/images.cocodataset.org/val2017/" + name,
                headers={"Accept-Encoding": "identity"},
            )
            with request.build_opener(_NoRedirect).open(req, timeout=40) as response:
                require(response.status == 200)
                data = response.read((2 << 20) + 1)
                require(len(data) <= 2 << 20)
            _store(slot, data, v["sha"])
            count += 1
        require(digest(read(slot, 2 << 20)) == v["sha"])
    return dict(verified=len(catalog()), fetched=count)


def prepare(directory, work):
    items = catalog()
    groups, queries = split(items)
    stage(directory)
    root = work / "public"
    if (work / "project.json").exists():
        owner, saved = opened(work)
        with owner._view.transaction() as (_, doc):
            require(
                set(saved["ids"].values()) == set(doc["items"])
                and len(doc["items"]) == len(items)
            )
            for k, uid in saved["ids"].items():
                obs = doc["items"][uid]
                require(
                    obs["scope"] == "open"
                    and obs["assets"][0]["sha"] == items[k]["sha"]
                )
                expected = [] if k in queries else [items[k]["group"]]
                require([r["value"] for r in obs["units"][0]["history"]] == expected)
        return dict(
            examples=sum(map(len, groups.values())), queries=len(queries), reused=True
        )
    create(root)
    refs = {}
    for key, row in items.items():
        path = directory / f"{int(key):012d}.jpg"
        require(digest(read(path)) == row["sha"])
        owner = Project(root, head(root))
        item = owner.add([path], scope="open")
        if key not in queries:
            Project(root, head(root)).correct(item, 0, 0, row["group"])
        refs[key] = item
    checkpoint(work / "project.json", PIN, dict(ids=refs, head=head(root)))
    return dict(examples=sum(map(len, groups.values())), queries=len(queries))


def opened(work):
    saved = load(work / "project.json", PIN)
    require(set(saved["ids"]) == set(catalog()))
    root = work / "public"
    return Project(root, saved["head"]), saved


def encode(work, tag, models):
    owner, saved = opened(work)
    engine = Onnx(tag, models / tag)
    ident = profile(engine)
    result = owner.index(engine)
    require(result["stop"] == "complete" and result["encoded"] + result["reused"] == 96)
    dest = work / (tag + ".json")
    binding = [PIN, ident, saved["head"]]
    if dest.exists():
        load(dest, binding)
    else:
        checkpoint(
            dest, binding, dict(f32=locations(engine).astype("<f4").tobytes().hex())
        )
    return dict(profile=ident, encoded=result["encoded"], reused=result["reused"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "prepare", *TAGS))
    parser.add_argument("work", type=Path)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    if args.action != "fetch":
        confine()
    work = path_check(args.work, directory=True)
    if args.action == "fetch":
        report = stage(args.source, True)
    elif args.action == "prepare":
        report = prepare(args.source, work)
    else:
        report = encode(work, args.action, args.source)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
