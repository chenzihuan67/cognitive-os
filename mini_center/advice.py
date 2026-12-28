"""Optional, project-free model advice. Only static plan data may leave here."""
import json

from cognitive_os.adapters.commercial import Approval
from .proposal import preview
from .templates import COLORS, TEMPLATES


def prompt(current):
    # Only the approved template/tone are relevant. No project, version or files.
    if (type(current) is not tuple or len(current) != 3 or type(current[0]) is not int
            or not 0 <= current[0] < 2**63 - 1 or type(current[1]) is not str
            or type(current[2]) is not str or current[1] not in TEMPLATES or current[2] not in COLORS):
        raise ValueError("invalid base")
    return json.dumps(dict(task="Suggest one different static starter. Return JSON with template and color only.",
                           template=current[1], color=current[2], templates=sorted(TEMPLATES),
                           colors=sorted(COLORS)), sort_keys=True)


def suggest(current, route, approval=None):
    if type(approval) is not Approval:
        raise PermissionError("disabled")
    answer = approval.complete(route, prompt(current))["response"]

    def fields(items):
        if len(items) != 2 or set(dict(items)) != {"template", "color"}:
            raise ValueError()
        return dict(items)

    try:
        if len(answer.encode()) > 256:
            raise ValueError()
        choice = json.loads(answer, object_pairs_hook=fields)
        if type(choice) is not dict or (choice["template"], choice["color"]) == current[1:]:
            raise ValueError()
        return preview(current, **choice)
    except Exception:
        raise ValueError("invalid advice") from None


def offline_check():
    """Local fixture, not a network adapter. Accepts no project or credentials."""
    from time import monotonic
    from cognitive_os.adapters.commercial import Route

    def fixture(route, request, deadline):
        return dict(model=route.model, status="completed", output=[
            dict(type="message", role="assistant", status="completed", content=[
                dict(type="output_text", text='{"template":"booking3","color":"blue"}')])])

    current = (0, "booking", "jade")
    route = Route("synthetic", "responses", "demo", 128)
    permission = Approval(route, prompt(current), exchange=fixture, deadline=monotonic()+30,
                          cost_source="api", max_extra=0)
    return dict(mode="offline_fixture", plan=suggest(current, route, permission))
