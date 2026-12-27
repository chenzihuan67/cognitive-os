"""Follow the same reviewed public items through cache retirement and recovery."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from media_lab import vision
from media_lab.portable import digest, encoded, path_check, read, require
from . import coverage, range_trial, studio_trial as studio, video_trial as video
from .project import Project, head, create
from .recovery import recover

PLAN = "11c8a7f55cfb1c034884cb751c2b39233d4abfa3bea58407ded77dab631a2f30"
SIZE = 90


def choose(groups, hashes, labels):
    selected = []
    for role, n in zip(groups, (3, 1, 1), strict=True):
        row = []
        for label in sorted({labels[k] for k in role}):
            keys = sorted(
                (k for k in role if labels[k] == label), key=hashes.__getitem__
            )
            require(len(keys) >= n)
            row.extend(keys[:n])
        selected.append(row)
    require(list(map(len, selected)) == [12, 2, 4])
    require(len({hashes[k] for g in selected for k in g}) == SIZE // 5)
    return selected


def prepare(clips, reference, names, hashes):
    known, controls, verified = set(), set(), {}
    records = {}
    total = 0
    method = video.cache_id()
    for role in names:
        for k in role:
            sha = hashes[k]
            blob = read(clips / (k + ".mp4"), 15 << 20)
            require(digest(blob) == sha and sha not in known)
            known.add(sha)
            record = range_trial.pt.load(reference / (sha + ".json"), [method, sha])
            frames = range_trial.source(blob, record)
            result = range_trial.planes.native(frames, allow_full_range=True)
            _, total = range_trial.admit(controls, verified, sha, result, total)
            require(sha in verified)
            records[k] = record
    require(len(verified) == SIZE // 5)
    return records, verified


def rejected(action, reason):
    try:
        action()
    except ValueError as exc:
        require(reason in str(exc), "unexpected rejection")
        return
    raise ValueError("stale request was accepted")


def encode(owner, model, *, partial):
    done = 0
    if partial:
        step = owner.index(model, limit=5)
        require(
            step["encoded"] == 5 and step["reused"] == 0 and step["stop"] == "limit"
        )
        done = 5
        owner = Project(owner._view.root, owner._view.expected)
    result = owner.index(model)
    require(
        result["stop"] == "complete"
        and result["reused"] == done
        and result["encoded"] == SIZE - done
    )
    return done + result["encoded"]


def run(clips, reference, models, annotations):
    groups, hashes, labels = studio._labels(annotations)
    names = choose(groups, hashes, labels)
    records, verified = prepare(clips, reference, names, hashes)
    with TemporaryDirectory() as tmp, coverage.session() as jobs:
        folder = Path(tmp).resolve()
        scratch = jobs._config.parent
        root = folder / "project"
        create(root)
        refs = studio._import(root, clips, annotations, verified=verified, subset=names)
        del verified
        mark = head(root)
        owner = Project(root, mark)
        engines = [vision.Onnx(tag, models / tag) for tag in video.TAGS]
        profiles = list(map(vision.profile, engines))
        require(profiles == list(video.PROFILES))
        encoded_counts = [encode(owner, m, partial=True) for m in engines]
        state = owner.indexes()
        reports = []
        vectors = []
        end = int(time()) + 1800

        def preview(active):
            require(active.indexes() == state)
            expected = range_trial.check_vectors(
                active, refs, profiles, records, subset=names
            )
            require(expected == [SIZE, SIZE])
            vectors.append(expected)
            request = jobs.submit_lesson_preview(
                active, "public", *profiles, *refs, expires=end, allow_full_decode=True
            )
            require(jobs.run(active, request) == "review")
            jobs.reopen()
            jobs.accept(active, request)
            report = jobs.result(active, request)
            require(
                report["active_items"] == SIZE // 5 and report["totals"]["cases"] == 4
            )
            reports.append(report["totals"])
            return request

        first = preview(owner)
        target = profiles[1]
        plan = owner.plan_retirement(target, state["inventory"])
        retired = owner.retire_index(**plan)
        require(
            retired["removed"] == SIZE
            and retired["profiles"] == {profiles[0]: state["profiles"][profiles[0]]}
        )
        rejected(lambda: jobs.result(owner, first), "lesson index changed")
        encoded_counts.append(encode(owner, engines[1], partial=False))
        require(owner.indexes() == state)
        rejected(lambda: owner.retire_index(**plan), "stale retirement")
        rejected(lambda: jobs.result(owner, first), "lesson index changed")
        second = preview(owner)
        require(first != second)
        pending = owner.plan_retirement(target, state["inventory"])
        require(plan != pending)
        backup = folder / "backup"
        dest = folder / "restored"
        owner.recovery_copy(backup)
        recover(root, mark, backup, destination=dest)
        restored = Project(dest, mark)
        require(restored.indexes()["profiles"] == {})
        rejected(lambda: jobs.result(restored, second), "unrelated report")
        encoded_counts.extend(encode(restored, m, partial=False) for m in engines)
        require(restored.indexes() == state)
        rejected(lambda: restored.retire_index(**pending), "stale retirement")
        rejected(lambda: jobs.result(restored, second), "unrelated report")
        third = preview(restored)
        require(
            len({first, second, third}) == 3 and reports[0] == reports[1] == reports[2]
        )
        require(head(dest) == mark)
        jobs.cancel(restored, third)
        require(jobs.state(restored, third) == "access_ended")
    require(not folder.exists() and not scratch.exists())
    return dict(
        plan=PLAN,
        roles=list(map(len, names)),
        models=profiles,
        encodings=encoded_counts,
        exact_vectors_per_check=vectors,
        studio_reports=3,
        same_totals=True,
        receipt_unchanged=True,
        live_rebuild_denied=True,
        restored_replay_denied=True,
        other_profile_intact=True,
        partial_resume=True,
        restored_empty=True,
        temporary_removed=True,
        seal=digest(
            encoded([PLAN, [[hashes[k] for k in role] for role in names], reports])
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("clips", "reference", "models", "annotations"):
        p.add_argument(key, type=Path)
    args = p.parse_args()
    video.confine()
    print(
        json.dumps(
            run(
                path_check(args.clips, directory=True),
                path_check(args.reference, directory=True),
                path_check(args.models, directory=True),
                args.annotations,
            ),
            sort_keys=True,
        )
    )
