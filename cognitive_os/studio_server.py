"""Separate opt-in owner session on an ephemeral loopback port."""
import base64
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import re
import sqlite3
import webbrowser

from init_instance import initialize
from .studio import Studio
from .model_assets import Assets
from . import studio_xl as xl
from . import studio_tools as tools
from .vault_candidate import plain
from .private_state import state_database
from .task_core.workspace import CoreWorkspace


def build_label():
    """Expose only a short checkout revision, never a repository or user path."""
    release=os.environ.get("COGNITIVE_SHIP_RELEASE","")
    if re.fullmatch(r"[0-9a-f]{40}",release):return release[:7]
    git = Path(__file__).resolve().parents[1] / ".git"
    try:
        head = (git/"HEAD").read_text(encoding="ascii").strip()
        if re.fullmatch(r"ref: refs/heads/[A-Za-z0-9_/-]+",head):
            head = (git/head[5:]).read_text(encoding="ascii").strip()
        if re.fullmatch(r"[0-9a-f]{40}",head):
            return head[:7]
    except (OSError,UnicodeError):
        pass
    return None


# Freeze the revision at process start. Pulling files cannot update a running backend.
BUILD = build_label()


def valid_detail_pin(pin):
    from .ollama_adapter import catalog_digest
    return catalog_digest(pin) is not None


def inspect_model(app, name, approved=None, *, expected_pin=None):
    from .studio_profiles import managed
    def check(pin):
        if expected_pin is not None and pin!=expected_pin:
            raise tools.ModelDirectoryChanged("模型目录有变，请刷新后再核对")
        if approved is not None:
            approved(pin)
        # A rejected trial cannot be used for inspection, including from
        # the unload screen. The separate explicit unload path is unchanged.
        app.check_model_origin("text", name, pin)
        access = getattr(app, "remote_access", None)
        if access is not None and managed(name,pin):
            access.grant_revision(name,check_files=True)
    return tools.inspect_model(name, check)


