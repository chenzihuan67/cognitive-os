"""Local browser dashboard with explicit, limited task actions."""
from collections import Counter
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from subprocess import TimeoutExpired
from http.client import HTTPException
import secrets
from threading import Lock, Thread
from time import sleep
from urllib.parse import parse_qs, urlsplit
import webbrowser

from check_instance import check_instance
from .inventory import discover
from .queue import JobQueue
from .dashboard_actions import ensure_smoke_project, enqueue_smoke, enqueue_sd_sample, enqueue_llm_sample, enqueue_model_test, enqueue_chat
from .sd_adapter import catalog
from .ollama_adapter import status as llm_status
from .services import ServiceManager, log_tail
from .model_lab import render_lab, read_result
from .chat_page import render_chat, valid_id
from .worker import BrowserWorker
from .demand_runtime import DemandRuntime
from . import vault_page, vault_jobs


STAGES = [
    ("实例与 Git 架构", "已实现"),
    ("统一运行入口", "已实现"),
    ("硬件资源发现", "已实现"),
    ("持久任务队列", "网页后台执行"),
    ("本地浏览器控制台", "可操作"),
    ("后台服务管理", "Ollama 按需启停"),
    ("GPU 自动调度", "待开发"),
    ("模型与工具接口", "SD / Ollama API"),
    ("智能模型路由", "文本模型初步接入"),
    ("个人记忆与心智建模", "待开发"),
    ("自动实验与持续学习", "待开发"),
]


def snapshot(instance, queue, root=None, disks=(), services=None, runtime=None):
    config = check_instance(instance)
    jobs = queue.jobs()
    # Do not expose argv or error text through HTTP.
    safe_jobs = [
        {key: job[key] for key in ("id", "project", "state", "created_at", "exit_code")}
        for job in jobs
    ]
    inventory = discover(root, disks)
    models = catalog(inventory["software"].get("stable_diffusion_webui"))
    llm = llm_status()
    if runtime is not None:
        llm = runtime.report(llm)
    return {
        "schema_version": 1,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "instance": str(instance.parent),
        "registry": {
            "projects": [{"id": name, "runtime": entry["runtime"]}
                         for name, entry in config.get("projects", {}).items()],
            "collections": list(config.get("collections", {})),
            "resources": [{"id": name, "kind": entry["kind"]}
                          for name, entry in config.get("resources", {}).items()],
        },
        "inventory": inventory,
        "models": models,
        "llm": llm,
        "services": services.status(llm["api"] == "ready") if services else None,
        "runtime": runtime.state() if runtime else None,
        "queue": {"counts": dict(Counter(job["state"] for job in jobs)),
                  "recent": safe_jobs[-30:][::-1]},
        "stages": STAGES,
    }


def snapshot_retry_reason(error):
    """Only identified transient OS/SQLite conflicts qualify for read retry."""
    if isinstance(error, sqlite3.OperationalError):
        code = getattr(error, "sqlite_errorcode", None)
        if type(code) is int and code & 0xff in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return "sqlite_busy"
    if isinstance(error, OSError) and getattr(error, "winerror", None) in (32, 33):
        return "file_sharing"
    return None


def read_snapshot(instance, queue, root, disks, services, runtime):
    # Never replay any worker or POST action; only repeat the read observation.
    for attempt in range(3):
        try:
            return snapshot(instance, queue, root, disks, services, runtime)
        except (OSError, sqlite3.Error) as error:
            if not snapshot_retry_reason(error) or attempt == 2:
                raise
            sleep(0.05*(attempt+1))


def snapshot_error(error):
    reason = snapshot_retry_reason(error)
    if reason is None:
        if isinstance(error, sqlite3.Error):
            reason = "database_unavailable"
        elif isinstance(error, OSError):
            reason = "instance_io_unavailable"
        elif isinstance(error, ValueError):
            reason = "instance_invalid"
        else:
            reason = "instance_unavailable"
    # Deliberately omit exception text, local filenames and configuration.
    return {"schema_version":1,"status":"unavailable","error":"snapshot_unavailable",
            "reason":reason,"retryable":snapshot_retry_reason(error) is not None}


