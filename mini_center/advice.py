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


def _fixture(current):
    from time import monotonic
    from cognitive_os.adapters.commercial import Route

    template = "catalog" if current[1] == "booking3" else "booking3"
    text = json.dumps(dict(template=template, color="blue"))

    def fixture(route, request, deadline):
        return dict(model=route.model, status="completed", output=[
            dict(type="message", role="assistant", status="completed", content=[
                dict(type="output_text", text=text)])])

    route = Route("synthetic", "responses", "demo", 128)
    permission = Approval(route, prompt(current), exchange=fixture, deadline=monotonic()+30,
                          cost_source="api", max_extra=0)
    return suggest(current, route, permission)


def offline_check():
    """Local fixture, not a network adapter. Accepts no project or credentials."""
    return dict(mode="offline_fixture", plan=_fixture((0, "booking", "jade")))


def review(desk, project, slot, ask, show, *, clock=None):
    """Foreground owner decision only. No reusable grant or project data in the prompt."""
    from time import monotonic
    from cognitive_os.studio_tools import require
    from . import jobs, snapshots, workspace

    now = monotonic if clock is None else clock
    app = desk.app
    require(type(app) is workspace.Rehearsal and app._mini_desk is desk, "仅限合成工作区")
    selected = slot, project
    with desk.lock, app.transaction() as studio, desk.packs.transaction() as db:
        require(app.selection == selected, "请重新选择项目")
        desk.open_project(studio, project)
        epoch = app.selection_epoch
        current = snapshots.current(db, project)
        modules = jobs._generation(desk, db)
    deadline = now() + 120
    # No database transaction or selection lock spans inference or console input.
    plan = _fixture(current)
    expected = current[0]
    _, template, color = plan["proposed"]
    require(plan["current"] == current and (template, color) != current[1:], "建议已变化")

    def live():
        require(app.selection_epoch is epoch and app.selection == selected
                and now() < deadline, "建议已失效")

    def check(save=False):
        with desk.lock, app.transaction() as studio, desk.packs.transaction() as db:
            live()
            desk.open_project(studio, project)
            require(jobs._generation(desk, db) == modules, "模块已变化")
            desk._check_review(db, project, expected, template, color, plan)
            live()
            if save:
                result = snapshots.save(db, project, expected, template, color)
                live()  # Raise inside the transaction if append outlasted the review.
                return result

    check()
    show("离线模拟建议 · 仅本次选择有效，限时 120 秒，不授权导出")
    workspace.show_change(plan, slot, show)
    check()
    if ask("输入 SAVE 追加此版，其他输入放弃建议 > ") != "SAVE":
        show("未保存")
        return
    result = check(save=True)
    show("已保存 " + workspace.label(result) + "，需逐端重新授权")
