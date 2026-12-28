"""Data-only synthetic rollback. Never accept paths or deserialize an external DB."""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import re

from . import snapshots, workspace
from .templates import bundle
from cognitive_os.studio_tools import require

RECIPES = (("booking", "jade"), ("booking", "blue"), ("catalog", "jade"), ("catalog", "blue"))
ALL = RECIPES + (("booking3", "jade"), ("booking3", "blue"))
STATES = ("absent", "disabled", "enabled")
PLATFORMS = ("wechat", "douyin")
LIMIT = 128


def _stamp(payload):
    h = sha256(payload.encode("ascii"))
    for target in PLATFORMS:
        for recipe in (RECIPES if payload.startswith("COS1.") else ALL):
            data = bundle(target, *recipe)
            h.update(snapshots.validate(data, target, *recipe).encode("ascii"))
    return h.hexdigest()[:24]


def checkpoint(desk, slots):
    """Under the exclusive marker lock. Encode only validated enum ordinals."""
    fields = ["COS1"]
    with desk.packs.transaction() as db:
        states = [desk.packs._status(t, desk.packs.row(db, t)) for t in PLATFORMS]
        fields.append("".join(str(STATES.index(s)) for s in states))
        for project in slots:
            count = snapshots.current(db, project)[0]
            require(0 <= count <= LIMIT, "版本超出便携码上限")
            fields.append("".join(str(ALL.index(snapshots.read_version(db, project, i)[1:]))
                                  for i in range(1, count + 1)))
    if any(d in fields[2] + fields[3] for d in "45"):
        fields[0] = "COS2"
    payload = ".".join(fields)
    return payload + "." + _stamp(payload)


def restore(code):
    require(len(code) <= 300 and re.fullmatch(
        r"COS[12]\.[012]{2}\.[0-5]{0,128}\.[0-5]{0,128}\.[a-f0-9]{24}", code), "回退码格式不符")
    payload, stamp = code.rsplit(".", 1)
    require(stamp == _stamp(payload), "回退码或模板版本不符")
    _, states, *histories = payload.split(".")
    require((code.startswith("COS2.")) == any(d in "".join(histories) for d in "45"), "回退码版本不符")
    handle = workspace.create(())
    with workspace.reopen(handle) as (desk, slots):
        for target, state in zip(PLATFORMS, states):
            if state != "0":
                desk.packs.change("install", target)
            if state == "1":
                desk.packs.change("disable", target)
        for project, history in zip(slots, histories):
            for index, digit in enumerate(history):
                desk.save(project, index, *ALL[int(digit)])
        require(checkpoint(desk, slots) == code, "副本校验失败")
    return handle


@contextmanager
def local_page(app):
    from cognitive_os import studio_server
    require(hasattr(studio_server, "_local_dispatch"), "旧宿主仅支持离线控制台")
    from threading import Thread

    require(type(app) is workspace.Rehearsal and app._mini_demo is True, "仅允许合成工作区")
    http, url = studio_server.server(app)
    with http:
        worker = Thread(target=http.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        worker.start()
        try:
            yield url
        finally:
            http.shutdown()
            worker.join()


def console(ask=input, show=print):
    choice = ask("NEW 新建 / OPEN 重开 / WEB 本机网页重开 / RESTORE 回退到新副本 / 回车退出 > ")
    if not choice:
        return
    if choice == "NEW":
        handle = workspace.create(())
    elif choice in ("OPEN", "WEB"):
        handle = ask("完整重开号 > ").strip()
    elif choice == "RESTORE":
        code = ask("回退码（只恢复合成配方与模块状态） > ").strip()
        if ask("输入 COPY 建立新副本，原项目不变 > ") != "COPY":
            return
        handle = restore(code)
    else:
        raise ValueError("未知操作")
    approved = []
    with workspace.reopen(handle) as (desk, slots):
        show("重开号 " + handle)
        show("M 安装模块，E 编辑，A 授权，D 导出。退出显示回退码。")
        page = choice == "WEB"
        if page and ask("仅本机临时网页，终端授权后才能下载。输入 LOCAL 确认 > ") != "LOCAL":
            return
        with local_page(desk.app) if page else nullcontext() as url:
            if page:
                import webbrowser
                if not webbrowser.open(url):
                    show("未打开网页，请改用 OPEN。")
                    return
                show("授权后在网页刷新本机选择。网页和终端共用一次下载机会。")
            workspace.run(desk, slots, ask, show, approved=approved)
    # Only normal exit reaches this point. Release both page and workspace
    # before the child opens its own lease. Never drain older queued work.
    if approved:
        from .host import finish
        finish(handle, approved, show)
    with workspace.reopen(handle) as (desk, slots):
        try:
            show("回退码 " + checkpoint(desk, slots))
        except ValueError:
            show("未生成回退码。请用重开号保留原工作区并核对版本与模块。")
