"""Local-only Ollama adapter; no model downloads or cloud calls."""
from http.client import HTTPConnection, HTTPException
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sys
import uuid

if __package__:
    from .studio_profiles import LOCAL_TEXT, candidate_tag, legacy_models
else:
    from studio_profiles import LOCAL_TEXT, candidate_tag, legacy_models

MODEL = "qwen3.5:9b"
HOST = "127.0.0.1"
PORT = 11434
LIMIT = 4 * 1024 * 1024
CONNECT_TIMEOUT = 0.3


class UnconfirmedModel(ValueError):
    exit_code = 45


class IncompleteText(ValueError):
    exit_code = 46


class UnconfirmedVersion(ValueError):
    exit_code = 47


def result_notice(job):
    if job["state"] != "failed":
        return ""
    return {
        UnconfirmedModel.exit_code: "引擎回报的型号缺失或不符，本次未采用结果。",
        IncompleteText.exit_code: "引擎未返回完整正文，可能已达到长度限制。本次未采用结果。",
        UnconfirmedVersion.exit_code: "无法确认手选模型或智能选择的模型版本，未采用结果。请核对目录和原任务。",
    }.get(job.get("exit_code"), "")


def decode_object(raw):
    """Strict wire JSON, also used when this adapter runs as a standalone script."""
    def fields(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate Ollama field")
        return result

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("invalid Ollama number")
        return number

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=fields,
                            parse_float=finite, parse_constant=finite)
    except RecursionError as exc:
        raise ValueError("nested Ollama response") from exc
    if type(result) is not dict:
        raise ValueError("unexpected Ollama response")
    return result


def delete_receipt(raw):
    """A named delete has no payload. Inventory is verified independently."""
    if raw and raw.strip() != b"null" and decode_object(raw):
        raise ValueError("unexpected cleanup response")
    return {}


def require_complete(response):
    # HTTPResponse.read(n) can return fewer bytes without raising IncompleteRead.
    if getattr(response, "length", None) not in (None, 0):
        raise ValueError("incomplete Ollama response")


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
        require_complete(response)
        return decode_object(raw)
    finally:
        conn.close()


def catalog_key(name):
    """Group potentially identical targets for refusal only, never for grants."""
    if not isinstance(name, str):
        return ""
    return (name.strip().casefold().removeprefix("registry.ollama.ai/")
            .removeprefix("library/").removesuffix(":latest"))


def _conflicts(models):
    # Count before size, version, transport or role filtering. A discarded
    # row can still make a name-only request ambiguous at the engine.
    seen, blocked = set(), set()
    for row in models:
        if not isinstance(row, dict):
            continue
        name = catalog_key(row.get("name"))
        alias = catalog_key(row.get("model", row.get("name")))
        if name != alias:
            blocked.update((name, alias))
        if name in seen:
            blocked.add(name)
        seen.add(name)
    blocked.discard("")
    return blocked


def install_check(data, name, digest):
    """Raw catalog vetoes only. An absent tag still needs all file and owner checks."""
    rows = data.get("models")
    target = catalog_key(name)
    if "error" in data or not isinstance(rows, list) or not target:
        return "unconfirmed"
    result = "absent"
    for row in rows:
        if not isinstance(row, dict):
            return "unconfirmed"
        key = catalog_key(row.get("name"))
        if not key or key != catalog_key(row.get("model", row["name"])):
            return "unconfirmed"
        if key == target or candidate_tag(row["name"]) == name:
            result = "name"
        pin = row.get("digest")
        if (result == "absent" and isinstance(pin, str) and
                pin.strip().lower().removeprefix("sha256:") == digest):
            result = "alias"
    return result


def local_metadata(row):
    """Only absent or empty string remote markers can describe a local entry."""
    return (type(row) is dict and "error" not in row
            and all(row.get(key, "") == "" for key in ("remote_host", "remote_model")))