def dispatch(app, action, args, *, request_role=None):
    if isinstance(app, CoreWorkspace):
        raise ValueError("隔离工作台仅供本机会话核对状态")
    if action == "remoteOwner":
        # Only the original local Studio owner token may reach this dispatcher
        # directly. The remote origin has an independent allowlisted dispatcher.
        tools.require(hasattr(app, "remote_access"), "仅统一启动入口支持远程设置")
        from .remote_access import Denied
        try:
            return app.remote_access.owner(**args)
        except Denied as exc:
            # Only the local owner can see setup guidance. Never echo supplied values.
            if args.get("operation") in ("personalModel","personalModelClose","personalModelReapprove"):
                raise ValueError("无法确认设备、许可或安装状态。请刷新私人模型许可核对原记录，勿重复提交。") from None
            hints = {
                "Model permissions changed": "模型许可已变化或页面版本过旧。未保存设置，请重新打开远程访问设置核对。",
                "Model requires verified local install": "此型号或摘要须经原工作台核验。请在本机私人模型许可中查看，未保存设置。",
                "Already configured": "已有远程配置，请刷新后使用账号和入口管理，原设置未覆盖。",
                "Listener unavailable": "本机监听端口不可用。请检查是否已有工作台占用，或核对远程端口设置。",
                "Install requirements-remote.txt before enabling": "请先运行 start-remote-prerequisites.cmd，再重新启动工作台。",
                "Password must contain 16–256 characters": "密码长度需在 16 到 256 个字符之间。",
                "One application account per Access identity": "该 Access 身份已绑定其他账号，请为测试使用独立身份。",
                "Personal access requires verified user identity": "私人账号需要独立的邮箱身份。",
                "Create an active test account first": "请先创建至少一个有效的访问账号。",
                "Enable authenticated origin first": "请先启用独立远程入口。",
                "Require a protected HTTPS hostname, limited expiry and local owner confirmation":
                    "请核对主机名、入口有效期和 HTTPS 保护确认框。",
            }
            raise ValueError(hints.get(str(exc), "请检查账号、授权时长和模型摘要后重试。")) from None
    if action in ("assetPage","assetStart","assetCancel","assetStatus","assetPreview"):
        manager = app.assets
        return {"assetPage":manager.page, "assetStart":manager.start,
                "assetPreview":manager.preview,"assetCancel":manager.cancel, "assetStatus":manager.status}[action](**args)
    if action == "performanceRead":
        from .performance import read
        return read(app,**args)
    if action == "snapshot":
        data = app.snapshot()
        access = getattr(app, "remote_access", None)
        if access is not None:
            access.snapshot_hints(data)
        return {**data,"build":BUILD,"remote_configurable":access is not None}
    if action == "diagnostics":
        from .studio_profiles import annotate
        data = tools.diagnostics(legacy=True) if args.get("legacy") is True else tools.diagnostics()
        if data.get("models"):
            data = dict(data, models=annotate(data["models"], getattr(app, "model_origin", None)))
        with app.assets.db() as db:
            models,loras = xl.options(db)
        if models or loras:
            try:
                tools.require(tools.comfy.engine_version()=="0.48.0","图片引擎版本不符")
                data["comfy"] = list(data.get("comfy") or []) + models
                data["loras"] = loras
            except Exception:
                data["comfy_note"] = "已部署权重，请启动 start-image-local.cmd 后刷新设备。"
        return data
    if action=="freeComfy":
        return xl.release(app)
    if action=="describe" and args.get("kind") not in ("image","comfy"):
        tools.require(args.get("kind") in ("text","load","unload","embedding") and
                      (set(args)=={"kind","name"} or
                       set(args)=={"kind","name","pin"} and valid_detail_pin(args["pin"])), "模型详情参数不符")
        return inspect_model(app,args["name"],expected_pin=args.get("pin"))
    if action=="describe" and args.get("kind")=="comfy" and args.get("name")!=tools.comfy.NAME:
        return xl.profile(app.assets,args["name"],args.get("lora",""))
    if action == "submit" and args.get("kind") == "import":
        # Local desktop picker only. Reject any attempt to pass a client path.
        tools.require(not args.get("data"), "导入不得附带文件内容")
    if action == "submit":
        tools.require("request_role" not in args and "personal_request" not in args, "提交来源由工作台核对")
        if request_role is not None:
            args["request_role"] = request_role
        args["raw"] = base64.b64decode(args.pop("data"),validate=True)
    if action == "conversationRead":
        tools.require(set(args)=={"project","anchor"},"对话读取参数不符")
        return app.conversation_read(**args,request_role=request_role)
    if action == "result":
        suffix, raw = app.result(**args)
        return dict(suffix=suffix,data=base64.b64encode(raw).decode())
    methods = dict(project=app.project, submit=app.submit, run=app.run, decide=app.decide,
                   close=app.close_project, draft=app.draft, describe=tools.describe)
    return methods[action](**args)


