"""Start only the owner's existing local installation. No downloads or process adoption."""
import os
from pathlib import Path
import subprocess
import time

from . import ollama_adapter, services
from .vault_candidate import plain


def installed(checkout):
    if checkout.parent.name.casefold() != "projects":
        return False
    root = checkout.parent.parent
    exe = root / "Software/Ollama/ollama.exe"
    models = root / "Resources/Models/Ollama"
    if not exe.is_file() or not models.is_dir():
        return False
    for item in (checkout/"start-ollama.cmd",exe,models):
        plain(item)
    return True


def launch(checkout):
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
    cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    return subprocess.Popen([str(cmd),"/d","/c","start-ollama.cmd"], cwd=checkout,
                            startupinfo=startup,creationflags=subprocess.CREATE_NEW_CONSOLE)


def prepare(checkout):
    try:
        listening = services.port_open(11434)
    except OSError:
        return "无法确认本机端口状态，仅打开工作台，未启动引擎。"
    if listening:
        if ollama_adapter.status()["api"] == "ready":
            return "已检测到现有 Ollama，不重复启动。请核对服务来源和离线配置。"
        return "端口 11434 已占用，无法识别 Ollama。未结束或替换任何进程。"
    if not installed(checkout):
        return "未发现原有独立 Ollama 或模型目录，仅打开工作台。"
    proc = launch(checkout)
    for _ in range(24):
        if proc.poll() is not None:
            return "Ollama 启动失败，请单独运行 start-ollama.cmd 查看原因。"
        try:
            listening = services.port_open(11434)
        except OSError:
            return "已请求启动 Ollama，状态未确认，请在工作台刷新设备。"
        if listening:
            if ollama_adapter.status()["api"] == "ready":
                return "Ollama 已就绪，窗口标题为 Cognitive OS - Ollama。"
            break
        time.sleep(.25)
    return "Ollama 尚未就绪，稍后可在工作台刷新设备。"


def review_projects(instance, choices):
    """Trusted local entry only. Never pass browser or media input as choices.

    Supply one (Studio project id, owner handle, explicit grant) per menu slot.
    The terminal opens once. No service discovery, server or model startup.
    """
    try:
        from .studio import Studio
        from project_lab.owner_console import choose_project

        app = Studio(instance, owner_reviews=True)
        try:
            return choose_project(app, choices)
        finally:
            app.cancel_owner_review()
    except (Exception, KeyboardInterrupt):
        # No request details or local paths on a shared launcher screen.
        return "unavailable"


def review_selected(app, project, owner, grant):
    """Block on the trusted foreground terminal for one local Studio selection.

    Use the same opt-in Studio object as the local handler. A browser refresh
    can see the invitation but cannot supply grants or confirm the report.
    """
    try:
        return app._owner_desk.follow(project, owner, grant)
    except (Exception, KeyboardInterrupt):
        return "unavailable"