def status(*, import_target=None, install_checks=None):
    try:
        data = request_json("/api/tags")
        models = data.get("models")
        if "error" in data or not isinstance(models, list):
            raise ValueError("invalid model catalog")
        blocked = _conflicts(models)
        if import_target is not None:
            target = catalog_key(import_target)
            if not target or "cloud" in target:
                raise ValueError("invalid local import target")
            for row in models:
                if (not isinstance(row, dict) or not catalog_key(row.get("name")) or
                        catalog_key(row["name"]) != catalog_key(row.get("model", row["name"]))):
                    raise ValueError("incomplete import inventory")
                if target == catalog_key(row["name"]):
                    if (target in blocked or row["name"] != import_target or
                            not catalog_digest(row.get("digest")) or
                            not engine_counter(row.get("size")) or not local_metadata(row)):
                        raise ValueError("existing import target cannot be verified")
        installed = [{"name": m["name"], "bytes": m.get("size"), **({"digest": m["digest"]} if m.get("digest") else {})}
                     for m in models if isinstance(m, dict)
                     and catalog_key(m.get("name")) and catalog_key(m["name"]) not in blocked
                     and local_metadata(m) and engine_counter(m.get("size"))
                     and not m["name"].endswith((":cloud", "-cloud"))]
        available = any(m["name"] == MODEL for m in legacy_models(installed))
        if install_checks is not None:
            # Only the fixed candidates' verdicts leave this probe. Hidden
            # names, remote addresses and discarded rows stay out of Studio.
            install_checks.update({name: install_check(data, name, preset.digest)
                                   for name, preset in LOCAL_TEXT.items()})
        return {"api": "ready", "installed": installed, "selected": MODEL,
                "model_ready": available, **({"catalog_conflict": True} if blocked else {})}
    except (OSError, HTTPException, ValueError, TypeError):
        return {"api": "unavailable", "installed": [], "selected": MODEL,
                "model_ready": False}


def _reported_model(result, expected, *, optional=False):
    if not local_metadata(result):
        raise UnconfirmedModel("unconfirmed local model response")
    # Some older embedding responses contain vectors only. Do not invent
    # an engine report from the request, even when there is only one model.
    if optional and "model" not in result:
        return None
    actual = result.get("model")
    if not isinstance(actual, str) or not actual.strip() or actual != expected:
        raise UnconfirmedModel("local engine did not confirm the requested model")
    return actual


def plain_reply(row, value):
    # JSON escapes can decode to a lone surrogate. It cannot survive a UTF-8
    # round trip into conversation history or the next model request.
    return (local_metadata(row) and row.get("tool_calls", []) == []
            and type(value) is str and bool(value.strip())
            and not re.search(r"[\ud800-\udfff]", value))


def _completion(result, expected):
    reported = _reported_model(result, expected)
    answer = result.get("response")
    if (result.get("done") is not True or result.get("done_reason", "stop") != "stop"
            or not plain_reply(result, answer)):
        raise IncompleteText("empty or incomplete language model response")
    return reported, answer


MAX_LINE_BYTES = 65536


def pull_frames(response, check_stream):
    """Bound each NDJSON frame and check grants between partial body reads."""
    pending = bytearray()
    while True:
        block = response.read1(MAX_LINE_BYTES)
        if not block:
            if pending:
                raise ValueError("incomplete pull frame")
            require_complete(response)
            return
        offset = 0
        while offset < len(block):
            stop = block.find(b"\n", offset)
            end = len(block) if stop == -1 else stop + 1
            # Reserve the newline even if this read ends midway through a frame.
            if len(pending) + end - offset + int(stop == -1) > MAX_LINE_BYTES:
                raise ValueError("pull stream line too large")
            pending.extend(block[offset:end])
            offset = end
            if stop == -1:
                check_stream(False)
            else:
                yield bytes(pending)
                pending.clear()


def pulling_layer(status, layer):
    if status in ("pulling", "pulling layer"):
        return True
    if not isinstance(status, str) or not isinstance(layer, str):
        return False
    # A short layer name must agree with the digest on this same frame.
    match = re.fullmatch(r"pulling (?:sha256:)?([a-f0-9]{12}|[a-f0-9]{64})", status)
    return bool(match and re.fullmatch(r"sha256:[a-f0-9]{64}", layer)
                and layer[7:].startswith(match[1]))


def engine_counter(value):
    """Exact JSON integers for counts and nanosecond durations, also in browser views."""
    return value if type(value) is int and 0 <= value < 2**53 else None


def generate(prompt):
    if not status()["model_ready"]:
        raise ValueError("local selected model is not installed")
    result = request_json("/api/generate", {
        "model": MODEL, "prompt": prompt, "stream": False, "think": False,
        "keep_alive": 0, "options": {"num_ctx": 8192, "num_predict": 512, "temperature": 0.2},
    }, timeout=300)
    reported, answer = _completion(result, MODEL)
    return {"model": MODEL, "reported_model": reported, "prompt": prompt, "response": answer,
            "done_reason": result.get("done_reason"),
            "eval_count": engine_counter(result.get("eval_count")),
            "eval_duration": engine_counter(result.get("eval_duration")),
            "total_duration": engine_counter(result.get("total_duration"))}


