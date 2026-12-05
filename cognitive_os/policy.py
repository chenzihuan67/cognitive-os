"""Deployment checks, not a sandbox or OS access-control system."""
from pathlib import Path


def check_run(plan):
    root = Path(plan["instance_root"]).resolve()
    checkout = Path(__file__).resolve().parents[1]
    if root == checkout or checkout in root.parents or root in checkout.parents:
        raise ValueError("run requires a private instance outside the checkout")
    workspace = Path(plan["workspace"]).resolve()
    if root not in workspace.parents:
        raise ValueError("workspace outside instance")
    return workspace
