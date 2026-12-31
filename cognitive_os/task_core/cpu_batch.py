"""Explicit, bounded continuation of owner-approved local calculations.

No background service, untrusted program selection, approval or automatic review.
One unit per dispatched attempt under the host's fixed principal and time window.
"""
from . import cpu, integer, local, projects, workflow_dag
from .nodes import NodeDriver, NodeRegistration, NodeRegistry, Principal, QuotaExhaustedError


class _Difference(NodeDriver):
    def _controlled(self, core, ticket, session, input_bytes):
        if not core.dispatch_current(ticket, local.NODE, local.pin()):
            raise PermissionError("calculation no longer authorized")
        output = local.calculate(input_bytes)
        cpu.store_object(core.path, ticket.attempt, output)
        return output


def run(path, selected, *, principal, confirmed, stop, project=None):
    """Trusted host supplies the policy and a stop signal, not client data."""
    if (confirmed is not True or type(principal) is not Principal or principal.billing_scope != "local_free"
            or principal.provider != "local" or not callable(stop)):
        raise PermissionError("explicit local host policy required")
    if type(selected) is not list or not 1 <= len(selected) <= 64:
        raise ValueError("bounded selection required")
    core = cpu.owner_core(path)
    workflow = cpu.FLOW if project is None else projects.flow(project)
    registry = NodeRegistry(budget_core=core)
    registry.register_principal(principal)
    registry.register_node(NodeRegistration(local.NODE, principal.principal_id, (local.CAPABILITY,),
                                            "local", local.pin()))
    driver = _Difference(registry, local.NODE)
    pending = {}
    for entry in selected:
        if type(entry) is not dict or set(entry) != {"task", "revision", "fingerprint"}:
            raise ValueError("expected task snapshot")
        integer(entry["revision"])
        task = entry["task"]
        info = cpu.inspect(path, task, project=project)
        if (task in pending or any(info[k] != v for k, v in entry.items())
                or info.get("approved_pin") != driver.registration.pin):
            raise PermissionError("stale or duplicate calculation")
        pending[task] = entry["revision"]
    order = [n["task"] for n in workflow_dag.runnable_queue(path, workflow) if n["task"] in pending]
    if len(order) != len(pending):
        raise PermissionError("selection no longer ready")
    review = []
    reason = "complete"
    for task in order:
        if stop() is not False:
            reason = "stopped"
            break
        info = cpu.inspect(path, task, project=project)
        if info["state"] not in ("queued", "waiting_resource") or info["revision"] != pending[task]:
            reason = "changed"
            break
        try:
            result = driver.execute_task(core, task, input_bytes=local.encode(info["values"]),
                                         capability=local.CAPABILITY, expected_revision=pending[task])
        except QuotaExhaustedError:
            reason = "budget"
            break
        if result is None:
            reason = "not_claimed"
            break
        review.append(task)
    return dict(review=review, reason=reason, budget=registry.quota_status(principal.principal_id))