def esc(value):
    return escape(str(value), quote=True)


def table(headers, rows, empty="暂无记录"):
    if not rows:
        return '<p class="muted">' + esc(empty) + '</p>'
    head = "".join("<th>" + esc(value) + "</th>" for value in headers)
    body = "".join("<tr>" + "".join("<td>" + esc(value) + "</td>" for value in row)
                   + "</tr>" for row in rows)
    return '<div class="scroll"><table><thead><tr>' + head + "</tr></thead><tbody>" + body + "</tbody></table></div>"


def meter(used, total):
    if not isinstance(used, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
        return '<p class="muted">未知</p>'
    ratio = max(0, min(100, 100 * used / total))
    return f'<div class="meter"><span style="width:{ratio:.1f}%"></span></div>'


def panel(title, body):
    return '<section><h2>' + esc(title) + '</h2>' + body + '</section>'


def render(data, token=None, diagnostics=False, vault_research_copy=False):
    inv = data["inventory"]
    host = inv["host"]
    gpu = ""
    for device in inv["nvidia"]["devices"]:
        total, free = device["memory_total_mib"], device["memory_free_mib"]
        gpu += "<h3>" + esc(device["name"]) + "</h3>"
        if total is not None and free is not None:
            gpu += f'<div class="metric">{free/1024:.2f} / {total/1024:.2f} GiB</div><p class="muted">空闲显存 / 总显存</p>'
            gpu += meter(total-free, total)
        else:
            gpu += '<p class="muted">显存读数不可用</p>'
        gpu += "<p>驱动 " + esc(device["driver_version"]) + "</p>"
        readings = [(device.get("utilization_percent"), "% 利用率"),
                    (device.get("temperature_c"), " °C"),
                    (device.get("power_w"), " W")]
        gpu += "<p>" + " · ".join(esc(f"{v:g}{unit}" if v is not None else "未知" + unit)
                                  for v, unit in readings) + "</p>"
    if not gpu:
        gpu = "<p>设备检测状态：" + esc(inv["nvidia"]["status"]) + "</p>"
    disk = ""
    for item in inv["disks"]:
        disk += "<h3>" + esc(item["path"]) + "</h3>"
        if item["status"] == "ok":
            total, free = item["total_bytes"], item["free_bytes"]
            disk += f"<p>{free/1e9:.1f} GB 空闲 / {total/1e9:.1f} GB</p>" + meter(total-free, total)
        else:
            disk += '<p class="muted">不可用</p>'
    registry = data["registry"]
    counts = data["queue"]["counts"]
    queue = '<div class="counts">' + "".join(
        '<div><strong>' + esc(counts.get(key, 0)) + '</strong><span>' + label + '</span></div>'
        for key, label in (("pending", "等待"), ("running", "运行"), ("succeeded", "成功"),
                           ("failed", "失败"), ("cancelled", "取消"), ("interrupted", "中断"))
    ) + '</div><p class="muted">网页新提交的对话和模型实验自动按 FIFO 执行；旧任务仍需手动启动。</p>'
    queue += table(["任务 ID", "项目", "状态", "登记时间 (UTC)", "退出码"],
                   [[j["id"][:12], j["project"], j["state"], j["created_at"], j["exit_code"] if j["exit_code"] is not None else "—"]
                    for j in data["queue"]["recent"]], "尚无任务。可在下方提交自检任务。")
    if token:
        queue += '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '">'
        queue += '<div class="actions">'
        if diagnostics:
            queue += '<button name="action" value="register">登记测试项目</button><button name="action" value="enqueue">提交基础执行自检（非 AI）</button>'
        queue += '<button name="action" value="work">执行下一项</button></div></form>'
        queue += '<p class="muted">基础自检移至开发诊断页；执行下一项会运行队列中最早的等待任务（包括 CLI 登记的可信命令）。自检产物保存在 projects/smoke_test/smoke-*.txt。执行请求立即返回，后台串行运行；不会自动执行未经批准的旧任务。</p>'
    models = data["models"]
    model_ui = "<p>Stable Diffusion API（127.0.0.1:7860）：" + esc(models["api"]) + "</p>"
    model_ui += table(["已有模型文件", "容量 (GiB)"],
                      [[m["name"], f'{m["bytes"]/1024**3:.2f}'] for m in models["checkpoints"]],
                      "未在默认模型目录发现检查点。")
    if models.get("truncated"):
        model_ui += '<p class="muted">达到扫描上限，仅显示部分结果。</p>'
    if token and models["api"] == "ready":
        model_ui += '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '"><button name="action" value="sd_sample">提交 SD 样图推理</button></form>'
    model_ui += '<p class="muted">使用已启动且启用 API 的可信本机 WebUI。提交后仍需点击执行下一项；生成一张 512×512 样图，保存于私人 projects/sd_sample。不会加载指定模型、启动 WebUI 或自动调度 GPU。</p>'
    llm = data["llm"]
    llm_ui = "<p>Ollama（127.0.0.1:11434）：" + esc(llm["api"]) + "</p>"
    llm_ui += "<p>当前测试模型：" + esc(llm["selected"]) + (" · 已安装" if llm["model_ready"] else " · 离线待核验" if any(m["name"] == llm["selected"] for m in llm["installed"]) else " · 未确认") + "</p>"
    llm_ui += table(["本地模型", "容量 (GiB)"],
                    [[m["name"], f'{m["bytes"]/1024**3:.2f}'] for m in llm["installed"]],
                    "尚未发现本地模型。")
    if token and (llm["model_ready"] or llm.get("auto_available")):
        llm_ui += '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '"><button name="action" value="llm_sample">提交语言模型自检</button></form>'
    llm_ui += '<div class="actions"><a href="/chat">本地 AI 对话</a><a href="/model-lab">打开多模型实验室与结果</a></div>'
    llm_ui += '<p class="muted">8192 tokens 上下文 · 固定中文测试问题 · 完成后请求卸载模型 · 结果保存至 projects/llm_sample/sample-*.json。尚无自动 GPU 调度。</p>'
    if llm.get("catalog_source") == "offline":
        llm_ui += '<p class="muted">离线清单仅供选择；实际安装及能力在引擎启动后验证。</p>'
    service = data.get("services")
    service_ui = "<p>Ollama 后台管理状态：" + esc(service["state"] if service else "unavailable") + "</p>"
    if service and service["owned"]:
        service_ui += "<p>本控制台启动 · PID " + esc(service["pid"]) + "</p>"
    elif service and service["state"] == "external":
        service_ui += '<p class="muted">外部启动，不能从此控制台停止；请在原窗口退出一次后再由这里启动。</p>'
    if service and service["exit_code"] is not None:
        service_ui += "<p>退出码：" + esc(service["exit_code"]) + "</p>"
    runtime_state = data.get("runtime")
    if runtime_state:
        service_ui += "<p>策略：" + esc(runtime_state["mode"]) + " · 空闲 " + esc(runtime_state["idle_seconds"]) + " 秒自动关闭</p>"
    if token:
        service_ui += '<form method="post" action="/actions"><input type="hidden" name="token" value="' + esc(token) + '"><div class="actions">'
        if service and service["owned"]:
            service_ui += '<button name="action" value="stop_ollama">停止 Ollama（强制停止）</button>'
        elif service and service["installed"] and not service["port_busy"]:
            service_ui += '<button name="action" value="start_ollama">手动启动并保持 Ollama</button>'
        service_ui += '<button name="action" value="auto_ollama">恢复按需管理</button><button name="action" value="shutdown">关闭控制台及其管理的 Ollama</button></div></form>'
    service_ui += '<div class="actions"><a href="/logs/ollama">Ollama 日志</a><a href="/logs/dashboard">控制台日志</a></div>'
    service_ui += '<p class="muted">停止前请确认所有外部推理已结束。运行中的队列任务禁止停止；不接管外部进程，不自动重启。日志仅保存在私人实例。</p>'
    software = table(["组件", "发现位置（不代表正在运行）"],
                     [[key, value or "未发现"] for key, value in inv["software"].items()])
    project = table(["项目 ID", "运行类型"], [[p["id"], p["runtime"]] for p in registry["projects"]], "还没有登记项目。")
    project += "<h3>资料集</h3>" + table(["资料 ID"], [[p] for p in registry["collections"]], "还没有登记资料集。")
    project += "<h3>声明资源</h3>" + table(["资源 ID", "类型"], [[p["id"], p["kind"]] for p in registry["resources"]], "还没有登记资源。")
    body = '<header><div><div class="eyebrow">LOCAL CONTROL PLANE</div><h1>Cognitive OS <span>控制台</span></h1><p>私人实例 · ' + esc(data["instance"]) + '</p></div><div class="actions"><a href="/">刷新</a><a href="/chat">AI 对话</a><a href="/model-lab">模型实验室</a><a href="/diagnostics">开发诊断</a><a href="/api/status">JSON 状态</a></div></header>'
    if vault_research_copy:body=body.replace('<a href="/diagnostics">','<a href="/vault">私人储物间</a><a href="/diagnostics">',1)
    body += '<div class="status"><strong>本地服务已连接</strong> · 采样时间 ' + esc(data["observed_at"]) + ' · 每 10 秒刷新</div>'
    body += '<main class="grid">' + panel("GPU", gpu) + panel("主机", '<div class="metric">' + esc(host["logical_cpus"]) + ' 逻辑核心</div><p>' + esc(host["system"]) + ' / ' + esc(host["machine"]) + '</p><p>Python ' + esc(host["python_version"]) + '</p>') + panel("磁盘", disk or '<p class="muted">未指定磁盘</p>') + '</main>'
    body += '<main class="grid secondary">' + panel("后台服务管理", service_ui) + panel("私人实例登记", project) + panel("任务队列 · 最近 30 项", queue) + panel("语言模型中心", llm_ui) + panel("模型中心 · Stable Diffusion", model_ui) + panel("软件发现", software) + panel("架构建设状态", table(["模块", "代码状态"], data["stages"])) + '</main>'
    body += '<footer>仅本机 · 手动任务操作 · SD 推理需手动启动和执行；无无人值守全量队列执行或云端上传。代码状态不代表本机所有功能均已验证。</footer>'
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Cognitive OS 控制台</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#10141c;color:#e6eaf1;font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif;padding:28px max(20px,calc((100vw - 1250px)/2))}
header{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}h1{font-size:30px;margin:0;letter-spacing:-1px}h1 span{font-weight:400;font-size:20px;color:#aab9ce}
h2{font-size:17px;margin:0 0 15px}h3{font-size:15px;margin:13px 0 4px}p{margin:4px 0;overflow-wrap:anywhere}
.eyebrow{letter-spacing:2px;font-size:11px;color:#91a9c7}.muted,header p,footer{color:#aab9ce;font-size:13px}
.actions{display:flex;gap:8px;flex-wrap:wrap}a,button{color:#bbdcff;text-decoration:none;border:1px solid #3c5069;border-radius:7px;padding:7px 13px}button{background:#25374d;font:inherit;cursor:pointer}form{margin-top:12px}
.status{margin:22px 0 16px;padding:10px 13px;border:1px solid #304655;border-radius:8px;color:#a8c7bf;font-size:13px}.status strong{color:#89dfba}
.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px;margin-bottom:15px}.secondary{grid-template-columns:repeat(2,minmax(0,1fr))}
section{background:#191f2b;border:1px solid #2b374a;border-radius:10px;padding:18px;min-width:0}.metric{font-size:24px;font-weight:650;font-variant-numeric:tabular-nums}
.meter{height:8px;background:#303e51;border-radius:6px;overflow:hidden;margin:9px 0}.meter span{display:block;height:100%;background:#699cd8;border-radius:6px}
.counts{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:12px}.counts div{padding:8px;background:#242e3d;border-radius:6px}.counts strong,.counts span{display:block}.counts strong{font-size:22px}.counts span{font-size:12px;color:#aab9ce}
.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:9px 6px;border-bottom:1px solid #303b4c;overflow-wrap:anywhere}th{color:#aab9ce;font-weight:500}footer{margin:12px 0}
@media(max-width:850px){.grid,.secondary{grid-template-columns:1fr}body{padding:18px}}
</style></head><body>""" + body + "</body></html>"


def make_server(instance, root=None, disks=(), port=8765, vault_research_copy=False):
    instance = Path(instance).resolve()
    queue = JobQueue(instance)
    token = secrets.token_urlsafe(32)
    action_lock = Lock()
    services = ServiceManager(instance, root)
    runtime = DemandRuntime(services, queue, action_lock)
    worker = BrowserWorker(queue, action_lock, runtime)
    closing = False
    intake = vault_jobs.Intake(instance) if vault_research_copy else None

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, content, content_type="text/plain; charset=utf-8"):
            payload = content.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            extra = "script-src 'self'; connect-src 'self'; " if intake and self.path.split('?')[0] == '/vault' else ""
            self.send_header("Content-Security-Policy", extra + "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            # Native HTML form POSTs can send Origin: null under no-referrer.
            # same-origin preserves the local origin but sends no cross-origin referrer.
            self.send_header("Referrer-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            port = self.server.server_port
            if self.headers.get("Host") != f"127.0.0.1:{port}":
                self.reply(403, "Use the exact local address printed by the server.")
                return
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                self.reply(403, "Cross-site request denied.")
                return
            try:target=urlsplit(self.path)
            except ValueError:
                self.reply(400,'Invalid request');return
            if intake and self.path == '/vault/ui.js':
                self.reply(200, Path(__file__).with_name('vault_ui.js').read_text(encoding='utf-8'), 'text/javascript; charset=utf-8')
                return
            if intake and self.path == '/vault/status':
                if not secrets.compare_digest(self.headers.get('X-Token','').encode(), token.encode()):
                    self.reply(403, 'Invalid token')
                    return
                self.reply(200, json.dumps(intake.status()), 'application/json')
                return
            if target.path == '/vault':
                if not vault_research_copy:
                    self.reply(404,'Not found');return
                if intake.status()['running']:
                    self.reply(200, vault_page.busy(token), 'text/html; charset=utf-8')
                    return
                try:
                    self.reply(200,vault_page.render(instance,token,target.query),'text/html; charset=utf-8')
                except (OSError,ValueError,KeyError,sqlite3.Error):
                    self.reply(409,vault_page.shell('<section><h2>暂时无法读取资料</h2><p>储物间可能正在操作、记录不存在或校验失败。请检查后重新打开。</p><a href="/vault">返回</a></section>'),'text/html; charset=utf-8')
                return
            if self.path in ("/logs/ollama", "/logs/dashboard"):
                try:
                    self.reply(200, log_tail(instance, self.path.rsplit("/", 1)[1]))
                except (OSError, ValueError):
                    self.reply(503, "Log unavailable")
                return
            if self.path == "/chat" or self.path.startswith("/chat/"):
                try:
                    identifier = None if self.path == "/chat" else valid_id(self.path.removeprefix("/chat/"))
                    self.reply(200, render_chat(instance, runtime.report(llm_status()), token, queue.jobs(), identifier),
                               "text/html; charset=utf-8")
                except (OSError, ValueError, KeyError, sqlite3.Error):
                    self.reply(404, "Dialogue unavailable")
                return
            if self.path == "/model-lab":
                try:
                    self.reply(200, render_lab(instance, runtime.report(llm_status()), token, queue.jobs()),
                               "text/html; charset=utf-8")
                except (OSError, ValueError, sqlite3.Error):
                    self.reply(503, "Model lab unavailable")
                return
            if self.path.startswith("/model-results/"):
                try:
                    self.reply(200, read_result(instance, self.path.removeprefix("/model-results/")))
                except (OSError, ValueError):
                    self.reply(404, "Result unavailable")
                return
            if self.path not in ("/", "/api/status", "/diagnostics"):
                self.reply(404, "Not found")
                return
            try:
                data = read_snapshot(instance, queue, root, disks, services, runtime)
                if self.path == "/api/status":
                    content, content_type = json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8"
                else:
                    content = render(data, token, diagnostics=self.path == "/diagnostics", vault_research_copy=vault_research_copy)
                    content_type = "text/html; charset=utf-8"
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                if self.path == "/api/status":
                    self.reply(503, json.dumps(snapshot_error(error)), "application/json; charset=utf-8")
                else:
                    self.reply(503, "Unable to read local instance. Check instance.toml and queue database.")
                return
            # Do not try to send a second response if the client disconnects.
            self.reply(200, content, content_type)

        def do_POST(self):
            nonlocal closing
            # Consume small, framed POST bodies before rejecting the request.
            # Closing a Windows socket with unread incoming data can reset it,
            # preventing the client from receiving the intended HTTP error.
            # Never parse or execute an unauthorized action.
            host = f"127.0.0.1:{self.server.server_port}"
            same_origin = (
                self.headers.get("Host") == host
                and self.headers.get("Origin") == "http://" + host
                and self.headers.get("Sec-Fetch-Site") != "cross-site"
            )
            try:
                self.connection.settimeout(5)
                if self.headers.get("Transfer-Encoding") is not None:
                    raise ValueError("unsupported transfer encoding")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) > 1:
                    raise ValueError("ambiguous content length")
                size = int(lengths[0]) if lengths else 0
                if intake and self.path == '/vault/intake':
                    self.close_connection = True
                    if not same_origin or not secrets.compare_digest(self.headers.get('X-Token','').encode(), token.encode()):
                        self.reply(403, 'Denied')
                        return
                    if closing or not lengths or not 0 <= size <= vault_jobs.LIMIT:
                        raise ValueError('invalid intake')
                    try:
                        intake.submit(self.headers, self.rfile, size)
                    except (OSError, ValueError, KeyError, RuntimeError):
                        self.reply(409, 'Intake unavailable')
                        return
                    self.reply(202, 'Accepted')
                    return
                if not 0 <= size <= 32768:
                    raise ValueError("invalid body size")
                body = self.rfile.read(size)
                if len(body) != size:
                    raise ValueError("incomplete body")
            except (OSError, ValueError):
                self.close_connection = True
                self.reply(400, "Invalid request")
                return
            if self.path == '/vault/actions':
                if not vault_research_copy:
                    self.reply(404,'Not found');return
                if not same_origin:
                    self.reply(403,'Local same-origin requests only.');return
                try:
                    if not 0<size<=16384 or self.headers.get_content_type()!='application/x-www-form-urlencoded':raise ValueError('invalid form')
                    form=parse_qs(body.decode('utf-8'),keep_blank_values=True,strict_parsing=True,max_num_fields=5)
                    if not {'token','action'}<=set(form) or any(len(x)!=1 for x in form.values()):raise ValueError('invalid fields')
                    if not secrets.compare_digest(form['token'][0].encode(),token.encode()):
                        self.reply(403,'Invalid action token.');return
                    if not action_lock.acquire(timeout=3):
                        self.reply(409,'Busy; request not executed.');return
                    try:
                        if closing:raise ValueError('dashboard is closing')
                        result=vault_page.action(instance,{k:v[0] for k,v in form.items()})
                    finally:action_lock.release()
                    self.reply(200,result,'text/html; charset=utf-8')
                except (OSError,ValueError,RuntimeError,KeyError,sqlite3.Error):
                    self.reply(409,vault_page.shell('<section><h2>操作未确认成功</h2><p>检查来源、批次、目录、完整性或是否存在进行中的操作。部分资料可能已暂存；请核对状态，不要删除原件。</p><a href="/vault">返回储物间</a></section>'),'text/html; charset=utf-8')
                return
            if self.path != "/actions":
                self.reply(404, "Not found")
                return
            if not same_origin:
                self.reply(403, "Local same-origin requests only.")
                return
            try:
                if not size or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError("invalid form")
                fields = parse_qs(body.decode("utf-8"), strict_parsing=True, max_num_fields=4)
                if not {"token", "action"} <= set(fields) or any(len(v) != 1 for v in fields.values()):
                    raise ValueError("invalid fields")
                if not secrets.compare_digest(fields["token"][0].encode("utf-8"), token.encode("utf-8")):
                    self.reply(403, "Invalid action token. Refresh the dashboard.")
                    return
                action = fields["action"][0]
                expected = ({"token", "action", "model", "prompt"} if action == "chat_run" else
                            {"token", "action", "model", "kind"} if action == "model_run" else {"token", "action"})
                if action != "chat_run" and size > 4096:
                    raise ValueError("invalid body size")
                if set(fields) != expected:
                    raise ValueError("invalid fields")
                if action not in ("chat_run", "model_run", "register", "enqueue", "work", "sd_sample", "llm_sample", "start_ollama", "auto_ollama", "stop_ollama", "shutdown"):
                    raise ValueError("unknown action")
            except (OSError, ValueError):
                self.reply(400, "Invalid request")
                return
            if not action_lock.acquire(timeout=3):
                self.reply(409, "控制操作暂时繁忙，本次请求未执行。请返回页面查看状态。")
                return
            try:
                if closing:
                    raise ValueError("dashboard is shutting down")
                if action in ("stop_ollama", "shutdown"):
                    if (intake and intake.status()["running"]) or worker.active() or any(job["state"] == "running" for job in queue.jobs()):
                        raise ValueError("a queue job is running")
                    runtime.manual_stop()
                    if action == "shutdown":
                        runtime.close()
                        closing = True
                        worker.closing = True
                        self.reply(200, "Cognitive OS stopped. You can close this browser tab.")
                        Thread(target=self.server.shutdown, daemon=True).start()
                        return
                elif action == "chat_run":
                    model = fields["model"][0]
                    if model != "auto" and model not in {m["name"] for m in runtime.report(llm_status())["installed"]}:
                        raise ValueError("unknown local model")
                    job_id = enqueue_chat(instance, queue, model, fields["prompt"][0], defer_validation=True)
                    worker.submit(job_id)
                elif action == "model_run":
                    model = fields["model"][0]
                    if model not in {m["name"] for m in runtime.report(llm_status())["installed"]}:
                        raise ValueError("unknown local model")
                    job_id = enqueue_model_test(instance, queue, model, fields["kind"][0], defer_validation=True)
                    worker.submit(job_id)
                elif action == "start_ollama":
                    runtime.manual_start()
                elif action == "auto_ollama":
                    runtime.resume_auto()
                elif action == "register":
                    ensure_smoke_project(instance)
                elif action == "enqueue":
                    enqueue_smoke(instance, queue)
                elif action == "sd_sample":
                    inventory = discover(root, disks)
                    if catalog(inventory["software"].get("stable_diffusion_webui"))["api"] != "ready":
                        raise ValueError("local SD API not ready")
                    enqueue_sd_sample(instance, queue)
                elif action == "llm_sample":
                    report = runtime.report(llm_status())
                    if not (report["model_ready"] or report.get("auto_available")):
                        raise ValueError("local language model not available")
                    worker.submit(enqueue_llm_sample(instance, queue))
                else:
                    worker.kick(manual=True)
            except (OSError, ValueError, RuntimeError, sqlite3.Error, TimeoutExpired, HTTPException):
                self.reply(409, "Action failed. Check instance configuration or task state.")
                return
            finally:
                action_lock.release()
            self.send_response(303)
            self.send_header("Location", "/chat/" + job_id if action == "chat_run" else "/model-lab" if action == "model_run" else "/")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.services = services
    server.action_lock = action_lock
    server.worker = worker
    server.runtime = runtime
    return server


def serve(instance, root=None, disks=(), port=8765, open_browser=False, vault_research_copy=False):
    with make_server(instance, root, disks, port, vault_research_copy) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Cognitive OS dashboard: {url}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with server.action_lock:
                server.worker.closing = True
                server.runtime.close()
                thread = server.worker.thread
            if thread is not None:
                thread.join()
            with server.action_lock:
                server.services.stop()
