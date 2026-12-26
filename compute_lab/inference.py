"""Run a preinstalled local model on a fixed public fixture only."""

import json
import sys

from cognitive_os import ollama_adapter as api

from .local import compute
from .providers import PROMPTS


def select_installed():
    """One bounded catalog read and at most three capability checks, no router inference."""
    installed = api.status()["installed"]
    pool = {
        item["name"]: item["bytes"]
        for item in installed
        if type(item.get("bytes")) is int and 0 < item["bytes"] < 8_000_000_000
    }
    gpu = set()
    try:
        for item in api.request_json("/api/ps", timeout=2).get("models", []):
            if type(item.get("size_vram")) is int and item["size_vram"] > 0:
                gpu.add(item["name"])
    except (
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        OSError,
        api.HTTPException,
    ):
        gpu.clear()
    for name in sorted(pool, key=lambda key: (key not in gpu, pool[key], key))[:3]:
        try:
            if "completion" in api.model_details(name):
                return name
        except (ValueError, TypeError, OSError, api.HTTPException):
            continue
    return None


def local_model(task, model):
    if model == "auto":
        model = select_installed()
    if not model or model not in {m["name"] for m in api.status()["installed"]}:
        return {"status": "unavailable"}
    prompt = PROMPTS[task]
    if task == "layout":
        prompt += "\n" + json.dumps(compute("layout_report", {}), sort_keys=True)
    result = api.generate_text(model, prompt)
    text = result["response"].strip()
    if (task == "check" and text != "COS_READY") or result.get("done_reason") != "stop":
        return {"status": "needs_review"}
    return {"status": "ok", "text": text[:8192], "eval_count": result.get("eval_count")}


if __name__ == "__main__":
    print(json.dumps(local_model(*sys.argv[1:])))
