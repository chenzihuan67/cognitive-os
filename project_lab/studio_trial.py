"""Rehearse selected lessons in a disposable project with already scored public clips."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from media_lab import vision
from media_lab.pilot_fixtures import movie
from media_lab.portable import digest, path_check, read, require, unique
from . import coverage, source_holdout as holdout, video_trial as video
from .project import Project, create, head


def roles():
    cfg, refs = holdout.plan()
    base = sorted(holdout.scene.plan()["teachers"])
    extras = sorted(holdout.lab.trial.windows.plan()["teaching"])
    cases = sorted(cfg["digests"]) + ["video_2757", "video_8902"]
    hashes = {k: refs[k] for k in base + extras}
    hashes.update(cfg["digests"])
    hashes.update({k: video.plan()["held"][k]["sha256"] for k in cases[-2:]})
    require([len(group) for group in (base, extras, cases)] == [22, 8, 26])
    require(
        len(hashes) == len(set(hashes.values())) == 56 and "video_8746" not in hashes
    )
    return (base, extras, cases), hashes


def _labels(annotations):
    names, hashes = roles()
    raw = read(annotations, 16 << 20)
    require(digest(raw) == holdout.pt.plan()["annotation"])
    doc = json.loads(raw, object_pairs_hook=unique)
    labels = {k: holdout.scene._answer(doc[k]) for k in hashes}
    require({k: labels[k] for k in names[0] + names[1]} == holdout.lab.variants()[1])
    require(set(labels[k] for k in names[2]) == set(range(4)))
    return names, hashes, labels


def _import(root, clips, annotations, *, verified=None, subset=None):
    names, hashes, labels = _labels(annotations)
    if subset is not None:
        require(verified is not None)
        for role, selected in zip(names, subset, strict=True):
            require(
                0 < len(selected) == len(set(selected)) and set(selected) <= set(role)
            )
        names = subset
    groups = []
    for role in names:
        items = []
        for key in role:
            target = root.parent / "five.mp4"
            if verified is None:
                blob = read(clips / (key + ".mp4"), 15 << 20)
                require(digest(blob) == hashes[key], "wrong public clip")
                marks = holdout.pt.select(blob)
                require(len(marks) == 5)
                movie(target, [image.resize((224, 224)) for _, image in marks], rate=1)
            else:
                payload, stamp = verified[hashes[key]]
                require(digest(payload) == stamp)
                target.write_bytes(payload)
            item = Project(root, head(root)).add([target], "public", scene_marks=True)
            for n in (0, 4):
                Project(root, head(root)).correct(
                    item, n, 0, "class-" + str(labels[key])
                )
            items.append([item, 0, 1, 4, 1])
        groups.append(items)
    return groups


def _check(owner, profiles, groups, strict, jobs):
    deadline = int(time()) + 900

    def issue():
        return jobs.submit_lesson_preview(
            owner,
            "public",
            *profiles,
            *groups,
            expires=deadline,
            allow_full_decode=True,
            strict_frames=strict,
        )

    request = issue()
    require(jobs.run(owner, request) == "review")
    jobs.reopen()
    jobs.accept(owner, request)
    require(request == issue())
    report = jobs.result(owner, request)
    require(report["active_items"] == sum(map(len, groups)))
    require(report["totals"]["cases"] == len(groups[-1]))
    jobs.cancel(owner, request)
    require(jobs.state(owner, request) == "access_ended")
    return report["totals"]


def run(clips, models, annotations):
    return _practice(clips, models, annotations)


def _practice(clips, models, annotations, *, verified=None, audit=None):
    with TemporaryDirectory() as td:
        folder = Path(td).resolve()
        root = folder / "project"
        create(root)
        groups = _import(root, clips, annotations, verified=verified)
        require(len({r[0] for g in groups for r in g}) == sum(map(len, groups)))
        receipt = head(root)
        owner = Project(root, receipt)
        profiles = []
        counts = []
        for tag, expected in zip(video.TAGS, video.PROFILES, strict=True):
            model = vision.Onnx(tag, models / tag)
            require(vision.profile(model) == expected)
            prepared = owner.index(model)
            require(
                prepared["stop"] == "complete"
                and prepared["encoded"] == 5 * sum(map(len, groups))
            )
            profiles.append(expected)
            counts.append(prepared["encoded"])
            del model
        if audit is not None:
            audit(owner, groups, profiles)
        with coverage.session() as jobs:
            scratch = jobs._config.parent
            reports = {
                k: _check(owner, profiles, groups, strict, jobs)
                for k, strict in (("regular", False), ("strict", True))
            }
        require(head(root) == receipt)
    require(not folder.exists() and not scratch.exists())
    return dict(
        profiles=profiles,
        encodings=counts,
        roles=list(map(len, groups)),
        temporary_removed=True,
        version_unchanged=True,
        reports=reports,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("clips", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("annotations", type=Path)
    args = parser.parse_args()
    video.confine()
    print(
        json.dumps(
            run(
                path_check(args.clips, directory=True),
                path_check(args.models, directory=True),
                args.annotations,
            ),
            sort_keys=True,
        )
    )
