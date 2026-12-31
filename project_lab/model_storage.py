"""Offline estimate or one owner-selected flat GGUF directory. No downloads or changes."""

from argparse import ArgumentParser
import hashlib
import json
import os
from pathlib import Path
import stat

from media_lab.portable import digest, path_check, read, require, unique

PIN = "8993fbd3ba23687012ad009b61ef21dc5465c573a1ac7b6bfccf598ed0c11d19"


def catalogue():
    raw = read(Path(__file__).with_name("MODEL-OPTIONS.json"), 64 << 10)
    raw = raw.replace(b"\r\n", b"\n")
    require(digest(raw) == PIN, "candidate list changed")
    data = json.loads(raw, object_pairs_hook=unique)
    records = data["metadata"]
    require(sum(r["total_bytes"] for r in records) == data["bytes_total"])
    names = [f["name"].casefold() for r in records for f in r["files"]]
    require(len(set(names)) == len(names))
    return records


def _unchanged(a, b, *, opening=False):
    return (
        os.path.samestat(a, b)
        and a.st_size == b.st_size
        and a.st_mtime_ns == b.st_mtime_ns
        # Compare like timestamps across the Windows path/handle boundary.
        and (a.st_birthtime_ns == b.st_birthtime_ns if opening and os.name == "nt"
             else a.st_ctime_ns == b.st_ctime_ns)
        and b.st_nlink == 1
    )


def _verify(path, before, expected):
    # Stream only a requested known name with the expected length. Never
    # deserialize a model. Check the opened handle and final path separately.
    path_check(path)
    check = hashlib.sha256()
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        require(_unchanged(before, opened, opening=True))
        remaining = before.st_size
        while remaining:
            block = stream.read(min(remaining, 4 << 20))
            require(block)
            check.update(block)
            remaining -= len(block)
        require(not stream.read(1) and _unchanged(opened, os.fstat(stream.fileno())))
    require(_unchanged(before, path_check(path).lstat()))
    return check.hexdigest() == expected


def inventory(folder=None, *, verify=False):
    """Summarize logical file lengths. No recursive scan, unknown names or paths in output."""
    require(type(verify) is bool and (not verify or folder is not None))
    records = catalogue()
    wanted = {f["name"].casefold(): f for r in records for f in r["files"]}
    found = {}
    other_count = other_bytes = excluded = 0
    if folder is not None:
        base = path_check(folder, directory=True)
        require(base.parent != base, "select a dedicated model folder")
        initial = base.lstat()
        for i, entry in enumerate(base.iterdir()):
            require(i < 10000, "folder too large")
            info = entry.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & 0x400
            ):
                excluded += 1
                continue
            key = entry.name.casefold()
            if not entry.name.isascii() or key not in wanted:
                other_count += 1
                other_bytes += info.st_size
                continue
            require(key not in found, "ambiguous model file")
            found[key] = (entry, info)
        # Refuse ambiguous names before reading the first payload.
    models = []
    for model in records:
        files = []
        for f in model["files"]:
            match = found.get(f["name"].casefold())
            size = 0
            status = "planned" if folder is None else "missing"
            if match is not None:
                path, info = match
                size = info.st_size
                if size != f["bytes"]:
                    status = "size_mismatch"
                elif verify:
                    status = (
                        "verified"
                        if _verify(path, info, f["upstream_lfs_sha256"])
                        else "digest_mismatch"
                    )
                else:
                    status = "unchecked"
            files.append(
                dict(
                    name=f["name"],
                    expected_bytes=f["bytes"],
                    observed_bytes=size,
                    status=status,
                )
            )
        require(sum(f["expected_bytes"] for f in files) == model["total_bytes"])
        models.append(
            dict(
                model=model["model"],
                role=model["role"],
                files=files,
                expected_bytes=model["total_bytes"],
                observed_bytes=sum(f["observed_bytes"] for f in files),
                verified=all(f["status"] == "verified" for f in files),
            )
        )
    if folder is not None:
        final = path_check(base, directory=True).lstat()
        require(
            os.path.samestat(initial, final)
            and initial.st_mtime_ns == final.st_mtime_ns
        )
        require(all(_unchanged(info, path.lstat()) for path, info in found.values()))
    return dict(
        mode="plan" if folder is None else "verify" if verify else "sizes",
        expected_bytes=sum(m["expected_bytes"] for m in models),
        named_bytes=sum(m["observed_bytes"] for m in models),
        other_files=other_count,
        other_bytes=other_bytes,
        excluded_entries=excluded,
        models=models,
    )


def report(data):
    def gb(n):
        return f"{n / 1e9:.3f} GB"

    states = {
        "planned": "仅计划",
        "verified": "摘要相符",
        "size_mismatch": "大小不符",
        "unchecked": "未校验",
        "missing": "未找到",
        "digest_mismatch": "摘要不符",
    }
    lines = ["模型文件清单 · 逻辑大小，未测显存或推理"]
    for m in data["models"]:
        lines.append(f"{m['role']}   {m['model']}   预计 {gb(m['expected_bytes'])}")
        for f in m["files"]:
            size = (
                f["expected_bytes"] if data["mode"] == "plan" else f["observed_bytes"]
            )
            lines.append(f"  {states[f['status']]}   {gb(size)}   {f['name']}")
    lines.append(f"全选预计 {gb(data['expected_bytes'])}")
    if data["mode"] != "plan":
        lines.append(
            f"匹配文件名 {gb(data['named_bytes'])}   其他 {data['other_files']} 个文件共 {gb(data['other_bytes'])}   跳过 {data['excluded_entries']} 项"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = inventory(args.directory, verify=args.verify)
        print(json.dumps(result, ensure_ascii=False) if args.json else report(result))
        if args.verify and not all(m["verified"] for m in result["models"]):
            raise SystemExit(2)
    except (OSError, ValueError):
        parser.exit(2, "Cannot verify this local model inventory.\n")
