"""Run an explicitly chosen, trusted executable in its project workspace."""
import subprocess

from ..policy import check_run


def run_external(plan, argv):
    if not argv or not argv[0]:
        raise ValueError("provide an explicit executable and arguments")
    workspace = check_run(plan)
    workspace.mkdir(parents=True, exist_ok=True)
    return subprocess.run(argv, cwd=workspace, shell=False, check=False).returncode
