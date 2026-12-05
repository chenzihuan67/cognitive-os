"""Demand-start and conservative idle shutdown for the local Ollama engine."""
from pathlib import Path
import json
from threading import Timer
from time import monotonic, sleep
from http.client import HTTPException

from .ollama_adapter import MODEL, status, request_json
from .services import port_open

IDLE_SECONDS = 120
START_TIMEOUT = 90


def offline_models(root):
    """Read conventional local-library manifests, not model weights or remote APIs."""
    if root is None:
        return []
    folder = Path(root) / "Resources/Models/Ollama/manifests/registry.ollama.ai/library"
    if not folder.is_dir():
        return []
    result = []
    for model in sorted(folder.iterdir())[:256]:
        if not model.is_dir() or model.is_symlink():
            continue
        for tag in sorted(model.iterdir())[:64]:
            if len(result) >= 256:
                return result
            if not tag.is_file() or tag.is_symlink() or tag.stat().st_size > 1024 * 1024:
                continue
            try:
                data = json.loads(tag.read_text(encoding="utf-8"))
                size = sum(x["size"] for x in data.get("layers", []) if type(x.get("size")) is int)
                name = model.name + ":" + tag.name
                if size > 0 and not name.endswith((":cloud", "-cloud")):
                    result.append({"name": name, "bytes": size})
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    return result


class DemandRuntime:
    def __init__(self, services, queue, lock, idle_seconds=IDLE_SECONDS):
        self.services = services
        self.queue = queue
        self.lock = lock
        self.idle_seconds = idle_seconds
        self.timer = None
        self.generation = 0
        self.pinned = False
        self.closed = False
        self.cached = []
        self.automatic = False

    def report(self, live=None):
        live = status() if live is None else live
        if live["api"] == "ready":
            self.cached = live["installed"]
            return {**live, "catalog_source": "api", "auto_available": True}
        try:
            installed = self.cached or offline_models(self.services.root)
        except OSError:
            installed = self.cached
        executable = self.services.executable()
        return {**live, "installed": installed, "catalog_source": "offline",
                "auto_available": bool(executable and executable.is_file()),
                "model_ready": False}

    def state(self):
        return {"mode": "manual_keep_alive" if self.pinned else "on_demand",
                "idle_seconds": self.idle_seconds, "auto_owned": self.automatic}

    def cancel_timer(self):
        self.generation += 1
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def manual_start(self):
        self.cancel_timer()
        self.services.start()
        self.pinned = True

    def resume_auto(self):
        self.pinned = False
        if self.services.status()["owned"]:
            self.automatic = True
            self.schedule()

    def manual_stop(self):
        self.cancel_timer()
        self.services.stop()
        self.pinned = False
        self.automatic = False

    def required(self, job):
        # Only platform-defined executable adapters acquire managed services.
        # A manually registered unrelated command is not interpreted by the AI.
        expected = {"llm_chat": "chat_page.py", "llm_sample": "ollama_adapter.py"}.get(job["project"])
        if not expected:
            return False
        argv = json.loads(job["argv"])
        return len(argv) >= 2 and Path(argv[1]).resolve() == Path(__file__).resolve().with_name(expected)

    def prepare(self, job):
        if not self.required(job):
            return
        with self.lock:
            self.cancel_timer()
            live = status()
            if live["api"] == "ready":
                return
            if not self.services.status()["owned"]:
                if port_open(11434):
                    raise ValueError("Ollama port occupied by an unavailable external service")
                self.services.start()
                self.automatic = not self.pinned
        deadline = monotonic() + START_TIMEOUT
        while monotonic() < deadline:
            if status()["api"] == "ready":
                return
            if not self.services.status()["owned"]:
                raise RuntimeError("Ollama exited during startup")
            sleep(0.5)
        raise RuntimeError("Ollama startup timed out")

    def completed(self):
        with self.lock:
            self.schedule()

    def schedule(self):
        self.cancel_timer()
        if self.closed or self.pinned or not self.automatic:
            return
        timer = Timer(self.idle_seconds, self.idle_check, args=(self.generation,))
        timer.daemon = True
        self.timer = timer
        timer.start()

    def idle_check(self, generation=None):
        with self.lock:
            if generation is not None and generation != self.generation:
                return
            if self.closed or self.pinned or not self.automatic:
                return
            try:
                if any(j["state"] == "running" for j in self.queue.jobs()):
                    self.schedule()
                    return
                if not self.services.status()["owned"]:
                    self.automatic = False
                    return
                # Do not stop an engine reporting loaded models or an uncertain API.
                # External users should pin the engine explicitly.
                models = request_json("/api/ps").get("models")
                if not isinstance(models, list) or models:
                    self.schedule()
                    return
                self.services.stop()
                self.automatic = False
            except (OSError, ValueError, RuntimeError, HTTPException):
                self.schedule()

    def close(self):
        self.closed = True
        self.cancel_timer()
