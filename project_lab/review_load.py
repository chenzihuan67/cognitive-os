"""Run the temporary Studio load control on generated clips only."""

from collections import Counter
from contextlib import nullcontext
import json
from time import perf_counter, time
from unittest.mock import patch

from cognitive_os.studio import Studio
from media_lab.pilot_fixtures import movie
from media_lab.portable import require
from . import coverage, lesson_preview, scenes, studio_project
from .test_studio_review import HostLessons


def _six(case):
    from PIL import Image

    # Uniform colour fields trigger the blank-video hold before any
    # classifier is prepared. Exercise the actual multi-example path.
    grant = dict(case.paired(), check_removals=True, check_withheld_errors=True)
    for red in (46, 71, 88, 115, 151):
        path = case.root.parent / f"example-{red}.mp4"
        frames = []
        for j in range(5):
            img = Image.new("RGB", (64, 48), (red + j, 100, 20))
            img.paste((170, 22, 211), (12 + j, 8, 27 + j, 20))
            frames.append(img)
        movie(path, frames, rate=1)
        key = case.live().add([path], "public")
        for i in (0, 4):
            case.live().correct(key, i, 0, "warm-label" if red > 128 else "cold-label")
        grant["additions"].append([key, 0, 1, 4, 1])
    case.rebuild()
    return grant


def _measure(app, config, project, owner, grant, *, expire=False):
    before = {t["id"] for t in app.snapshot()["tasks"]}
    build, paired = scenes.classifier, lesson_preview.paired
    counts = Counter(classifiers=0, checkpoints=0, callbacks=0)
    elapsed = 0.0
    now = int(time() * 10**9)
    spec = dict(grant, expires=int(time()) + 600)

    def classifier(*args, **kwargs):
        nonlocal now
        result = build(*args, **kwargs)
        counts["classifiers"] += 1
        if expire and counts["classifiers"] == 69:
            now = spec["expires"] * 10**9
        return result

    def score(*args, checkpoint, **kwargs):
        def measured():
            nonlocal elapsed
            start = perf_counter()
            counts["checkpoints"] += 1
            try:
                checkpoint()
            finally:
                elapsed += perf_counter() - start

        return paired(*args, checkpoint=measured, **kwargs)

    def accept(_):
        counts["callbacks"] += 1
        return True

    start = perf_counter()
    with (
        patch.object(scenes, "classifier", classifier),
        patch.object(lesson_preview, "paired", score),
        patch.object(coverage, "time_ns", lambda: now) if expire else nullcontext(),
    ):
        try:
            report = studio_project.review(app, project, owner, spec, decide=accept)
        except ValueError as e:
            require(expire and "expired" in str(e))
            require(counts["classifiers"] == 69 and not counts["callbacks"])
        else:
            require(
                not expire
                and report["status"] == "report_accepted"
                and counts["callbacks"] == 1
            )
            require(
                ("returned_errors" in report["totals"]) == spec["check_withheld_errors"]
            )
            require(
                ("regular_fragile_gain" in report["totals"]) == spec["check_removals"]
            )
    total = perf_counter() - start
    reopened = Studio(config)
    (task,) = (t for t in reopened.snapshot()["tasks"] if t["id"] not in before)
    require(task["state"] == ("cancelled" if expire else "accepted"))
    if not expire:
        require(
            json.loads(reopened.result(task["id"])[1])
            == {"owner_review": dict(rows=1, known_sum=1, missing=0)}
        )
    return dict(
        counts,
        checkpoint_ms=round(1000 * elapsed),
        review_ms=round(1000 * total),
        state=task["state"],
    )


def study():
    case = HostLessons()
    try:
        case.setUp()
        grant = _six(case)
        app, (project, _) = case.app()

        def run(**kwargs):
            return _measure(
                app, case.config, project, case.owner, dict(grant, **kwargs)
            )

        return dict(
            base=run(check_removals=False, check_withheld_errors=False),
            errors=run(check_removals=False),
            both=run(),
            expiry=_measure(app, case.config, project, case.owner, grant, expire=True),
        )
    finally:
        require(case.doCleanups())


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, sort_keys=True))
