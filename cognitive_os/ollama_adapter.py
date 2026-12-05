"""Local-only Ollama adapter; no model downloads or cloud calls."""
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import sys
import uuid

MODEL = "qwen3.5:9b"
HOST = "127.0.0.1"
PORT = 11434
LIMIT = 4 * 1024 * 1024


def request_json(path, payload=None, timeout=2):
    conn = HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        conn.request("POST" if body is not None else "GET", path, body,
                     {"Content-Type": "application/json"} if body is not None else {})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Ollama HTTP {response.status}")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Ollama response exceeds limit")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("unexpected Ollama response")
        return data
    finally:
        conn.close()


def status():
    try:
        data = request_json("/api/tags")
        models = data.get("models")
        if not isinstance(models, list):
            raise ValueError("invalid model catalog")
        installed = [{"name": m["name"], "bytes": m.get("size")}
                     for m in models if isinstance(m, dict)
                     and isinstance(m.get("name"), str) and m.get("size", 0) > 0
                     and not m.get("remote_model")]
        available = any(m["name"] == MODEL for m in installed)
        return {"api": "ready", "installed": installed, "selected": MODEL,
                "model_ready": available}
    except (OSError, HTTPException, ValueError, TypeError):
        return {"api": "unavailable", "installed": [], "selected": MODEL,
                "model_ready": False}


def generate(prompt):
    if not status()["model_ready"]:
        raise ValueError("local selected model is not installed")
    result = request_json("/api/generate", {
        "model": MODEL, "prompt": prompt, "stream": False, "think": False,
        "keep_alive": 0, "options": {"num_ctx": 8192, "num_predict": 512, "temperature": 0.2},
    }, timeout=300)
    answer = result.get("response")
    if result.get("done") is not True or not isinstance(answer, str) or not answer.strip():
        raise ValueError("empty or incomplete language model response")
    return {"model": result.get("model", MODEL), "prompt": prompt, "response": answer,
            "done_reason": result.get("done_reason"), "eval_count": result.get("eval_count"),
            "eval_duration": result.get("eval_duration"), "total_duration": result.get("total_duration")}


def run_sample():
    result = generate("请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？")
    target = Path("sample-" + uuid.uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    print(target, flush=True)
    return target


if __name__ == "__main__":
    try:
        run_sample()
    except (OSError, HTTPException, ValueError) as exc:
        print(f"LLM inference failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