def _local_dispatch(app, action, args):
    """Only local handlers can consume offers made by a trusted host."""
    if isinstance(app, CoreWorkspace):
        return app.local_request(action, args)
    if getattr(app, "_mini_demo", False):
        if action == "diagnostics":
            return {}
        tools.require(action in ("snapshot", "miniExport"), "临时开发中心仅开放示例下载")
    mini = getattr(app, "_mini_desk", None)
    if mini is not None and action == "miniExport":
        try:
            return mini.export(args)
        except Exception:
            raise ValueError("模块或本次下载已失效，请刷新核对") from None
    desk = getattr(app, "_owner_desk", None)
    if desk is not None and action == "reviewAvailable":
        # Compare only. Never acquire a handle or extend the active page's lease.
        return desk.signal(action, args) is True
    if desk is not None and action in ("reviewOpen", "reviewHere", "reviewLeave"):
        return desk.signal(action, args)
    # The separate remote handler already owns this non-reentrant lock.
    # Never take a lane or a permission flag from the browser.
    access = getattr(app, "remote_access", None)
    if access is not None and action in ("run", "freeComfy"):
        gpu = action == "freeComfy"
        if action == "run":
            tools.require(set(args) == {"ident"}, "请核对任务编号")
            with app.transaction(False) as db:
                row = db.execute("SELECT lane FROM tasks WHERE id=?", (args["ident"],)).fetchone()
                tools.require(row and row[0] in ("gpu", "cpu"), "无法核对任务通道")
                gpu = row[0] == "gpu"
        if gpu:
            from .remote_access import LaneBusy
            try:
                with access.gpu_guard():
                    return dispatch(app, action, args)
            except LaneBusy:
                raise ValueError("本机资源正在使用或状态未确认，本次未执行。请先核对原任务。") from None
    result = dispatch(app, action, args)
    if action == "diagnostics" and result.get("models"):
        review = access.checked_catalog if access is not None else app.review_imports
        result = dict(result, models=review(result["models"]))
    if action == "diagnostics" and access is not None:
        result = dict(result)
        access.install_hint(result)
    if getattr(app, "_mini_demo", False):
        result["mini_demo"] = True
    if mini is not None and action == "snapshot":
        try:
            result["mini_offers"] = mini.offers(result["projects"])
        except Exception:
            # An unavailable optional package store must not break ordinary Studio.
            result["mini_offers"] = []
    if desk is not None and action == "snapshot":
        desk.label_receipts(result["tasks"])
        offer = desk.signal(action, args)
        if offer:
            result["local_review"] = offer
    return result


