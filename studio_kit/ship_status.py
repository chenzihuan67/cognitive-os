"""One status query through a trusted caller. No transport, login, or retries."""
import re

HOLDS = ("origin_resume_disabled", "connector_resume_disabled",
         "vault_verifying", "unresolved_tasks", "state_unavailable")


def _summary(data):
    if type(data) is not dict or type(data["last_supervised_start"]) is not dict:
        raise ValueError
    last = data["last_supervised_start"]
    active, previous, pending, trial = (data[k] for k in ("active", "previous", "pending", "trial"))
    for value in (active, previous, pending, trial, last["commit"]):
        if value is not None and (type(value) is not str or not re.fullmatch("[0-9a-f]{40}", value)):
            raise ValueError
    if (trial is not None and trial != active) or (active is not None and active == previous):
        raise ValueError
    phase, hold = last["state"], data["restart_hold"]
    if type(phase) is not str or phase not in ("starting", "ready", "stopped"):
        raise ValueError
    if hold is not None and (type(hold) is not str or hold not in HOLDS):
        raise ValueError
    if type(data["automatic"]) is not bool or type(data["trusted"]) is not bool:
        raise ValueError

    # The supervisor can report a ready child long after a connection ends.
    # Neither file presence nor a clear hold proves signature or qualification.
    blockers = []
    if not data["trusted"]:
        blockers.append("trust_file_missing")
    if not data["automatic"]:
        blockers.append("automatic_disabled")
    if last["commit"] != active:
        blockers.append("selection_changed")
    if phase != "ready":
        blockers.append("last_start_not_ready")
    if trial:
        blockers.append("trial")
    if hold:
        blockers.append(hold)
    return dict(state="reported", active=active, previous=previous, pending=pending,
                trial=trial, last_start=phase, blockers=blockers,
                automatic_switch="blocked" if blockers else
                ("qualification_unconfirmed" if pending else "no_pending"))


def read_status(call):
    """call(action, args) returns the original decoded result, never a session."""
    try:
        summary = _summary(call("updateStatus", {}))
    except Exception:
        # Never propagate a transport error body or reuse a previous result.
        summary = dict(state="unverified", automatic_switch="unknown")
    return dict(summary, connection="not_checked", developer_access="not_checked")
