"""Explicit local service ownership, independent of task and model adapters."""
import os
from pathlib import Path
import socket
import subprocess
from threading import RLock

from .policy import check_run


def private_logs(instance):
    root = Path(instance).resolve().parent
    folder = root / ".cognitive-os" / "logs"
    check_run({"instance_root": str(root), "workspace": str(folder)})
    if folder.resolve() != folder:
        raise ValueError("log directory must not redirect")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def log_path(instance, name):
    if name not in ("dashboard", "ollama"):
        raise ValueError("unknown log")
    path = private_logs(instance) / (name + ".log")
    if path.resolve() != path or path.is_symlink():
        raise ValueError("log file must not redirect")
    return path


def log_tail(instance, name):
    path = log_path(instance, name)
    if not path.is_file():
        return "No log yet."
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 32768))
        return stream.read(32768).decode("utf-8", errors="replace")


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def ollama_environment(root):
    env = os.environ.copy()
    env.update(OLLAMA_MODELS=str(root / "Resources/Models/Ollama"),
               OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1",
               OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1",
               OLLAMA_CONTEXT_LENGTH="8192", OLLAMA_KEEP_ALIVE="0")
    return env


class ServiceManager:
    """Only stops the live process launched by this manager, never adopts PIDs."""
    def __init__(self, instance, root):
        self.instance = Path(instance).resolve()
        self.root = Path(root).resolve() if root is not None else None
        self.process = None
        self.lock = RLock()

    def executable(self):
        return self.root / "Software/Ollama/ollama.exe" if self.root else None

    def status(self, api_ready=False):
        with self.lock:
            proc = self.process
            owned = proc is not None and proc.poll() is None
            listening = api_ready or port_open(11434)
            exe = self.executable()
            return {"installed": bool(exe and exe.is_file()),
                    "owned": owned, "pid": proc.pid if owned else None,
                    "state": ("ready" if api_ready else "starting") if owned
                    else "external" if listening else "exited" if proc else "stopped",
                    "exit_code": proc.returncode if proc and not owned else None,
                    "port_busy": listening}

    def start(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return
            if port_open(11434):
                raise ValueError("port 11434 occupied by an unmanaged service")
            exe = self.executable()
            if os.name != "nt" or not exe or not exe.is_file():
                raise ValueError("standalone Windows Ollama executable not found")
            env = ollama_environment(self.root)
            Path(env["OLLAMA_MODELS"]).mkdir(parents=True, exist_ok=True)
            with log_path(self.instance, "ollama").open("ab") as out:
                self.process = subprocess.Popen(
                    [str(exe), "serve"], cwd=exe.parent, env=env,
                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW, shell=False)

    def stop(self):
        with self.lock:
            proc = self.process
            if proc is None or proc.poll() is not None:
                return
            # Explicit stop is forceful; only use on a managed idle engine.
            # No process-name based termination or persisted PID adoption.
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/taskkill.exe"
            result = subprocess.run([str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                                    stdin=subprocess.DEVNULL, capture_output=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW,
                                    timeout=15, check=False, shell=False)
            if result.returncode != 0 and proc.poll() is None:
                raise RuntimeError("managed engine stop failed; inspect the log")
            proc.wait(timeout=15)
