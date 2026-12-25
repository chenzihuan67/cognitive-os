"""Local-only Ollama adapter; no model downloads or cloud calls."""
from http.client import HTTPConnection, HTTPException
import json
import math
from pathlib import Path
import sys
import uuid

MODEL = "qwen3.5:9b"
HOST = "127.0.0.1"
PORT = 11434
LIMIT = 4 * 1024 * 1024
CONNECT_TIMEOUT = 0.3


def request_json(path, payload=None, timeout=2):
    connect_timeout = CONNECT_TIMEOUT if timeout is None else min(timeout, CONNECT_TIMEOUT)
    conn = HTTPConnection(HOST, PORT, timeout=connect_timeout)
    try:
        conn.connect()
        conn.timeout = timeout
        conn.sock.settimeout(timeout)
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
        installed = [{"name": m["name"], "bytes": m.get("size"), **({"digest": m["digest"]} if m.get("digest") else {})}
                     for m in models if isinstance(m, dict)
                     and isinstance(m.get("name"), str) and m.get("size", 0) > 0
                     and not m.get("remote_model") and not m["name"].endswith((":cloud", "-cloud"))]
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


SAMPLE_PROMPT = "请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？"
EMBED_INPUTS = ["个人知识库应保留原始证据。", "个人记忆系统需要保存原始资料。", "今天的天气适合户外散步。"]


def model_details(model):
    installed = status()["installed"]
    if not any(m["name"] == model for m in installed):
        raise ValueError("selected local model is not installed")
    result = request_json("/api/show", {"model": model}, timeout=15)
    caps = result.get("capabilities")
    if not isinstance(caps, list):
        raise ValueError("model capabilities unavailable")
    return caps


def describe(model):
    installed = status()["installed"]
    item = next((item for item in installed if item["name"] == model), None)
    if item is None:
        raise ValueError("selected local model is not installed")
    details = request_json("/api/show", {"model": model}, timeout=15)
    caps = details.get("capabilities")
    if not isinstance(caps, list) or not all(isinstance(cap, str) for cap in caps):
        raise ValueError("model capabilities unavailable")
    license_text = details.get("license")
    return {"provider": "ollama", "name": model, "version": item.get("digest"),
            "source": None, "license": license_text if isinstance(license_text, str) else None,
            "capabilities": caps}


def cosine(a, b):
    if len(a) != len(b) or not a:
        raise ValueError("invalid embedding dimensions")
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in a + b):
        raise ValueError("invalid embedding values")
    na = math.sqrt(sum(x*x for x in a))
    nb = math.sqrt(sum(x*x for x in b))
    if not na or not nb:
        raise ValueError("zero embedding")
    return sum(x*y for x, y in zip(a, b)) / (na*nb)


def generate_text(model, prompt, caps=None):
    if caps is None:
        caps = model_details(model)
    if "completion" not in caps:
        raise ValueError("model does not support text generation")
    payload = {"model": model, "prompt": prompt, "stream": False,
               "keep_alive": 0, "options": {"num_ctx": 8192, "num_predict": 1024, "temperature": 0.2}}
    if "thinking" in caps:
        payload["think"] = "low" if model.startswith("gpt-oss:") else False
    raw = request_json("/api/generate", payload, timeout=600)
    answer = raw.get("response")
    if raw.get("done") is not True or not isinstance(answer, str) or not answer.strip():
        raise ValueError("empty or incomplete response")
    data = {"prompt": prompt, "response": answer, "settings": payload,
            "eval_count": raw.get("eval_count"), "eval_duration": raw.get("eval_duration"),
            "done_reason": raw.get("done_reason")}
    n, duration = data["eval_count"], data["eval_duration"]
    if isinstance(n, int) and isinstance(duration, (int, float)) and duration > 0:
        data["tokens_per_second"] = round(n * 1e9 / duration, 2)
    data.update(model=model, kind="text", capabilities=caps,
                total_duration=raw.get("total_duration"), load_duration=raw.get("load_duration"))
    return data


def model_test_data(model, kind):
    caps = model_details(model)
    if kind == "text" and "completion" in caps:
        data = generate_text(model, SAMPLE_PROMPT, caps)
    elif kind == "embedding" and "embedding" in caps:
        raw = request_json("/api/embed", {"model": model, "input": EMBED_INPUTS,
                           "truncate": False, "keep_alive": 0,
                           "options": {"num_ctx": 8192}}, timeout=600)
        vectors = raw.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != 3 or not all(isinstance(v, list) for v in vectors):
            raise ValueError("unexpected embedding response")
        data = {"inputs": EMBED_INPUTS, "dimensions": len(vectors[0]),
                "related_similarity": cosine(vectors[0], vectors[1]),
                "unrelated_similarity": cosine(vectors[0], vectors[2])}
    else:
        raise ValueError("model does not support the requested test")
    if kind == "embedding":
        data.update(model=model, kind=kind, capabilities=caps,
                    total_duration=raw.get("total_duration"), load_duration=raw.get("load_duration"))
    return data


def run_model_test(model, kind):
    data = model_test_data(model, kind)
    target = Path("sample-" + uuid.uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    print(target, flush=True)
    return target


if __name__ == "__main__":
    try:
        if len(sys.argv) == 1:
            run_sample()
        elif len(sys.argv) == 3:
            run_model_test(sys.argv[1], sys.argv[2])
        else:
            raise ValueError("expected model and test kind")
    except (OSError, HTTPException, ValueError) as exc:
        print(f"LLM inference failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
