"""Validate a portable v1 instance registry (Python 3.11+)."""
import argparse
from pathlib import Path, PureWindowsPath
import tomllib


def check_instance(filename):
    with filename.open("rb") as stream:
        config = tomllib.load(stream)
    if type(config.get("schema_version")) is not int or config["schema_version"] != 1:
        raise ValueError("unsupported schema_version")
    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("routing: expected table")
    if "hub_model" in routing:
        hub = routing["hub_model"]
        if not isinstance(hub, str) or not hub or hub != hub.strip():
            raise ValueError("routing.hub_model: expected an exact local model name")
    if "hub_pool" in routing:
        members = routing["hub_pool"]
        if (not isinstance(members, list) or not members
                or any(not isinstance(m, str) or not m or m != m.strip() for m in members)
                or len(set(members)) != len(members)):
            raise ValueError("routing.hub_pool: expected distinct local model names")
        if "hub_model" in routing:
            raise ValueError("choose either hub_model or hub_pool")
    root = filename.resolve().parent
    paths = {}
    for group in ("resources", "collections", "projects"):
        entries = config.get(group, {})
        if not isinstance(entries, dict):
            raise ValueError(f"{group}: expected table")
        for name, item in entries.items():
            label = f"{group}.{name}"
            if not isinstance(item, dict):
                raise ValueError(f"{label}: expected table")
            if group == "resources":
                if not isinstance(item.get("kind"), str) or not item["kind"].strip():
                    raise ValueError(f"{label}.kind: expected resource kind")
                continue
            field = "path" if group == "collections" else "workspace"
            raw = item.get(field)
            if not isinstance(raw, str) or not raw or PureWindowsPath(raw).anchor:
                raise ValueError(f"{label}.{field}: expected relative path")
            path = (root / raw.replace(chr(92), "/")).resolve()
            if root not in path.parents:
                raise ValueError(f"{label}.{field}: outside instance")
            for other, owner in paths.items():
                if path == other or path in other.parents or other in path.parents:
                    raise ValueError(f"{label}.{field}: overlaps {owner}")
            paths[path] = label
            if group == "projects":
                if item.get("runtime") != "external":
                    raise ValueError(f"{label}.runtime: expected external")
                for key, targets in (("resources", "resources"), ("read_collections", "collections")):
                    refs = item.get(key, [])
                    if not isinstance(refs, list):
                        raise ValueError(f"{label}.{key}: expected list")
                    for ref in refs:
                        if not isinstance(ref, str) or ref not in config.get(targets, {}):
                            raise ValueError(f"{label}.{key}: unknown reference {ref!r}")
    return config


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", type=Path)
    args = parser.parse_args()
    try:
        check_instance(args.instance)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    print("Instance OK")
