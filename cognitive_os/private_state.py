"""Private paths shared by runtime databases."""
from pathlib import Path

from check_instance import check_instance
from .policy import check_run


class UnfinishedCopy(ValueError):
    """Fixed message for a selected but unavailable archive payload."""


def require_finished_copy(root):
    """Refuse the two archive payload locations before any runtime writes.

    Only probe the fixed control names next to a selected payload. No search
    for instances or reading of archived data. A missing marker is not proof
    of integrity. Continue to require the independent anchor for restoration.
    """
    if root.name.casefold() not in ('data', 'unverified'):
        return
    for name in ('INCOMPLETE', 'QUARANTINE.json'):
        try:
            (root.parent / name).lstat()
        except FileNotFoundError:
            continue
        raise UnfinishedCopy("副本尚未完成或仅供隔离抢救，请保留原件并核对冷备。")


def require_live_access(root):
    """Offline copies may supply evidence but cannot renew network grants."""
    require_finished_copy(root)
    if root.name.casefold() != "data":
        return
    try:
        (root.parent / "index.json").lstat()
    except FileNotFoundError:
        return
    try:
        state = root / ".cognitive-os"
        if state.resolve() != state:
            raise UnfinishedCopy("副本的远程状态目录不能重定向。")
        (state / "remote-access.sqlite3").lstat()
    except FileNotFoundError:
        return
    raise UnfinishedCopy("冷备或回退副本只供离线核对，不能用历史设置恢复远程许可。")


def state_database(instance, filename):
    instance = Path(instance).resolve()
    if filename == "remote-access.sqlite3":
        require_live_access(instance.parent)
    require_finished_copy(instance.parent)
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
