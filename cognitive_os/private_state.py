"""Private paths shared by runtime databases."""
from pathlib import Path

from check_instance import check_instance
from .policy import check_run


def state_database(instance, filename):
    instance = Path(instance).resolve()
    config = check_instance(instance)
    root = instance.parent
    state = root / ".cognitive-os"
    check_run({"instance_root": str(root), "workspace": str(state)})
    if state.resolve() != state:
        raise ValueError("private state directory must not redirect")
    for group, field in (("collections", "path"), ("projects", "workspace")):
        for entry in config.get(group, {}).values():
            path = (root / entry[field].replace(chr(92), "/")).resolve()
            if path == state or state in path.parents or path in state.parents:
                raise ValueError("private state overlaps registered data")
    state.mkdir(exist_ok=True)
    database = state / filename
    if database.is_symlink() or database.resolve() != database:
        raise ValueError("private database must not redirect")
    return database
