"""Translate the v1 registry into an application-independent run plan."""
from pathlib import Path

from check_instance import check_instance


def plan_project(filename, project):
    filename = Path(filename).resolve()
    config = check_instance(filename)
    root = filename.parent
    try:
        entry = config.get("projects", {})[project]
    except KeyError:
        raise ValueError(f"unknown project: {project}") from None

    def path(raw):
        return str((root / raw.replace(chr(92), "/")).resolve())

    return {
        "schema_version": 1,
        "project": project,
        "instance_root": str(root),
        "runtime": entry["runtime"],
        "workspace": path(entry["workspace"]),
        "read_collections": {
            name: path(config["collections"][name]["path"])
            for name in entry.get("read_collections", [])
        },
        "resources": {
            name: {"kind": config["resources"][name]["kind"]}
            for name in entry.get("resources", [])
        },
    }