def run_sample():
    result = generate("请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？")
    target = Path("sample-" + uuid.uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    print(target, flush=True)
    return target


SAMPLE_PROMPT = "请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？"
EMBED_INPUTS = ["个人知识库应保留原始证据。", "个人记忆系统需要保存原始资料。", "今天的天气适合户外散步。"]


def catalog_digest(value):
    if isinstance(value, str):
        match = re.fullmatch(r"(?:sha256:)?([a-fA-F0-9]{64})", value)
        if match:
            return match[1].lower()
    return None


def check_residency(model, pin):
    """Reject contradictory runner evidence. Absence after release is normal."""
    if pin is None:
        return  # Old, unversioned requests have no digest to compare.

    def key(name):
        value = catalog_key(name)
        if not value:
            raise UnconfirmedVersion("unidentified resident model")
        return value

    try:
        data = request_json("/api/ps")
    except (OSError, HTTPException, ValueError, RecursionError):
        raise UnconfirmedVersion("residency unavailable") from None
    if not isinstance(data, dict) or "error" in data or not isinstance(data.get("models"), list):
        raise UnconfirmedVersion("invalid residency response")
    target, seen = key(model), False
    for row in data["models"]:
        if not isinstance(row, dict):
            raise UnconfirmedVersion("invalid residency row")
        name = key(row.get("name"))
        alias = key(row.get("model", row["name"]))
        if target not in (name, alias):
            continue
        if (seen or name != alias or catalog_digest(row.get("digest")) != pin or not local_metadata(row)
                or "size_vram" in row and engine_counter(row["size_vram"]) is None):
            raise UnconfirmedVersion("resident version differs or is unknown")
        seen = True


def _check_target(model, studio_pin=None, *, catalog_pin=None):
    installed = status()["installed"]
    if studio_pin is None:
        installed = legacy_models(installed)
    matches = [m for m in installed if m["name"] == model]
    # A manual menu choice is never a Studio provenance grant.
    if catalog_pin is not None:
        if (studio_pin is not None or catalog_digest(catalog_pin) != catalog_pin
                or len(matches) != 1 or catalog_digest(matches[0].get("digest")) != catalog_pin):
            raise UnconfirmedVersion("dialogue catalogue version changed or unavailable")
    if len(matches) != 1 or (studio_pin is not None and
                             (not studio_pin or matches[0].get("digest") != studio_pin)):
        raise ValueError("selected local model is not installed or requires Studio verification")


def model_details(model, *, studio_pin=None, catalog_pin=None):
    _check_target(model, studio_pin, catalog_pin=catalog_pin)
    result = request_json("/api/show", {"model": model}, timeout=15)
    if not local_metadata(result):
        raise UnconfirmedVersion("expected a local model")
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


def generate_text(model, prompt, caps=None, *, catalog_pin=None, before_send=None):
    if catalog_pin is not None:
        caps = model_details(model, catalog_pin=catalog_pin)
    elif caps is None:
        caps = model_details(model)
    if "completion" not in caps:
        raise ValueError("model does not support text generation")
    payload = {"model": model, "prompt": prompt, "stream": False,
               "keep_alive": 0, "options": {"num_ctx": 8192, "num_predict": 1024, "temperature": 0.2}}
    if "thinking" in caps:
        payload["think"] = "low" if model.startswith("gpt-oss:") else False
    if catalog_pin is not None:
        check_residency(model, catalog_pin)
        _check_target(model, catalog_pin=catalog_pin)
    else:
        _check_target(model)
    if before_send is not None:
        # Capability and catalogue calls above may have outlived approval.
        before_send()
    raw = request_json("/api/generate", payload, timeout=600)
    reported, answer = _completion(raw, model)
    if catalog_pin is not None:
        check_residency(model, catalog_pin)
        _check_target(model, catalog_pin=catalog_pin)
    data = {"prompt": prompt, "response": answer, "settings": payload, "reported_model": reported,
            "eval_count": engine_counter(raw.get("eval_count")),
            "eval_duration": engine_counter(raw.get("eval_duration")),
            "done_reason": raw.get("done_reason")}
    n, duration = data["eval_count"], data["eval_duration"]
    if n is not None and duration:
        data["tokens_per_second"] = round(n * 1e9 / duration, 2)
    data.update(model=model, kind="text", capabilities=caps,
                total_duration=engine_counter(raw.get("total_duration")),
                load_duration=engine_counter(raw.get("load_duration")))
    if catalog_pin is not None:
        data["catalog_digest"] = catalog_pin
    return data


def model_test_data(model, kind, *, studio_pin=None, catalog_pin=None, before_embed=None):
    if catalog_pin is not None:
        if studio_pin is not None:
            raise UnconfirmedVersion("conflicting model checks")
        if kind == "text":
            return generate_text(model, SAMPLE_PROMPT, catalog_pin=catalog_pin)
    # The Studio embedding worker already checked the grant and exact files.
    # Its pinned target must still match the live engine, including after show.
    caps = model_details(model, studio_pin=studio_pin, catalog_pin=catalog_pin)
    if kind == "text" and "completion" in caps:
        data = generate_text(model, SAMPLE_PROMPT, caps)
    elif kind == "embedding" and "embedding" in caps:
        # Normalize only to compare the runner. The original, exact
        # Studio grant is independent of this observation and of the lab.
        pin = catalog_pin
        if studio_pin is not None:
            pin = catalog_digest(studio_pin)
            if not pin:
                raise UnconfirmedVersion("invalid Studio embedding version")
        check_residency(model, pin)
        _check_target(model, studio_pin, catalog_pin=catalog_pin)
        if before_embed is not None:
            before_embed()
        raw = request_json("/api/embed", {"model": model, "input": EMBED_INPUTS,
                           "truncate": False, "keep_alive": 0,
                           "options": {"num_ctx": 8192}}, timeout=600)
        reported = _reported_model(raw, model, optional=True)
        if pin is not None:
            check_residency(model, pin)
            _check_target(model, studio_pin, catalog_pin=catalog_pin)
        vectors = raw.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != 3 or not all(isinstance(v, list) for v in vectors):
            raise ValueError("unexpected embedding response")
        # Only an explicitly observed Studio task records these numerical
        # metrics; ordinary adapter calls keep their existing behavior.
        from .performance import engine_response
        engine_response(raw)
        data = {"inputs": EMBED_INPUTS, "reported_model": reported, "dimensions": len(vectors[0]),
                "related_similarity": cosine(vectors[0], vectors[1]),
                "unrelated_similarity": cosine(vectors[0], vectors[2])}
    else:
        raise ValueError("model does not support the requested test")
    if kind == "embedding":
        data.update(model=model, kind=kind, capabilities=caps,
                    total_duration=engine_counter(raw.get("total_duration")),
                    load_duration=engine_counter(raw.get("load_duration")))
        if catalog_pin is not None:
            data["catalog_digest"] = catalog_pin
    return data


def report_digest(data):
    # Detect damaged or mixed reports. This does not authenticate the runner.
    body = {k: v for k, v in data.items() if k != "report_sha256"}
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def run_model_test(model, kind, *, catalog_pin=None, job=None):
    if catalog_pin is not None or job is not None:
        if (not isinstance(job, str) or not re.fullmatch("[0-9a-f]{32}", job)
                or not catalog_pin or catalog_digest(catalog_pin) != catalog_pin
                or not model or model == "auto" or kind not in ("text", "embedding")):
            raise UnconfirmedVersion("invalid laboratory selection")
    target = Path("sample-" + (job or uuid.uuid4().hex) + ".json")
    if os.path.lexists(target):
        raise ValueError("prior report exists, check original task")
    data = model_test_data(model, kind, catalog_pin=catalog_pin)
    if job is not None:
        data["lab_job"] = job
        data["report_sha256"] = report_digest(data)
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    if len(raw) > LIMIT:
        raise ValueError("report exceeds limit")
    with target.open("xb") as out:
        out.write(raw)
    print(target, flush=True)
    return target


if __name__ == "__main__":
    try:
        if len(sys.argv) == 1:
            run_sample()
        elif len(sys.argv) == 3:
            run_model_test(sys.argv[1], sys.argv[2])
        elif (len(sys.argv) == 5 and sys.argv[3].startswith("--catalog=")
              and sys.argv[4].startswith("--job=")):
            run_model_test(sys.argv[1], sys.argv[2], catalog_pin=sys.argv[3][10:], job=sys.argv[4][6:])
        else:
            raise ValueError("expected model and test kind")
    except (UnconfirmedModel, IncompleteText, UnconfirmedVersion) as exc:
        print(f"LLM inference failed: {exc}", file=sys.stderr)
        raise SystemExit(exc.exit_code)
    except (OSError, HTTPException, ValueError) as exc:
        print(f"LLM inference failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
