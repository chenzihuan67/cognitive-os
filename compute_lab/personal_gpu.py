"""Sample Ollama while the verified tag is still resident, even on a warm run."""

import re

from cognitive_os import ollama_adapter as api
from cognitive_os.official_model_setup import MODEL_NAME

from .accept import auto_model, gpu_probe
from .local import require


def observe():
    result = {
        "rtx3090": "unavailable",
        "inference": "unavailable",
        "vram": "unavailable",
        "vram_bytes": None,
    }
    lines = gpu_probe().splitlines()
    if len(lines) == 1 and lines[0].startswith("NVIDIA GeForce RTX 3090,"):
        result["rtx3090"] = "pass"
    installed = sorted(api.status()["installed"], key=lambda x: x["name"] != MODEL_NAME)
    model = auto_model(installed)
    if not model or api.request_json("/api/ps").get("models") != []:
        return result
    digest = next(m.get("digest") for m in installed if m["name"] == model)
    require(type(digest) is str and re.fullmatch("[a-f0-9]{64}", digest))
    caps = api.model_details(model)
    require("completion" in caps)
    payload = {
        "model": model,
        "prompt": "Copy the next line exactly, with no explanation or extra punctuation.\nCOS_READY",
        "stream": False,
        "keep_alive": "12s",
        "options": {"num_ctx": 4096, "temperature": 0, "num_predict": 32},
    }
    if "thinking" in caps:
        payload["think"] = False
    reply = api.request_json("/api/generate", payload, timeout=120)
    result["inference"] = (
        "pass"
        if (
            reply.get("model") == model
            and reply.get("done") is True
            and reply.get("done_reason") == "stop"
            and reply.get("response", "").strip() == "COS_READY"
            and type(reply.get("eval_count")) is int
            and reply["eval_count"] > 0
        )
        else "fail"
    )
    # No force-unload. A late unrelated request may use the same model.
    live = api.request_json("/api/ps", timeout=4)["models"]
    if (
        len(live) == 1
        and live[0].get("name") == model
        and live[0].get("digest") == digest
    ):
        value = live[0].get("size_vram")
        if type(value) is int and value >= 0:
            result["vram_bytes"] = value
            if (
                result["rtx3090"] == result["inference"] == "pass"
                and 0 < value <= 24 * 1024**3
            ):
                result["vram"] = "pass"
    return result
