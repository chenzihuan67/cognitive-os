"""Bounded project-lab test groups with resumable owner-only CPU receipts."""

from contextlib import closing
from importlib.metadata import version, PackageNotFoundError
import json
import os
from pathlib import Path
import sqlite3
import sys

from media_lab import audit
from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)

ROOT = Path(__file__).resolve().parents[1]


def groups(names):
    """Fail before execution on any unreviewed, missing or repeated test module."""
    batches = [
        [module.removeprefix("project_lab.") + ".py" for module in batch]
        for batch in audit.PROJECT_BATCHES
    ]
    reviewed = [name for batch in batches for name in batch]
    require(
        all(batches)
        and len(reviewed) == len(set(reviewed))
        and sorted(reviewed) == sorted(names),
        "uncovered tests",
    )
    return batches


def _system_node():
    # Only the isolated child PATH is relevant. Never invoke a user's login shell.
    executable = audit.node_reader(os.defpath)
    if not executable:
        return None
    info = Path(executable).stat()
    return [executable, info.st_size, info.st_mtime_ns]


def binding():
    """Public test files, implementation, public fixture manifests and selected dependencies."""
    pins = {}
    for folder in ("media_lab", "project_lab", "compute_lab", "cognitive_os"):
        for p in sorted((ROOT / folder).iterdir()):
            if not (
                p.suffix in (".py", ".js", ".mjs")
                or (
                    folder in ("media_lab", "project_lab")
                    and p.name
                    in (
                        "caption-models.json",
                        "models.json",
                        "actions.json",
                        "impact.json",
                        "perception.json",
                        "point_sample.json",
                        "bracket_sample.json",
                        "sheet.css",
                        "state_media.json",
                        "state_split.json",
                        "transfer.json",
                        "places.json",
                        "open_photos.json",
                        "video_sources.json",
                        "scene_holdout.json",
                        "scene_pairs.json",
                        "pattern_trial.json",
                        "scene_region_trial.json",
                        "teaching_trial.json",
                        "street_trial.json",
                        "source_holdout.json",
                        "GROWTH.json",
                        "OWNER-REVIEW.json",
                        "MODEL-OPTIONS.json",
                        "REEL-FIXTURES.json",
                        "SOUND-SUPPORT-PLAN.json",
                        "utterances.json",
                        "xclip.json",
                    )
                )
            ):
                continue
            pins[folder + "/" + p.name] = digest(
                read(p) if path_check(p).stat().st_size else b""
            )
    pins["init_instance.py"] = digest(read(ROOT / "init_instance.py"))
    folder = ROOT / "project_lab"
    files = sorted(
        path_check(p).relative_to(folder).as_posix() for p in folder.rglob("test*.py")
    )
    batches = groups(files)
    audit.check_modules(folder, [name for row in audit.PROJECT_BATCHES for name in row])
    deps = {}
    for name in ("numpy", "av", "Pillow", "pysubs2", "opencv-python-headless", "scipy"):
        try:
            deps[name] = version(name)
        except PackageNotFoundError:
            deps[name] = None
    return digest(
        encoded(
            [
                "project-regression-v2",
                sys.version,
                sys.platform,
                sys.executable,
                os.defpath,
                pins,
                deps,
                _system_node(),
                audit.PROJECT_BATCHES,
                audit.TIME_LIMIT,
                batches,
            ]
        )
    )


def validate(report):
    suite = report["suite"]
    data = suite["counts"]
    require(
        suite["status"] == "ok"
        and data["format"] == "unittest"
        and report["temporary_removed"] is True
    )
    require(
        report["model_calls"] == 0
        and report["completed"] == 2
        and report["reopened"] is True
    )
    require(
        all(
            number(data[k])
            for k in ("passed", "failed", "skipped", "expected_or_todo", "total")
        )
    )
    require(
        data["passed"] > 0
        and data["failed"] == 0
        and data["total"]
        == sum(data[k] for k in ("passed", "skipped", "expected_or_todo"))
    )
    return data


def check_db(root):
    directory = path_check(root, directory=True)
    require(
        directory != ROOT and ROOT not in directory.parents,
        "use a separate test directory",
    )
    db = directory / "regression.sqlite3"
    for p in directory.iterdir():
        require(
            p.name in (db.name, db.name + "-journal"), "use a dedicated test directory"
        )
        path_check(p)
    if not db.exists():
        os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    return path_check(db)


def _cached(row, token, i):
    body, checksum = row
    require(
        type(body) is bytes and len(body) < 65536 and digest(body) == checksum,
        "damaged receipt",
    )
    old, index, report = json.loads(body, object_pairs_hook=unique)
    require(
        old == token and number(index) and index == i,
        "stale receipt: use a new dedicated directory",
    )
    return validate(report)


