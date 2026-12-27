"""Fixed public controls for a model retirement with simultaneous metadata reviews."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch

from media_lab import vision
from media_lab.portable import digest, encoded, path_check, require
from . import coverage, rebuild_trial as fixed, reel_coverage, studio_review as desk
from .project import Project, _View, create, head
from .recovery import recover


def run(clips, reference, models, annotations):
    groups, hashes, labels = fixed.studio._labels(annotations)
    names = fixed.choose(groups, hashes, labels)
    records, verified = fixed.prepare(clips, reference, names, hashes)
    engines = [vision.Onnx(tag, models / tag) for tag in fixed.video.TAGS]
    profiles = list(map(vision.profile, engines))
    require(profiles == list(fixed.video.PROFILES))
    with TemporaryDirectory() as tmp, coverage.session() as jobs:
        folder = Path(tmp).resolve()
        scratch = jobs._config.parent
        root = folder / "project"
        create(root)
        refs = fixed.studio._import(
            root, clips, annotations, verified=verified, subset=names
        )
        del verified
        mark = head(root)
        owner = Project(root, mark)
        end = int(time()) + 1800
        a, b = (q[0] for q in refs[2][:2])
        cuts = [[a, 7, 10, 2], [b, 0, 3, 2]]
        grant = dict(
            scope="public",
            kind="reel_cues",
            expires=end,
            allow_full_decode=False,
            keys=[a, b],
            windows=[[7, 13, 2]],
            grants=cuts,
            channel="subtitle",
            compare_frames=True,
        )
        paired = dict(
            scope="public",
            kind="paired",
            expires=end,
            allow_full_decode=True,
            profiles=profiles,
            examples=refs[0],
            additions=refs[1],
            cases=refs[2],
        )
        expected = [
            {"indexed_positions": 2},
            dict(
                covered_ns_floor=2000000000,
                covered_ns_ceil=2000000000,
                unrepresented_ns_floor=1000000000,
                unrepresented_ns_ceil=1000000000,
            ),
            dict(indexed_cues=0, frame_covered_cues=0),
        ]

        def metadata(active, existing=None):
            with patch.object(
                _View, "asset", side_effect=AssertionError("unexpected media read")
            ):
                tasks = [
                    reel_coverage.submit(
                        jobs,
                        active,
                        "public",
                        [a, b],
                        grant["windows"],
                        grants=cuts,
                        expires=end,
                        duration=timed,
                    )
                    for timed in (False, True)
                ]
                tasks.append(desk._submit(jobs, active, grant))
                direct = [
                    jobs.submit_ranges(active, "public", cuts, expires=end),
                    jobs.submit_duration(active, "public", cuts, expires=end),
                    jobs.submit_cues(
                        active,
                        "public",
                        cuts,
                        channel="subtitle",
                        compare_frames=True,
                        expires=end,
                    ),
                ]
                require(tasks == direct and len(set(tasks)) == 3)
                if existing is not None:
                    require(tasks == existing)
                for task, row in zip(tasks, expected, strict=True):
                    method = (
                        coverage._finish
                        if existing is None
                        else coverage._Session.result
                    )
                    require(
                        method(jobs, active, task) == dict(active_items=2, totals=row)
                    )
            return tasks

        checks = []

        def lesson(active):
            require(active.indexes() == inventory)
            vectors = fixed.range_trial.check_vectors(
                active, refs, profiles, records, subset=names
            )
            require(vectors == [fixed.SIZE] * 2)
            task = desk._submit(jobs, active, paired)
            require(jobs.run(active, task) == "review")
            preview = jobs.preview(active, task)
            require(preview["active_items"] == 18 and preview["totals"]["cases"] == 4)
            jobs.reopen()
            require(jobs.preview(active, task) == preview)
            jobs.accept(active, task)
            require(jobs.result(active, task) == preview)
            checks.append(
                dict(
                    vectors=vectors,
                    totals=preview["totals"],
                    cost=desk._withheld(preview["totals"]),
                )
            )
            return task

        old = metadata(owner)
        encodings = [fixed.encode(owner, engine, partial=True) for engine in engines]
        inventory = owner.indexes()
        stamps = [desk.prepare(owner, g) for g in (grant, paired)]
        first = lesson(owner)
        plan = owner.plan_retirement(profiles[0], inventory["inventory"])
        result = owner.retire_index(**plan)
        require(
            result["removed"] == fixed.SIZE
            and result["profiles"] == {profiles[1]: inventory["profiles"][profiles[1]]}
        )
        fixed.rejected(lambda: jobs.result(owner, first), "lesson index changed")
        metadata(owner, old)
        encodings.append(fixed.encode(owner, engines[0], partial=False))
        fixed.rejected(lambda: jobs.result(owner, first), "lesson index changed")
        fixed.rejected(lambda: owner.retire_index(**plan), "stale retirement")
        for ticket in stamps:
            fixed.rejected(lambda: desk._Pending(ticket), "stale request")
        metadata(owner, old)
        second = lesson(owner)

        dest = folder / "restored"
        backup = folder / "copy"
        owner.recovery_copy(backup)
        recover(root, mark, backup, destination=dest)
        restored = Project(dest, mark)
        require(restored.indexes()["profiles"] == {})
        for previous in (*old, second):
            fixed.rejected(lambda: jobs.result(restored, previous), "unrelated report")
        new = metadata(restored)
        require(set(new).isdisjoint(old))
        encodings.extend(fixed.encode(restored, m, partial=False) for m in engines)
        third = lesson(restored)
        require(
            len({first, second, third}) == 3 and checks[0] == checks[1] == checks[2]
        )
        metadata(restored, new)
        jobs.cancel(restored, third)
        require(jobs.state(restored, third) == "access_ended")
        metadata(restored, new)
        require(head(dest) == mark)
    require(not folder.exists() and not scratch.exists())
    return dict(
        selection=fixed.PLAN,
        roles=list(map(len, names)),
        encodings=encodings,
        verified_vectors=[entry["vectors"] for entry in checks],
        equal_learning_reports=3,
        strict_cost=checks[0]["cost"],
        lesson_seal=digest(encoded(checks[0]["totals"])),
        direct_equivalent=expected,
        stale_tickets_rejected=2,
        retired_learning_invalid=True,
        continuous_metadata=True,
        restored_new_grants=True,
        temporary_removed=True,
        committed=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("clips", "reference", "models", "annotations"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    fixed.video.confine()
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
