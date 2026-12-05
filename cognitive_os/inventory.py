"""Read-only host resource discovery, independent of the model runtime."""
import csv
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def number(value):
    try:
        return float(value)
    except ValueError:
        return None


def probe_nvidia():
    executable = shutil.which("nvidia-smi")
    if not executable and os.name == "nt":
        candidates = [
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe",
        ]
        executable = next((str(p) for p in candidates if p.is_file()), None)
    if not executable:
        return {"status": "not_found", "devices": []}
    try:
        result = subprocess.run(
            [executable, "--query-gpu=index,name,memory.total,memory.free,driver_version,utilization.gpu,temperature.gpu,power.draw",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, check=False, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return {"status": "probe_failed", "devices": []}
        devices = []
        for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
            if len(row) != 8:
                raise ValueError("unexpected NVIDIA response")
            index, name, total, free, driver, util, temp, power = (v.strip() for v in row)
            devices.append({
                "index": int(index), "name": name,
                "memory_total_mib": int(total) if total.isdecimal() else None,
                "memory_free_mib": int(free) if free.isdecimal() else None,
                "driver_version": driver,
                "utilization_percent": number(util),
                "temperature_c": number(temp),
                "power_w": number(power),
            })
        return {"status": "ok", "devices": devices}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"status": "probe_failed", "devices": []}


def probe_disk(path):
    path = Path(path).resolve()
    try:
        usage = shutil.disk_usage(path)
        return {"path": str(path), "status": "ok", "total_bytes": usage.total,
                "free_bytes": usage.free}
    except OSError:
        return {"path": str(path), "status": "unavailable"}


def discover(root=None, disks=()):
    software = {name: shutil.which(name) for name in ("git", "conda", "nvcc")}
    if root is not None:
        root = Path(root).resolve()
        # Optional layout hints, not recursive scans or automatic installations.
        candidates = {
            "git": root / "Software/Git/Git/cmd/git.exe",
            "conda": root / "Software/Miniconda/Scripts/conda.exe",
            "ollama": root / "Software/Ollama/ollama.exe",
            "stable_diffusion_webui": root / "Software/StableDiffusion/stable-diffusion-webui",
            "shared_resources": root / "Resources",
        }
        for name, path in candidates.items():
            exists = path.is_file() if name in ("git", "conda", "ollama") else path.is_dir()
            if exists:
                software[name] = str(path)
            elif name not in software:
                software[name] = None
    return {
        "schema_version": 1,
        "host": {"system": platform.system(), "machine": platform.machine(),
                 "logical_cpus": os.cpu_count(), "python_version": platform.python_version(),
                 "python_executable": sys.executable},
        "nvidia": probe_nvidia(),
        "disks": [probe_disk(path) for path in disks],
        "software": software,
    }