# Select only already reviewed batches. No test names, commands or paths
# can enter the execution plan from a project file or a past receipt.
_STUDIO = (
    "project_lab.test_coverage_ranges",
    "project_lab.test_reel_coverage",
    "project_lab.test_studio_lessons",
    "project_lab.test_studio_review",
    "project_lab.test_studio_panels",
)


def _plan(profile):
    require(
        type(profile) is str and profile in ("full", "studio"),
        "unexpected local test profile",
    )
    if profile == "full":
        return tuple(range(len(audit.PROJECT_BATCHES)))
    chosen = []
    for name in _STUDIO:
        matches = [i for i, group in enumerate(audit.PROJECT_BATCHES) if name in group]
        require(len(matches) == 1, "unreviewed or duplicated batch")
        chosen.extend(matches)
    return tuple(sorted(set(chosen)))


def _check_profile(db, profile):
    require(
        db.execute("SELECT profile FROM selection LIMIT 2").fetchall() == [(profile,)],
        "stale receipt: use a new dedicated directory",
    )


def run(root, limit=None, *, profile="full"):
    plan = _plan(profile)
    if limit is None:
        limit = len(plan)
    require(number(limit, 1) and limit <= len(plan))

    def fingerprint():
        base = binding()
        if profile == "full":
            return base
        return digest(encoded(["project-local/1", profile, plan, base]))

    token = fingerprint()
    receipts = []
    done = reused = 0
    with closing(
        sqlite3.connect(check_db(root), timeout=0, isolation_level=None)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS result(part INTEGER PRIMARY KEY, body BLOB NOT NULL, checksum TEXT NOT NULL)"
        )
        # Validate the whole prefix before appending any new work. Each row is
        # checked again in the batch transaction after the preflight lock is released.
        for i, (part, body, checksum) in enumerate(
            db.execute("SELECT part,body,checksum FROM result ORDER BY part")
        ):
            require(
                number(part) and part == i < len(plan),
                "incomplete receipt prefix",
            )
            _cached((body, checksum), token, plan[i])
        # Bind the directory before the first child can be interrupted, even
        # if it never produces a receipt. Adopt older databases only after
        # verifying the entire existing prefix against this plan above.
        if not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='selection'"
        ).fetchone():
            db.execute("CREATE TABLE selection(profile TEXT NOT NULL PRIMARY KEY)")
            db.execute("INSERT INTO selection VALUES (?)", (profile,))
        _check_profile(db, profile)
        db.commit()
        for i, batch in enumerate(plan):
            # At most one group is uncommitted. Closing the process rolls it back.
            db.execute("BEGIN IMMEDIATE")
            _check_profile(db, profile)
            row = db.execute(
                "SELECT body,checksum FROM result WHERE part=?", (i,)
            ).fetchone()
            if row is None:
                if done == limit:
                    db.rollback()
                    break
                report = audit.run("project_lab", project_batch=batch)
                data = validate(report)
                body = encoded([token, batch, report])
                require(fingerprint() == token, "changed during run")
                db.execute("INSERT INTO result VALUES (?,?,?)", (i, body, digest(body)))
                done += 1
            else:
                data = _cached(row, token, batch)
                reused += 1
            db.commit()
            receipts.append(data)
    require(fingerprint() == token, "changed during run")
    totals = {
        k: sum(c[k] for c in receipts)
        for k in ("passed", "failed", "skipped", "expected_or_todo", "total")
    }
    return dict(
        fingerprint=token,
        groups=receipts,
        profile=profile,
        batches=[i + 1 for i in plan],
        profile_complete=len(receipts) == len(plan),
        complete=profile == "full" and len(receipts) == len(plan),
        ran=done,
        reused=reused,
        totals=totals,
        model_calls=0,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("root", type=Path)
    p.add_argument(
        "--limit", type=int, choices=range(1, len(audit.PROJECT_BATCHES) + 1)
    )
    p.add_argument("--profile", choices=("full", "studio"), default="full")
    args = p.parse_args()
    maximum = len(_plan(args.profile))
    if args.limit is not None and args.limit > maximum:
        p.error(f"--limit must be at most {maximum} for {args.profile}")
    result = run(args.root, args.limit, profile=args.profile)
    print(json.dumps(result, indent=2))
    if (
        not result["profile_complete"]
        or result["totals"]["skipped"]
        or (args.profile == "studio" and result["totals"]["expected_or_todo"])
    ):
        raise SystemExit(2)
