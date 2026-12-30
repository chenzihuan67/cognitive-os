"""Offline rejection cases for a packaged Studio candidate. No project or client."""
from cognitive_os.adapters.commercial import Approval, Responses, Route, Text
from cognitive_os.studio_tools import require


def _reject(error, attempt):
    try:
        attempt()
    except error:
        return
    raise ValueError("offline policy accepted an invalid request")


def check_boundaries():
    """Fail the candidate if a disallowed request reaches even our memory fixture."""
    route = Route("synthetic", "chat", "demo", 128)
    other = Route("synthetic", "messages", "demo", 128)
    calls = []
    now = [1]

    def timeout(*_):
        calls.append(True)
        raise TimeoutError

    def approval(source="api", maximum=0):
        return Approval(route, "fixture", exchange=timeout, deadline=10,
                        cost_source=source, max_extra=maximum, clock=lambda: now[0])

    _reject(ValueError, lambda: Text(route, codec=Responses()))
    disabled = Text(route, exchange=timeout)
    _reject(PermissionError, lambda: disabled.generate_text("demo", "fixture"))
    for source, maximum in (("cli", 0), ("subscription", 0), ("api", None), ("api", 1)):
        _reject(PermissionError, lambda: approval(source, maximum))
    revoked = approval()
    revoked.revoke()
    expired = approval()
    now[0] = 10
    for grant, state in ((revoked, "revoked"), (expired, "expired")):
        _reject(PermissionError, lambda: grant.complete(route, "fixture"))
        require(grant.receipt() == dict(state=state, dispatched=False, capability="completion"),
                "offline approval rejection was not recorded")

    now[0] = 1
    allowed = approval()
    _reject(PermissionError, lambda: allowed.complete(other, "fixture"))
    _reject(PermissionError, lambda: allowed.complete(route, "different"))
    require(not calls and allowed.state == "ready", "offline approval leaked to a different request")
    _reject(RuntimeError, lambda: allowed.complete(route, "fixture"))
    _reject(PermissionError, lambda: allowed.complete(route, "fixture"))
    require(len(calls) == 1 and allowed.receipt() == dict(
        state="unknown", dispatched=True, capability="completion"), "offline transport retried or misreported")
