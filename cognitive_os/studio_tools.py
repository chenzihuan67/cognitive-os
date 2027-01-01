"""Fixed, trusted local adapters. No arbitrary commands, URLs or output paths."""
import base64
import csv
from hashlib import sha256
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
from time import sleep
import zlib

from . import inventory, ollama_adapter, sd_adapter, studio_comfy as comfy

LIMIT = 16 << 20
SUFFIX = dict(report="json", video="mp4", text="txt", image="png", comfy="png",
              load="json", unload="json")
SUFFIX["import"] = "json"
SUFFIX["embedding"] = "json"
GPU = {"comfy","text", "image", "load", "unload","embedding"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def api(path, data=None):
    engine = sd_adapter if path.startswith('/sdapi/') else ollama_adapter
    timeout = 300 if data else 8
    conn = HTTPConnection("127.0.0.1", engine.PORT, timeout=min(timeout, ollama_adapter.CONNECT_TIMEOUT))
    try:
        conn.connect()
        conn.timeout = timeout
        conn.sock.settimeout(timeout)
        body = json.dumps(data).encode() if data is not None else None
        conn.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        length = response.getheader("Content-Length")
        require(response.status == 200 and (length is None or
                (length.isdecimal() and int(length) <= LIMIT)), "服务拒绝请求或响应过大")
        raw = response.read(LIMIT + 1)
        require(len(raw) <= LIMIT and (length is None or len(raw) == int(length)), "响应截断或超限")
        value = ollama_adapter.decode_object(raw) if engine is ollama_adapter else json.loads(raw)
        require(not isinstance(value, dict) or not value.get("error"), "服务报告错误")
        return value
    finally:
        conn.close()


def _manifest_id(pin):
    # Compare only for evidence of continued residence. Never turn an alias
    # into authority to select, execute or unload a different name.
    require(isinstance(pin, str) and re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", pin, re.I),
            "驻留摘要未核实")
    return pin.lower().removeprefix("sha256:")


def resident():
    data = api("/api/ps")
    require(isinstance(data, dict) and "error" not in data and
            isinstance(data.get("models"), list), "驻留状态未知")
    result, seen = {}, set()
    for row in data["models"]:
        require(isinstance(row, dict), "驻留状态未知")
        name, size = row.get("name"), row.get("size_vram")
        key = ollama_adapter.catalog_key(name)
        require(key and key not in seen and key == ollama_adapter.catalog_key(row.get("model", name)) and
                ollama_adapter.engine_counter(size) is not None and ollama_adapter.local_metadata(row), "驻留状态未知")
        seen.add(key)
        _manifest_id(row.get("digest"))
        result[name] = dict(bytes=size, digest=row["digest"])
    return result


def _check_runner_version(live, name, pin, message):
    # An alternate spelling can contradict a receipt. It never makes
    # that row eligible for selection, approval, load or unload by name.
    target = ollama_adapter.catalog_key(name)
    for actual, row in live.items():
        if actual == name:
            require(row["digest"] == pin, message)
        elif ollama_adapter.catalog_key(actual) == target:
            require(_manifest_id(row["digest"]) == _manifest_id(pin), message)


def _released(live, name, pin):
    _check_runner_version(live, name, pin, "驻留变化尚未确认")
    target = _manifest_id(pin)
    return all(_manifest_id(row.get("digest")) != target for row in live.values())


def catalog(image=False, *, report=None, import_target=None, install_checks=None):
    if image:
        current = api("/sdapi/v1/options")["sd_model_checkpoint"]
        return [dict(name=m["title"], digest=m["sha256"]) for m in api("/sdapi/v1/sd-models")
                if m["title"] == current and re.fullmatch("[a-fA-F0-9]{64}", m.get("sha256") or "")
                and m.get("filename", "").lower().endswith(".safetensors")]
    # When importing, the unfiltered inventory must also confirm the name.
    options = {}
    if import_target is not None:
        options["import_target"] = import_target
    if install_checks is not None:
        options["install_checks"] = install_checks
    status = ollama_adapter.status(**options)
    require(status["api"] == "ready", "Ollama 不可用")
    rows = [m for m in status["installed"] if "cloud" not in m["name"].lower()]
    verified = [m for m in rows if ollama_adapter.catalog_digest(m.get("digest"))]
    if report is not None and (status.get("catalog_conflict") or len(rows) != len(verified)):
        report["catalog_incomplete"] = True
    return verified


def require_vacant_import(name):
    """Check the raw target before trusting a filtered local model list."""
    rows = catalog(import_target=name)
    require(not any(m["name"] == name for m in rows), "导入名称已占用，不覆盖已有模型。")


class ModelDirectoryChanged(ValueError):
    """A named lookup no longer resolves to the original model."""


class ModelNotRegistered(ValueError):
    """Only Studio.submit can confirm that this particular ID was unused."""


def describe(kind, name, *, expected_pin=None):
    return _describe(kind, name, expected_pin=expected_pin)


def inspect_model(name, authorize):
    """Same local metadata read as a description, without creating a task."""
    return _describe("inspect", name, authorize)


def _describe(kind, name, authorize=None, *, expected_pin=None):
    if kind=="comfy":
        require(name==comfy.NAME,"未知 ComfyUI 预设")
        return comfy.profile()
    matches = [m for m in catalog(kind == "image") if m["name"] == name]
    if kind != "image" and expected_pin is not None and (
            len(matches) != 1 or matches[0]["digest"] != expected_pin):
        # Never ask a same-name replacement for the selected model's terms.
        raise ModelDirectoryChanged("模型目录有变，请刷新后再核对")
    require(len(matches) == 1, "模型缺失、未激活或摘要不明")
    model = matches[0]
    if kind != "image":
        if authorize is not None:
            authorize(model["digest"])
        meta = api("/api/show", {"model": name})
        capabilities = meta.get("capabilities")
        required = ("embedding",) if kind=="embedding" else ("completion",)
        if kind=="unload" or authorize is not None:
            required = ("completion","embedding")
        require(isinstance(capabilities,list) and ollama_adapter.local_metadata(meta) and
                any(c in capabilities for c in required), "不支持远程模型或能力未知")
        model = dict(model, license=meta.get("license"), version=api("/api/version")["version"])
        # show and version may block. No operation can take the report's
        # license or capabilities on faith after the tag has moved.
        current = [m["digest"] for m in catalog() if m["name"]==name]
        if current != [model["digest"]]:
            raise ModelDirectoryChanged("模型目录有变，请刷新后再核对")
        if authorize is not None:
            # Only the details panel gets this field. Old queue descriptors
            # are compared in full and must remain compatible.
            require(all(isinstance(c,str) for c in capabilities), "模型能力未核实")
            authorize(model["digest"])
            model["capabilities"] = [c for c in ("completion","embedding","vision") if c in capabilities]
    return model


def diagnostics(legacy=False):
    result = {"gpu": inventory.probe_nvidia(), "ffmpeg": bool(shutil.which("ffmpeg"))}
    checks = {}
    for label, func in (("models", lambda: catalog(report=result, install_checks=checks)),
                        ("images", lambda: catalog(True)), ("loaded", resident)):
        if (label=="images" and not legacy) or (label=="loaded" and result["models"] is None):
            result[label]=None
            continue
        try:
            result[label] = func()
        except Exception:
            result[label] = None
    if result["models"] is not None:
        result["install_checks"] = checks
    result["comfy"],result["comfy_note"]=comfy.discover()
    return result


def report(raw):
    rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(next(rows, None) == ["id", "amount"], "需要 id,amount 两列")
    totals = {}
    for key, amount in rows:
        require(key.strip() and (not amount or re.fullmatch("-?[0-9]{1,18}", amount)), "ID 或整数金额无效")
        require(key in totals or len(totals) < 50000, "超过五万个不同 ID")
        item = totals.setdefault(key, dict(known_sum=None, missing=0, rows=0))
        item["rows"] += 1
        if amount:
            item["known_sum"] = (item["known_sum"] or 0) + int(amount)
        else:
            item["missing"] += 1
    require(totals, "没有数据")
    return json.dumps(totals, ensure_ascii=False, indent=2, sort_keys=True).encode()


def png_size(raw):
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "仅支持 PNG")
    pos, body, size = 8, [], None
    while pos < len(raw):
        n, name = struct.unpack(">I4s", raw[pos:pos+8])
        chunk = raw[pos+8:pos+8+n]
        pos += n + 12
        require(pos <= len(raw) and zlib.crc32(name+chunk) ==
                int.from_bytes(raw[pos-4:pos], "big"), "PNG 校验失败")
        if size is None:
            require(name == b"IHDR" and n == 13, "PNG 头错误")
            w, h, depth, color, comp, filt, inter = struct.unpack(">IIBBBBB", chunk)
            require(0 < w <= 4096 and 0 < h <= 4096 and depth == 8 and color in (2,6)
                    and not (comp or filt or inter), "需要非交错 8 位 RGB/RGBA PNG，最大 4096")
            size = (w,h)
        elif name == b"IDAT":
            body.append(chunk)
        elif name == b"IEND":
            require(n == 0 and pos == len(raw), "PNG 尾部错误")
            stride = w * (3 if color == 2 else 4) + 1
            decoder = zlib.decompressobj()
            pixels = decoder.decompress(b"".join(body), stride*h+1)
            require(decoder.eof and not decoder.unused_data and len(pixels) == stride*h
                    and max(pixels[::stride]) <= 4, "PNG 像素无效")
            return size
        else:
            require(name[:1].islower() and name != b"acTL", "不支持该 PNG 块")
    raise ValueError("PNG 不完整")