def server(app, companion_port=None):
    if companion_port is not None and (type(companion_port) is not int or not 1 <= companion_port <= 65535):
        raise ValueError("invalid companion port")
    core_view = isinstance(app, CoreWorkspace)
    if core_view:
        from .task_core.dialogue import SessionDraft
        from .task_core.writing import SessionEdit
        writing_edit = SessionEdit()
        dialogue_draft = SessionDraft()
    if not core_view and not getattr(app, "_mini_demo", False):
        app.assets = Assets(app.path.parent, app)
    key = secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self,*args):
            pass

        def send(self,status,body,mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type",mime+"; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                "img-src blob:; media-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            try:
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # A refresh can close the socket after dispatch. Never repeat a mutation.
                self.close_connection = True

        def valid(self):
            return self.headers.get_all("Host") == [host]

        def do_GET(self):
            assets = {"/":("studio.html","text/html"), "/studio.js":("studio.js","application/javascript"),
                      "/studio.css":("studio.css","text/css"), "/remote.css":("remote.css","text/css"),
                      "/performance":("performance.html","text/html"),
                      "/performance.js":("performance.js","application/javascript")}
            if core_view:
                assets = {key: assets[key] for key in ("/", "/studio.js", "/studio.css")}
            if not self.valid() or self.path not in assets:
                return self.send(404,b"{}")
            name,mime = assets[self.path]
            resource = Path(__file__).with_name(name)
            if core_view and name == "studio.js":
                resource = resource.parent / "task_core" / "overview.js"
            self.send(200, resource.read_bytes(), mime)

        def do_POST(self):
            if not (self.valid() and self.path == "/api" and self.headers.get_all("Origin")==["http://"+host]
                    and self.headers.get("Content-Type") == "application/json"
                    and secrets.compare_digest(self.headers.get("X-Session","").encode(),key.encode())
                    and "Transfer-Encoding" not in self.headers):
                return self.send(403,b"{}")
            try:
                length, = self.headers.get_all("Content-Length",[])
                tools.require(0 < int(length) <= 12<<20,"请求过大")
                request = json.loads(self.rfile.read(int(length)))
                if core_view and request["action"] == "dialogueDraft":
                    result = dialogue_draft.command(app.path, request["args"])
                elif core_view and request["action"] == "writingDraft":
                    result = writing_edit.command(app.path, request["args"])
                else:
                    result = _local_dispatch(app,request["action"],request["args"])
                if request["action"] == "snapshot" and companion_port is not None:
                    result["companion_port"] = companion_port
                body = json.dumps(result,ensure_ascii=False).encode()
            except Exception as exc:
                if isinstance(exc, tools.InstallNotStarted):
                    return self.send(400,json.dumps({"error":str(exc),"install_not_started":True}).encode())
                if isinstance(exc, tools.GrantNotIssued):
                    return self.send(400,json.dumps({"error":str(exc),"grant_not_issued":True}).encode())
                if isinstance(exc, tools.ModelDirectoryChanged):
                    return self.send(400,json.dumps({"error":"模型目录有变，请刷新设备后重新选择模型。"}).encode())
                if isinstance(exc, tools.ModelNotRegistered):
                    return self.send(400,json.dumps({"error":str(exc),"model_not_registered":True}).encode())
                if isinstance(exc, tools.PendingLoad):
                    return self.send(400,json.dumps({"error":str(exc),"load_pending":True}).encode())
                if isinstance(exc, tools.PendingUnload):
                    return self.send(400,json.dumps({"error":str(exc),"unload_pending":True}).encode())
                if isinstance(exc, tools.ImportUnavailable):
                    return self.send(400,json.dumps({"error":tools.ImportUnavailable.message,
                                                     "resource_conflict":True}).encode())
                if isinstance(exc, tools.ResourceUnavailable):
                    return self.send(400,json.dumps({"error":"模型资源暂不可用，请核对原任务和设备。",
                                                     "resource_conflict":True}).encode())
                msg = str(exc)[:180] if type(exc) in (ValueError, tools.AssetUnavailable, tools.FinishedTextError, tools.comfy.EngineFailed) else type(exc).__name__
                return self.send(400,json.dumps({"error":msg}).encode())
            self.send(200,body)
    http = ThreadingHTTPServer(("127.0.0.1",0), Handler)
    host = "127.0.0.1:"+str(http.server_port)
    return http,"http://"+host+"/#"+key


def main():
    base = plain(Path(os.environ.get("LOCALAPPDATA",Path.home())).absolute())
    root = base / "CognitiveOS-Studio-v1"
    if root.exists() or root.is_symlink():
        plain(root)
        plain(root/"instance.toml")
        plain(root/".cognitive-os"/"studio.sqlite3")
        config = root/"instance.toml"
    else:
        root.mkdir(mode=0o700)
        config = initialize(root)
    app = Studio(config)
    lock = state_database(config,"studio-session.sqlite3")
    with closing(sqlite3.connect(lock,timeout=0)) as lease:
        try:
            lease.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if getattr(exc,"sqlite_errorcode",None) != sqlite3.SQLITE_BUSY:
                raise
            raise SystemExit("工作台已在运行。请查看已打开的 Studio 窗口。更新后请先退出旧工作台。") from None
        app.recover()
        if os.name == "nt" and os.environ.get("COGNITIVE_START_LOCAL") == "1":
            from .studio_launch import prepare
            try:
                print(prepare(Path(__file__).resolve().parents[1]),flush=True)
            except (OSError, ValueError) as exc:
                print("无法自动启动 Ollama，仅打开工作台。",type(exc).__name__,flush=True)
        http,url = server(app)
        from .performance import initialize as start_performance
        app.performance = start_performance(config)
        try:
            with http:
                print("仅限本人和可信副本。关闭窗口会中断服务。请勿分享会话链接。",root,flush=True)
                print(url,flush=True)
                webbrowser.open(url)
                try:
                    http.serve_forever()
                except KeyboardInterrupt:
                    pass
        finally:
            if app.performance is not None:
                app.performance.stop()


if __name__ == "__main__":
    main()
