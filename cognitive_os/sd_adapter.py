"""Adapter for an explicitly started, trusted local AUTOMATIC1111 API."""
import base64
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sys
import uuid

HOST = "127.0.0.1"
PORT = 7860
LIMIT = 16 * 1024 * 1024


def request_json(path, payload=None, timeout=2):
    connection = HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        connection.request("POST" if body is not None else "GET", path, body,
                           {"Content-Type": "application/json"} if body is not None else {})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"local SD API HTTP {response.status}")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("local SD response too large")
        return json.loads(raw)
    finally:
        connection.close()


def catalog(webui):
    if not webui:
        return {"status": "not_found", "checkpoints": [], "api": "not_checked"}
    folder = Path(webui) / "models" / "Stable-diffusion"
    checkpoints = []
    scanned = 0
    truncated = False
    if folder.is_dir():
        base = folder.resolve()
        for directory, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = [d for d in sorted(dirs) if (Path(directory) / d).resolve() == Path(directory) / d]
            scanned += 1 + len(dirs) + len(files)
            if scanned > 10000:
                truncated = True
                break
            for name in sorted(files):
                path = Path(directory) / name
                if path.suffix.lower() not in (".safetensors", ".ckpt"):
                    continue
                try:
                    if path.resolve() != path or not path.is_file():
                        continue
                    checkpoints.append({"name": str(path.relative_to(base)), "bytes": path.stat().st_size})
                except OSError:
                    continue
                if len(checkpoints) >= 200:
                    truncated = True
                    break
            if truncated:
                break
    try:
        models = request_json("/sdapi/v1/sd-models")
        api = "ready" if isinstance(models, list) else "unexpected_response"
    except (OSError, HTTPException, ValueError):
        api = "unavailable"
    return {"status": "found" if folder.is_dir() else "no_checkpoint_directory",
            "checkpoints": checkpoints, "truncated": truncated, "api": api}


def generate_sample():
    # Fixed non-private prompt, one image, existing loaded model, no setting changes.
    result = request_json("/sdapi/v1/txt2img", {
        "prompt": "a simple blue ceramic cup on a wooden table, soft daylight",
        "negative_prompt": "", "width": 512, "height": 512, "steps": 12,
        "batch_size": 1, "n_iter": 1, "seed": 42,
        "send_images": True, "save_images": False,
    }, timeout=300)
    if not isinstance(result, dict) or not isinstance(result.get("images"), list) or len(result["images"]) != 1:
        raise ValueError("expected one image")
    encoded = result["images"][0]
    if not isinstance(encoded, str):
        raise ValueError("invalid image encoding")
    if encoded.startswith("data:image/png;base64,"):
        encoded = encoded.split(",", 1)[1]
    png = base64.b64decode(encoded, validate=True)
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("expected PNG output; check WebUI sample format")
    target = Path("sample-" + uuid.uuid4().hex + ".png")
    with target.open("xb") as stream:
        stream.write(png)
    print(target, flush=True)
    return target


if __name__ == "__main__":
    try:
        generate_sample()
    except (OSError, HTTPException, ValueError) as exc:
        print(f"SD inference failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