def ffmpeg():
    path = shutil.which("ffmpeg")
    require(path, "请安装 FFmpeg 并加入 PATH")
    return str(Path(path).resolve())


def clip(raw, tool):
    png_size(raw)
    def run(data, *args):
        proc = subprocess.run([tool, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist",
                               "pipe", *args], input=data, capture_output=True, timeout=60, check=True)
        require(0 < len(proc.stdout) <= LIMIT, "媒体结果为空或过大")
        return proc.stdout
    media = run(raw, "-framerate", "24", "-f", "png_pipe", "-i", "pipe:0", "-vf",
                "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop=47",
                "-r", "24", "-frames:v", "48", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1")
    frames = run(media, "-f", "mov", "-i", "pipe:0", "-map", "0:v:0", "-f", "framemd5", "pipe:1")
    require(len([x for x in frames.splitlines() if not x.startswith(b"#")]) == 48, "视频回读帧数异常")
    return media


class ResourceUnavailable(ValueError):
    """A resource check prevented execution before the task left the queue."""


class ImportUnavailable(ResourceUnavailable):
    message = "导入名称已占用或模型目录未核实。请核对原任务和模型列表，勿重复提交。"


class InstallNotStarted(ValueError):
    """The reservation committed but this request never reached pull."""


class GrantNotIssued(ValueError):
    """This owner request failed verification before a grant could commit."""


class PendingLoad(ValueError):
    """A different request already registered the same active warm-up."""


class PendingUnload(ValueError):
    """An equivalent release has not finished. Never auto-run its ID."""


class ChatSourceWithdrawn(ValueError):
    """A fresh follow-up was refused before insertion, after a verified withdrawal."""


class AssetUnavailable(ValueError):
    """The selected managed copy cannot currently be used for import."""
    def __init__(self):
        super().__init__("托管副本校验失败、已变化或不可用。请先在模型库核对并重新校验。")


def _check_capacity(minimum):
    gpu = inventory.probe_nvidia()
    if (gpu["status"] != "ok" or len(gpu["devices"]) != 1 or
            type(gpu["devices"][0].get("memory_free_mib")) is not int or
            gpu["devices"][0]["memory_free_mib"] < minimum):
        raise ResourceUnavailable("单卡可用显存未知或不足")


def preflight(spec, checked_xl=None):
    kind = spec["kind"]
    if kind == "import":
        # Before claiming the task, both Studio entry points can still
        # preserve the original queue position without opening the picker.
        try:
            require_vacant_import(spec["name"])
        except (ValueError, OSError, RecursionError):
            raise ImportUnavailable(ImportUnavailable.message) from None
        return
    if kind == "video":
        require(spec["binary"] == digest(Path(ffmpeg()).read_bytes()), "FFmpeg 已更换")
    if kind not in GPU:
        return
    if kind in ("text", "embedding", "load"):
        # nvidia-smi can block for seconds. Read the live tag and runner
        # after that wait, as close as possible to sending the question.
        require(type(spec.get("minimum")) is int and spec["minimum"] > 0, "原单最低空闲显存未核实")
        _check_capacity(spec["minimum"])
    current_model = checked_xl if checked_xl is not None else describe(
        kind, spec["name"], expected_pin=spec["model"]["digest"] if kind not in ("image","comfy") else None)
    require(current_model == spec["model"], "模型或引擎变化")
    if kind=="comfy":
        comfy.idle()
    elif kind != "image":
        live = resident()
        if kind == "unload":
            require(live.get(spec["name"], {}).get("digest") == spec["model"]["digest"], "未确认目标驻留")
        elif live and (list(live) != [spec["name"]] or
                       live[spec["name"]]["digest"] != spec["model"]["digest"]):
            raise ResourceUnavailable("请先核对并卸载其他模型")
        # Every Ollama request uses a tag. Even an empty /ps result or a
        # still-resident old runner says nothing about the current tag.
        current = [m["digest"] for m in catalog() if m["name"] == spec["name"]]
        require(current == [spec["model"]["digest"]],
                "模型目录有变，未请求卸载" if kind == "unload" else "模型目录有变，未发送模型请求")
    if kind in ("comfy", "image"):
        _check_capacity(spec["minimum"])


class FinishedTextError(ValueError):
    """The named synchronous call ended, but its result cannot be released."""


def text_result(result):
    # Caller has already validated done=True and the exact requested model.
    reason = result.get("done_reason")
    value = result.get("response")
    count = ollama_adapter.engine_counter(result.get("eval_count"))
    stats = f"（生成 {count} token）" if count is not None else ""
    if reason == "length":
        raise FinishedTextError("生成已结束，达到长度限制，未收取截断文本"+stats)
    if reason != "stop":
        raise FinishedTextError("生成已结束，结束原因缺失或不支持，未收取文本"+stats)
    if not isinstance(value, str) or not value.strip():
        raise FinishedTextError("生成已结束，未返回有效正文"+stats)
    return value.encode()


def execute(spec, raw, *, before_embed=None):
    kind, name = spec["kind"], spec["name"]
    if kind == "report":
        return report(raw)
    if kind == "video":
        return clip(raw, ffmpeg())
    if kind == "embedding":
        output=ollama_adapter.model_test_data(name,"embedding",studio_pin=spec["pin"],before_embed=before_embed)
        require(describe(kind,name,expected_pin=spec["model"]["digest"])==spec["model"],"执行后模型变化")
        return json.dumps(output,ensure_ascii=False).encode()
    if kind == "image":
        result = api("/sdapi/v1/txt2img", dict(prompt=raw.decode(), width=512, height=512,
                     steps=16, batch_size=1, n_iter=1, save_images=False, do_not_save_samples=True,
                     do_not_save_grid=True, send_images=True))
        image, = result["images"]
        output = base64.b64decode(image.removeprefix("data:image/png;base64,"), validate=True)
        require(png_size(output) == (512,512), "图像尺寸有误")
        info = json.loads(result["info"])
        reported = info.get("sd_model_hash")
        require(isinstance(reported,str) and len(reported)>=10 and spec["model"]["digest"].startswith(reported),
                "无法核实实际出图模型")
    else:
        payload = dict(model=name, stream=False, keep_alive=0 if kind == "unload" else "5m")
        if kind == "text":
            payload.update(prompt=raw.decode(), options={"num_predict":spec.get("max_tokens",1024)})
            if spec.get("release_after_text") is True:
                payload["keep_alive"] = 0
            if "think" in spec:
                payload["think"] = spec["think"]
        result = api("/api/generate", payload)
        require(ollama_adapter.local_metadata(result) and result.get("done") is True
                and result.get("model") == name, "模型不符或响应不完整")
        if kind == "text":
            from .performance import engine_response
            engine_response(result)
            output = text_result(result)
            # A name is not a version. A catalog can still list the pinned
            # manifest while the runner reports another one under that tag.
            # A released model may already be absent. Do not reload it or
            # treat absence as proof of which bytes produced the reply.
            _check_runner_version(resident(), name, spec["model"]["digest"],
                                  "同名驻留模型版本变化，未收取回答")
        else:
            live = resident()
            # The engine can acknowledge unload before /api/ps changes.
            # Poll only the read endpoint, never replay the model operation.
            pin = spec["model"]["digest"]
            if kind=="unload":
                for delay in (0.1,0.2,0.4,0.8,1.5):
                    if _released(live, name, pin):
                        break
                    sleep(delay)
                    live = resident()
                require(_released(live, name, pin), "驻留变化尚未确认")
            else:
                require(live.get(name,{}).get("digest") == pin, "驻留变化尚未确认")
            # The task receipt concerns only the requested model. It does
            # not certify free VRAM or record unrelated models in the ledger.
            target = {name: live[name]} if name in live else {}
            output = json.dumps({"action":kind,"model":name,"scope":"target","resident":target}).encode()
    require(describe(kind, name, expected_pin=spec["model"].get("digest")) == spec["model"], "执行后模型变化")
    return output
