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


def run(root, limit=None):
    if limit is None:
        limit = len(audit.PROJECT_BATCHES)
    require(number(limit, 1) and limit <= len(audit.PROJECT_BATCHES))
    token = binding()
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
                number(part) and part == i < len(audit.PROJECT_BATCHES),
                "incomplete receipt prefix",
            )
            _cached((body, checksum), token, i)
        db.commit()
        for i in range(len(audit.PROJECT_BATCHES)):
            # At most one group is uncommitted. Closing the process rolls it back.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT body,checksum FROM result WHERE part=?", (i,)
            ).fetchone()
            if row is None:
                if done == limit:
                    db.rollback()
                    break
                report = audit.run("project_lab", project_batch=i)
                data = validate(report)
                body = encoded([token, i, report])
                require(binding() == token, "changed during run")
                db.execute("INSERT INTO result VALUES (?,?,?)", (i, body, digest(body)))
                done += 1
            else:
                data = _cached(row, token, i)
                reused += 1
            db.commit()
            receipts.append(data)
    require(binding() == token, "changed during run")
    totals = {
        k: sum(c[k] for c in receipts)
        for k in ("passed", "failed", "skipped", "expected_or_todo", "total")
    }
    return dict(
        fingerprint=token,
        groups=receipts,
        complete=len(receipts) == len(audit.PROJECT_BATCHES),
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
    args = p.parse_args()
    result = run(args.root, args.limit)
    print(json.dumps(result, indent=2))
    if not result["complete"] or result["totals"]["skipped"]:
        raise SystemExit(2)
