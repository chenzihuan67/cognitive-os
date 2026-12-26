"""Disposable end-to-end preflight. No account, API, model download or deployment."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from cognitive_os import ollama_adapter as api

from .jobs import Lab


def gpu_probe():
    path = shutil.which("nvidia-smi")
    if path:
        proc = subprocess.run(
            [path, "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            check=False,
            timeout=15,
        )
        if not proc.returncode:
            return proc.stdout.decode(errors="replace").strip()
    return "unavailable"


def observe(model, stop, stats):
    while not stop.wait(0.5):
        try:
            for item in api.request_json("/api/ps", timeout=2)["models"]:
                if item.get("name") == model:
                    stats["max_vram_bytes"] = max(
                        stats["max_vram_bytes"], item.get("size_vram", 0)
                    )
        except (OSError, ValueError, TypeError, KeyError, api.HTTPException):
            stats["sampling_errors"] += 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model",
        help="exact installed local Ollama text tag, or auto for one small Qwen",
    )
    args = parser.parse_args()
    tests = unittest.defaultTestLoader.loadTestsFromNames(
        ["compute_lab.test_local", "compute_lab.test_jobs"]
    )
    outcome = unittest.TextTestRunner().run(tests)
    if not outcome.wasSuccessful():
        return 1
    report = {
        "system": platform.system(),
        "python": platform.python_version(),
        "gpu": gpu_probe(),
        "suite": outcome.testsRun,
        "skipped": len(outcome.skipped),
        "jobs": [],
    }
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "dedicated"

        def execute(op, data, model=None):
            key = f"{len(report['jobs']) + 1:032x}"
            Lab(root).submit(key, {"op": op, "data": data})
            result = Lab(root).work(key, model=model)["result"]
            report["jobs"].append(
                {"op": op, "provider": data.get("provider"), **result}
            )
            return result

        cpu = execute("difference", {"values": [37, 9]})
        for provider in ("codex", "antigravity"):
            execute("probe", {"provider": provider})
        catalog = api.status()
        report["ollama"] = catalog["api"]
        if args.model:
            model = args.model
            if model == "auto":
                model = next(
                    (
                        m["name"]
                        for m in catalog["installed"]
                        if m["name"].lower().startswith("qwen")
                        and 0 < m["bytes"] < 8_000_000_000
                    ),
                    None,
                )
            stats = {"max_vram_bytes": 0, "sampling_errors": 0}
            stop = threading.Event()
            sampler = threading.Thread(
                target=observe, args=(model, stop, stats), daemon=True
            )
            sampler.start()
            try:
                result = execute(
                    "advice",
                    {
                        "task": "check",
                        "provider": "ollama",
                        "difficulty": "low",
                        "privacy": "local",
                    },
                    model,
                )
                stats["local_inference_ok"] = result["status"] == "ok"
            finally:
                stop.set()
                sampler.join(4)
            report["observation"] = stats
    report["temporary_state_removed"] = not root.exists()
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return int(cpu.get("value") != 28 or root.exists())


if __name__ == "__main__":
    sys.exit(main())
