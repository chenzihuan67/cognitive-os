"""Run a preinstalled local model on a fixed public fixture only."""

import json
import sys

from cognitive_os import ollama_adapter as api

from .providers import PROMPTS


def local_model(task, model):
    if not model or model not in {m["name"] for m in api.status()["installed"]}:
        return {"status": "unavailable"}
    result = api.generate_text(model, PROMPTS[task])
    text = result["response"].strip()
    if (task == "check" and text != "COS_READY") or result.get("done_reason") != "stop":
        return {"status": "needs_review"}
    return {"status": "ok", "text": text[:8192], "eval_count": result.get("eval_count")}


if __name__ == "__main__":
    print(json.dumps(local_model(*sys.argv[1:])))
