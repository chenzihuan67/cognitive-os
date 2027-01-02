"""Explicit, bounded continuation of owner-approved local calculations.

No background service, untrusted program selection, approval or automatic review.
One unit per dispatched attempt under the host's fixed principal and time window.
"""
import json
import re

from . import cpu, handoff, integer, local, projects, workflow_dag
from .nodes import NodeDriver, NodeRegistration, NodeRegistry, Principal, ProgramChanged, QuotaExhaustedError, SelectionChanged


class _Difference(NodeDriver):
    def _controlled(self, core, ticket, session, input_bytes):
        if not core.dispatch_current(ticket, local.NODE, local.pin()):
            raise PermissionError("calculation no longer authorized")
        output = local.calculate(input_bytes)
        cpu.store_object(core.path, ticket.attempt, output)
        return output


def run(path, selected, *, principal, confirmed, stop, project=None):
    return _run(path, selected, principal, confirmed, stop, project, None)


def run_projects(path, selected, *, principal, confirmed, stop):
    """Host-only explicit project per entry, sharing a single principal budget."""
    return _run(path, selected, principal, confirmed, stop, None, None, multiple=True)


def resume(path, package, selected_ids, *, expected_revision, principal, confirmed, stop, project=None,
           stop_event=None):
    """Host-only. A sender cannot choose the local revision, budget, or tasks."""
    if type(expected_revision) is not str or not re.fullmatch("[a-f0-9]{40}", expected_revision):
        raise ValueError("host must pin a full revision")
    if (type(selected_ids) is not list or not 1 <= len(selected_ids) <= 64
            or any(type(t) is not str for t in selected_ids) or len(set(selected_ids)) != len(selected_ids)):
        raise ValueError("explicit unique selection required")
    frozen = json.loads(handoff._canonical(package))
    workflow = cpu.FLOW if project is None else projects.flow(project)

    def in_scope(row):
        return row["workflow"] == workflow

    status = handoff._verify_package(path, frozen, expected_revision, in_scope)
    if status["unresolved"] or frozen["blockers"] or not set(selected_ids) <= set(status["resumable_tasks"]):
        raise PermissionError("checkpoint not ready for selected work")
    by_id = {item["task"]: item for item in frozen["pending_pool"]}
    selected = [{k: by_id[t][k] for k in ("task", "revision", "fingerprint")} for t in selected_ids]
    result = _run(path, selected, principal, confirmed, stop, project, frozen["authority_digest"],
                  stop_event=stop_event)
    checkpoint, _ = handoff._snapshot(path, revision_ref=expected_revision, blockers=(), next_step="",
                                      action_filter=in_scope)
    return dict(result, previous_digest=frozen["package_digest"], checkpoint=checkpoint)


def _run(path, selected, principal, confirmed, stop, project, checkpoint, *, multiple=False, stop_event=None):
    """Trusted host supplies the policy and a stop signal, not client data."""
    if (confirmed is not True or type(principal) is not Principal or principal.billing_scope != "local_free"
            or principal.provider != "local" or not callable(stop)):
        raise PermissionError("explicit local host policy required")
    if type(selected) is not list or not 1 <= len(selected) <= 64:
        raise ValueError("bounded selection required")
    core = cpu.owner_core(path)
    scopes = {}
    workflows = set()
    registry = NodeRegistry(budget_core=core)
    registry.register_principal(principal)
    registry.register_node(NodeRegistration(local.NODE, principal.principal_id, (local.CAPABILITY,),
                                            "local", local.pin()))
    driver = _Difference(registry, local.NODE)
    pending = {}
    terms = {}
    fields = {"task", "revision", "fingerprint"}
    if multiple:
        fields.add("project")
    for entry in selected:
        if type(entry) is not dict or set(entry) != fields:
            raise ValueError("expected task snapshot")
        entry = dict(entry)
        if multiple:
            project = entry.pop("project")
            projects.flow(project)
        integer(entry["revision"])
        task = entry["task"]
        info = cpu.inspect(path, task, project=project)
        if (task in pending or any(info[k] != v for k, v in entry.items())
                or info.get("approved_pin") != driver.registration.pin):
            raise PermissionError("stale or duplicate calculation")
        pending[task] = entry["revision"]
        terms[task] = (info["fingerprint"], info["until"])
        scopes[task] = project
        workflows.add(cpu.FLOW if project is None else projects.flow(project))
    order = [n["task"] for n in workflow_dag.selected_queue(path, tuple(sorted(workflows))) if n["task"] in pending]
    if len(order) != len(pending):
        raise PermissionError("selection no longer ready")
    review = []
    reason = "complete"
    for task in order:
        if stop() is not False:
            reason = "stopped"
            break
        info = cpu.inspect(path, task, project=scopes[task])
        if (info["state"] not in ("queued", "waiting_resource") or info["revision"] != pending[task]
                or (info["fingerprint"], info.get("until")) != terms[task]
                or info["pin"] != driver.registration.pin):
            reason = "changed"
            break
        try:
            result = driver.execute_task(core, task, input_bytes=local.encode(info["values"]),
                                         capability=local.CAPABILITY, expected_revision=pending[task],
                                         checkpoint=checkpoint, stop_event=stop_event, selected_terms=terms[task])
        except (ProgramChanged, SelectionChanged):
            reason = "changed"
            break
        except QuotaExhaustedError:
            reason = "budget"
            break
        if result is None:
            reason = "stopped" if stop_event is not None and stop_event.is_set() else "not_claimed"
            break
        review.append(task)
        if checkpoint is not None:
            # Own admissions change the digest. Retain the live unresolved-work
            # check and per-task revision checks on subsequent claims.
            checkpoint = ""
    return dict(review=review, reason=reason, budget=registry.quota_status(principal.principal_id))
