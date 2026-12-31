"""Optional, project-free model advice. Only static plan data may leave here."""
import json

from cognitive_os.adapters.commercial import Approval, Route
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


_PROTOCOLS = ("chat", "messages", "responses")


def _check_protocol(current, protocol):
    from time import monotonic

    if type(protocol) is not str or protocol not in _PROTOCOLS:
        raise ValueError("unsupported offline protocol")
    question = prompt(current)
    template = "catalog" if current[1] == "booking3" else "booking3"
    text = json.dumps(dict(template=template, color="blue"))

    def fixture(route, request, deadline):
        # Check the wire shape separately from the codec. Never send a request.
        if protocol in ("chat", "messages"):
            expected = dict(model="demo", max_tokens=128,
                            messages=[dict(role="user", content=question)])
        else:
            expected = dict(model="demo", input=question, max_output_tokens=128, store=False)
        if request != expected:
            raise ValueError("unexpected request")
        if protocol == "chat":
            return dict(model=route.model, choices=[dict(finish_reason="stop",
                        message=dict(role="assistant", content=text))])
        if protocol == "messages":
            return dict(model=route.model, type="message", role="assistant",
                        stop_reason="end_turn", content=[dict(type="text", text=text)])
        return dict(model=route.model, status="completed", output=[
            dict(type="message", role="assistant", status="completed", content=[
                dict(type="output_text", text=text)])])

    route = Route("synthetic", protocol, "demo", 128)
    permission = Approval(route, question, exchange=fixture, deadline=monotonic()+30,
                          cost_source="api", max_extra=0)
    return suggest(current, route, permission), permission.receipt()


def _compare(current, protocol, *, guard=None):
    """Compare against the selected revision. No protocol may rescue a failed one."""
    if type(protocol) is not str or protocol not in (*_PROTOCOLS, "all"):
        raise ValueError("unsupported offline protocol")
    expected = preview(current, "catalog" if current[1] == "booking3" else "booking3", "blue")
    checked = {}
    for name in _PROTOCOLS if protocol == "all" else (protocol,):
        if guard is not None:
            guard()
        plan, receipt = _check_protocol(current, name)
        if (plan != expected or type(receipt) is not dict or receipt.get("dispatched") is not True
                or receipt != dict(state="delivered", dispatched=True, capability="completion")):
            raise ValueError("offline comparison failed")
        checked[name] = receipt
    return expected, checked


def _fixture(current):
    return _compare(current, "responses")[0]


def offline_check(protocol=None):
    """Local fixture, not a network adapter. Accepts no project or credentials."""
    current = (0, "booking", "jade")
    if protocol is None:
        return dict(mode="offline_fixture", plan=_fixture(current))
    expected, checked = _compare(current, protocol)
    if protocol == "all":
        from .advice_check import check_boundaries
        check_boundaries()
    return dict(mode="offline_fixture", transport="memory", external_requests=0,
                protocols=checked, plan=expected)


def review(desk, project, slot, ask, show, *, clock=None, protocol=None):
    """Foreground owner decision only. No reusable grant or project data in the prompt."""
    from time import monotonic
    from cognitive_os.studio_tools import require
    from . import delivery, jobs, snapshots, workspace

    if protocol is not None and (type(protocol) is not str or protocol not in (*_PROTOCOLS, "all")):
        show("请选择 B chat、B messages、B responses 或 B all。未请求建议。")
        return
    now = monotonic if clock is None else clock
    app = desk.app
    selected = slot, project
    with delivery._selected(desk, project, slot) as (db, scope):
        epoch = app.selection_epoch
        current = snapshots.current(db, project)
        modules = jobs._generation(desk, db)
    deadline = now() + 120

    def live():
        require(app.selection_epoch is epoch and app.selection == selected
                and now() < deadline and jobs._scope(desk) == scope, "建议已失效")

    # No database transaction or selection lock spans inference or console input.
    if protocol is None:
        plan = _fixture(current)
        names = "responses"
    else:
        plan, checked = _compare(current, protocol, guard=live)
        names = " / ".join(checked)
    expected = current[0]
    _, template, color = plan["proposed"]
    require(plan["current"] == current and (template, color) != current[1:], "建议已变化")

    def check(save=False):
        with delivery._selected(desk, project, slot, reserve_project=save) as (db, _):
            live()
            require(jobs._generation(desk, db) == modules, "模块已变化")
            desk._check_review(db, project, expected, template, color, plan)
            live()
            if save:
                result = snapshots.save(db, project, expected, template, color)
                require(result == plan["proposed"] == snapshots.current(db, project), "建议版本回读不符")
                live()  # Raise inside the transaction if append outlasted the review.
                return result

    check()
    show("离线模拟建议 · " + names + " · 仅文本 · 内存模拟，未联网或计费")
    show("模拟文本已收到，方案尚未保存。仅本次选择有效，限时 120 秒，不授权导出。")
    workspace.show_change(plan, slot, show)
    check()
    if ask("输入 SAVE 追加此版，其他输入放弃建议 > ") != "SAVE":
        show("未保存")
        return
    result = check(save=True)
    show("已保存 " + workspace.label(result) + " · " + names + " 离线建议，需逐端重新授权")
