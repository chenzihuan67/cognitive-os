"""One offline Windows test entry. Verify the extracted files before loading either lab."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

ROOT = Path(__file__).absolute().parent


def _require(ok):
    if not ok:
        raise ValueError("incomplete or modified offline test kit")


def _file(path, cap):
    info = path.lstat()
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_size <= cap
        and not getattr(info, "st_file_attributes", 0) & 0x400
    )
    with path.open("rb") as f:
        _require(os.path.samestat(info, os.fstat(f.fileno())))
        data = f.read(cap + 1)
    _require(len(data) == info.st_size)
    return data


def verify(root):
    """Detect incomplete extraction and accidental edits. The manifest is not a signature."""
    base = Path(root).absolute()
    if os.name == "nt":
        _require(re.fullmatch("[A-Za-z]:", base.drive) and ".." not in base.parts)
    for part in (*base.parents, base):
        info = part.lstat()
        _require(
            stat.S_ISDIR(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & 0x400
        )
    raw = _file(base / "SHA256SUMS.txt", 128 << 10)
    records = {}
    for line in raw.decode("utf8").splitlines():
        match = re.fullmatch(
            r"([0-9a-f]{64})  ((?:[A-Za-z0-9_]+/)?[A-Za-z0-9_][A-Za-z0-9._+-]*)", line
        )
        _require(match is not None)
        stamp, name = match.groups()
        _require(name.casefold() not in records)
        records[name.casefold()] = (name, stamp)
    _require(0 < len(records) <= 512)
    _require(
        all(
            k in records
            for k in (
                "one_windows.py",
                "check-windows.cmd",
                "project_lab/workbench_check.py",
                "media_lab/windows_accept.py",
                "mobilenetv2-7.onnx",
                "media_lab/requirements-camera.txt",
            )
        )
    )
    _require(sum(k.startswith("wheels/") and k.endswith(".whl") for k in records) == 11)
    dirs = {name.split("/")[0] for name, _ in records.values() if "/" in name}
    _require(dirs == {"wheels", "project_lab", "compute_lab", "media_lab"})
    total = 0
    remaining = set(records)
    for parent in [base, *[base / n for n in sorted(dirs)]]:
        for file in parent.iterdir():
            name = file.relative_to(base).as_posix()
            if name in dirs:
                st = file.lstat()
                _require(
                    stat.S_ISDIR(st.st_mode)
                    and not getattr(st, "st_file_attributes", 0) & 0x400
                )
                continue
            if name == "SHA256SUMS.txt" or re.fullmatch(
                r"media-result-[a-z0-9_]{8}\.json", name
            ):
                continue
            key = name.casefold()
            _require(key in remaining and records[key][0] == name)
            content = _file(file, 64 << 20)
            total += len(content)
            _require(
                total <= 200 << 20
                and hashlib.sha256(content).hexdigest() == records[key][1]
            )
            remaining.remove(key)
    _require(not remaining)
    return hashlib.sha256(raw).hexdigest()


def passed(report):
    if type(report) is not dict or set(report) != {
        "motion",
        "review",
        "recovery",
        "learning",
    }:
        return False
    return all(
        type(test) is dict
        and test.get("status") == "pass"
        and type(test.get("evidence")) is dict
        and bool(test["evidence"])
        for test in report.values()
    )


def replayed(item, provider):
    return (
        type(item) is dict
        and item.get("provider") == provider
        and all(
            type(item.get(key)) is int
            for key in (
                "input_frames",
                "reference_images",
                "retrievals",
                "resumed",
                "withdrawal_blocked",
                "unique_inputs",
                "secondary_changes",
            )
        )
        and 1 <= item["unique_inputs"] <= 32
        and 0 <= item["secondary_changes"] <= 2
        and item.get("input_frames") == 32
        and type(item.get("sampled_frames")) is int
        and 2 <= item["sampled_frames"] <= 32
        and item.get("reference_images") == 2
        and item.get("retrievals") == 6
        and type(item.get("query_inferences")) is int
        and item["query_inferences"] == 0
        and item.get("resumed") == 2
        and item.get("swapped_and_restored") is True
        and item.get("withdrawal_blocked") == 2
        and item.get("removed") is True
    )


def assess(report):
    vision = report.get("vision")
    records = vision.get("projects") if type(vision) is dict else {}
    if type(records) is not dict:
        records = {}
    local = (
        report.get("public_suite_passed") is True
        and report.get("cpu_vision_verified") is True
        and report.get("removed") is True
        and passed(report.get("project_tests"))
        and replayed(records.get("cpu"), "CPUExecutionProvider")
    )
    device = report.get("gpu_verified") is True and replayed(
        records.get("gpu"), "DmlExecutionProvider"
    )
    return dict(local=local, rtx3090_project=device, complete=local and device)


def main():
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 14)
        or sys.maxsize <= 2**32
        or len(sys.argv) != 1
    ):
        print("Windows x64 and CPython 3.14 required. No installation attempted.")
        return 2
    print(
        "Checking the extracted package. No downloads, accounts or network services.",
        flush=True,
    )
    try:
        mark = verify(ROOT)
    except (OSError, ValueError):
        print("Package incomplete or changed. No setup or tests attempted.")
        return 2
    sys.path.insert(0, str(ROOT))
    from media_lab.windows_accept import run

    try:
        result = run(projects=True, wait_seconds=0 if os.environ.get("CI") else 1200)
        summary = assess(result)
        from project_lab.report_check import check

        result.update(workbench=summary, manifest=mark)
        try:
            check(result, mark, assessor=assess)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            result["status"] = "unconfirmed"
            summary = assess({})
    except Exception as exc:
        result = {"status": "unconfirmed", "kind": type(exc).__name__}
        summary = assess(result)
    result.update(workbench=summary, manifest=mark)
    with tempfile.NamedTemporaryFile(
        dir=ROOT,
        prefix="media-result-",
        suffix=".json",
        delete=False,
        mode="w",
        encoding="utf-8",
    ) as f:
        json.dump(result, f, indent=2, allow_nan=False)
        print("Saved only in this folder:", Path(f.name).name)
    if summary["complete"]:
        print("PASS - CPU and RTX 3090 project checks")
        return 0
    if summary["local"]:
        print("Local project checks passed. RTX 3090 project path NOT confirmed.")
        return 3 if result["hardware"].get("rtx3090") == "detected" else 0
    print("INCOMPLETE - see the local report")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
