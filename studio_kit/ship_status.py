"""One status query through a trusted caller. No transport, login, or retries."""
import re

HOLDS = ("origin_resume_disabled", "connector_resume_disabled",
         "vault_verifying", "unresolved_tasks", "model_install_pending", "state_unavailable")


def _registrations(data, history):
    """A legacy history can prove a matching registration, never its absence."""
    exact = "selection_records" in data
    pair = data.get("selection_records")
    if exact and (type(pair) is not dict or set(pair) != {"active", "previous"}
                  or "releases" not in data or type(history) is not list or len(history) > 20):
        raise ValueError
    result = {}
    for name in ("active", "previous"):
        commit = data[name]
        state = "unconfirmed" if commit else "not_selected"
        if exact:
            row = pair[name]
            allowed = ("missing", "qualified", "not_qualified") if commit else ("not_selected",)
            if (type(row) is not dict or set(row) != {"commit", "state"} or
                    row["commit"] != commit or row["state"] not in allowed):
                raise ValueError
            state = row["state"]
        if commit:
            matches = [r for r in history if type(r) is dict and r.get("commit") == commit]
            if matches:
                if len(matches) != 1 or type(matches[0].get("state")) is not str:
                    raise ValueError
                observed = "qualified" if matches[0]["state"] == "qualified" else "not_qualified"
                if observed != (state if exact else "qualified"):
                    raise ValueError
                state = observed
        result[name] = state
    return result


def _registration_issue(records):
    return any(state in ("not_qualified", "missing") for state in records.values())


def _summary(data):
    if type(data) is not dict or type(data["last_supervised_start"]) is not dict:
        raise ValueError
    last = data["last_supervised_start"]
    active, previous, pending, trial = (data[k] for k in ("active", "previous", "pending", "trial"))
    for value in (active, previous, pending, trial, last["commit"]):
        if value is not None and (type(value) is not str or not re.fullmatch("[0-9a-f]{40}", value)):
            raise ValueError
    if ((trial is not None and trial != active) or
            (previous is not None and (active is None or previous == active)) or
            (pending is not None and pending in (active, previous))):
        raise ValueError
    phase, hold = last["state"], data["restart_hold"]
    if type(phase) is not str or phase not in ("starting", "ready", "stopped"):
        raise ValueError
    if hold is not None and (type(hold) is not str or hold not in HOLDS):
        raise ValueError
    if type(data["automatic"]) is not bool or type(data["trusted"]) is not bool:
        raise ValueError
    responding = data.get("responding_slot", "unconfirmed")
    if (responding not in ("selected", "different", "unconfirmed") or
            (responding == "selected" and active is None)):
        raise ValueError
    feed = data.get("feed_at_launch", "unconfirmed")
    if (feed not in ("requested", "not_requested", "pinned", "unconfirmed") or
            (feed != "unconfirmed" and responding != "selected") or
            (feed == "pinned" and trial is not None)):
        raise ValueError

    checks = data.get("entry_checks_at_launch", "unconfirmed")
    if (checks not in ("matching_v1", "unconfirmed") or
            (checks == "matching_v1" and (feed == "unconfirmed" or trial is not None or
                                         phase != "ready" or last["commit"] != active))):
        raise ValueError

    # The supervisor can report a ready child long after a connection ends.
    # Neither file presence nor a clear hold proves signature or qualification.
    blockers = []
    # Older hosts may omit the bounded history. Use a matching row only.
    history = data.get("releases", [])
    registrations = _registrations(data, history)
    pending_states = ("staged", "deferred", "probing", "qualified")
    rows = ([row for row in history if type(row) is dict and row.get("commit") == pending]
            if pending else [])
    if rows:
        if len(rows) != 1 or rows[0].get("state") not in pending_states:
            raise ValueError
        if rows[0]["state"] == "deferred":
            blockers.append("windows_python_313_required"
                            if rows[0].get("reason") == "windows_python_313_required"
                            else "switch_deferred")
    if not data["trusted"]:
        blockers.append("trust_file_missing")
    if not data["automatic"]:
        blockers.append("automatic_disabled")
    if feed == "pinned":
        blockers.append("pinned_launch")
    if last["commit"] != active:
        blockers.append("selection_changed")
    if responding == "different":
        blockers.append("responding_slot_changed")
    if phase != "ready":
        blockers.append("last_start_not_ready")
    if trial:
        blockers.append("trial")
    if hold:
        blockers.append(hold)
    return dict(state="reported", active=active, previous=previous, pending=pending,
                trial=trial, last_start=phase, blockers=blockers,
                responding_slot=responding, supervisor="not_checked", feed_at_launch=feed,
                entry_checks_at_launch=checks,
                selection_records=registrations, signature="not_checked",
                backup="not_checked", rollback="not_checked",
                automatic_switch="unknown" if responding == "different" or _registration_issue(registrations) else
                "blocked" if blockers else
                ("qualification_unconfirmed" if pending else "no_pending"))


def _outcome(data, summary, target):
    """Compare an exact release locally. Neither history nor ready proves installation."""
    history = data.get("releases", [])
    if (_registration_issue(summary["selection_records"]) or
            summary["responding_slot"] == "different" or type(history) is not list or
            len(history) > 20 or any(type(row) is not dict or type(row.get("commit")) is not str
            or not re.fullmatch("[0-9a-f]{40}", row["commit"]) for row in history)):
        return "unverified"
    matches = [row for row in history if row["commit"] == target]
    if len(matches) > 1:
        return "unverified"
    if summary["trial"] == target:
        return "trial"
    if summary["active"] == target:
        last = data["last_supervised_start"]
        if last["commit"] != target or last["state"] != "ready":
            return "selected"
        if summary["responding_slot"] != "selected":
            return "selected_last_ready"
        return "responding_last_ready"
    if summary["previous"] == target:
        return "previous"
    if summary["pending"] == target:
        if not matches:
            return "pending"
        return {"deferred": "deferred", "probing": "checking", "staged": "pending",
                "qualified": "pending_qualified"}[matches[0]["state"]]
    if not matches:
        return "not_in_view"
    return {"rejected": "rejected_or_rolled_back", "superseded": "superseded_or_withdrawn",
            "interrupted": "interrupted", "timed_out": "timed_out",
            "qualified": "past_qualification"}.get(matches[0].get("state"), "unverified")


def read_status(call, *, target=None):
    """Use a trusted caller once. The optional target stays in this process."""
    try:
        if target is not None and (type(target) is not str or not re.fullmatch("[0-9a-f]{40}", target)):
            raise ValueError
        data = call("updateStatus", {})
        summary = _summary(data)
        if target is not None:
            summary["target_outcome"] = _outcome(data, summary, target)
    except Exception:
        # Never propagate a transport error body or reuse a previous result.
        summary = dict(state="unverified", automatic_switch="unknown")
        if target is not None:
            summary["target_outcome"] = "unverified"
    return dict(summary, connection="not_checked", developer_access="not_checked")
