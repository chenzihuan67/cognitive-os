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
        value = json.loads(raw)
        require(not isinstance(value, dict) or not value.get("error"), "服务报告错误")
        return value
    finally:
        conn.close()


def resident():
    rows = api("/api/ps")["models"]
    require(isinstance(rows, list), "驻留状态未知")
    result = {}
    for row in rows:
        name, size = row["name"], row["size_vram"]
        require(isinstance(name, str) and name and name not in result and
                type(size) is int and size >= 0 and row["digest"], "驻留状态未知")
        result[name] = dict(bytes=size, digest=row["digest"])
    return result


def catalog(image=False):
    if image:
        current = api("/sdapi/v1/options")["sd_model_checkpoint"]
        return [dict(name=m["title"], digest=m["sha256"]) for m in api("/sdapi/v1/sd-models")
                if m["title"] == current and re.fullmatch("[a-fA-F0-9]{64}", m.get("sha256") or "")
                and m.get("filename", "").lower().endswith(".safetensors")]
    status = ollama_adapter.status()
    require(status["api"] == "ready", "Ollama 不可用")
    return [m for m in status["installed"]
            if re.fullmatch("(sha256:)?[a-fA-F0-9]{64}", m.get("digest") or "")
            and "cloud" not in m["name"].lower()]


def describe(kind, name):
    if kind=="comfy":
        require(name==comfy.NAME,"未知 ComfyUI 预设")
        return comfy.profile()
    matches = [m for m in catalog(kind == "image") if m["name"] == name]
    require(len(matches) == 1, "模型缺失、未激活或摘要不明")
    model = matches[0]
    if kind != "image":
        meta = api("/api/show", {"model": name})
        capabilities = meta.get("capabilities")
        required = ("embedding",) if kind=="embedding" else ("completion",)
        if kind=="unload":
            required = ("completion","embedding")
        require(isinstance(capabilities,list) and not meta.get("remote_host") and not meta.get("remote_model") and
                any(c in capabilities for c in required), "不支持远程模型或能力未知")
        model = dict(model, license=meta.get("license"), version=api("/api/version")["version"])
    return model


def diagnostics(legacy=False):
    result = {"gpu": inventory.probe_nvidia(), "ffmpeg": bool(shutil.which("ffmpeg"))}
    for label, func in (("models", catalog), ("images", lambda: catalog(True)), ("loaded", resident)):
        if (label=="images" and not legacy) or (label=="loaded" and result["models"] is None):
            result[label]=None
            continue
        try:
            result[label] = func()
        except Exception:
            result[label] = None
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


def preflight(spec, checked_xl=None):
    kind = spec["kind"]
    if kind == "video":
        require(spec["binary"] == digest(Path(ffmpeg()).read_bytes()), "FFmpeg 已更换")
    if kind not in GPU:
        return
    require((checked_xl if checked_xl is not None else describe(kind, spec["name"])) == spec["model"], "模型或引擎变化")
    if kind=="comfy":
        comfy.idle()
    elif kind != "image":
        live = resident()
        if kind == "unload":
            require(live.get(spec["name"], {}).get("digest") == spec["model"]["digest"], "未确认目标驻留")
        else:
            if live and (list(live) != [spec["name"]] or
                         live[spec["name"]]["digest"] != spec["model"]["digest"]):
                raise ResourceUnavailable("请先核对并卸载其他模型")
    if kind != "unload":
        gpu = inventory.probe_nvidia()
        if (gpu["status"] != "ok" or len(gpu["devices"]) != 1 or
                gpu["devices"][0]["memory_free_mib"] is None or
                gpu["devices"][0]["memory_free_mib"] < spec["minimum"]):
            raise ResourceUnavailable("单卡可用显存未知或不足")


class FinishedTextError(ValueError):
    """The named synchronous call ended, but its result cannot be released."""


def text_result(result):
    # Caller has already validated done=True and the exact requested model.
    reason = result.get("done_reason")
    value = result.get("response")
    count = result.get("eval_count")
    stats = f"（生成 {count} token）" if type(count) is int and count >= 0 else ""
    if reason == "length":
        raise FinishedTextError("生成已结束，达到长度限制，未收取截断文本"+stats)
    if reason != "stop":
        raise FinishedTextError("生成已结束，结束原因缺失或不支持，未收取文本"+stats)
    if not isinstance(value, str) or not value.strip():
        raise FinishedTextError("生成已结束，未返回有效正文"+stats)
    return value.encode()


def execute(spec, raw):
    kind, name = spec["kind"], spec["name"]
    if kind == "report":
        return report(raw)
    if kind == "video":
        return clip(raw, ffmpeg())
    if kind == "embedding":
        output=ollama_adapter.model_test_data(name,"embedding")
        require(describe(kind,name)==spec["model"],"执行后模型变化")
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
            if "think" in spec:
                payload["think"] = spec["think"]
        result = api("/api/generate", payload)
        require(result["done"] is True and result["model"] == name, "模型不符或响应不完整")
        if kind == "text":
            output = text_result(result)
        else:
            live = resident()
            # The engine can acknowledge unload before /api/ps changes.
            # Poll only the read endpoint, never replay the model operation.
            if kind=="unload":
                for delay in (0.1,0.2,0.4,0.8,1.5):
                    if name not in live or live[name].get("digest") != spec["model"]["digest"]:
                        break
                    sleep(delay)
                    live = resident()
            require((name not in live) if kind == "unload" else
                    live.get(name,{}).get("digest") == spec["model"]["digest"], "驻留变化尚未确认")
            output = json.dumps({"action":kind,"model":name,"resident":live}).encode()
    require(describe(kind, name) == spec["model"], "执行后模型变化")
    return output
