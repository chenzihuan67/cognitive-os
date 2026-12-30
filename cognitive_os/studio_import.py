"""Import one operator-selected, checksum-pinned GGUF into trusted local Ollama."""
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from . import ollama_adapter
from .studio_tools import api, catalog, require, require_vacant_import
from .vault_candidate import plain


def choose():
    # The HTTP client cannot supply a path. Tk must own its process's main thread.
    code = """import json, tkinter as tk
from tkinter.filedialog import askopenfilename
root = tk.Tk()
root.withdraw()
print(json.dumps(askopenfilename(title='Select verified local GGUF',filetypes=[('GGUF','*.gguf')])))
"""
    selection = subprocess.run([sys.executable,"-I","-c",code],check=True,
                               timeout=180,capture_output=True)
    name = json.loads(selection.stdout)
    require(name and not name.startswith(("//",chr(92)*2)), "已取消或不支持网络路径")
    path = plain(Path(name))
    require(path.is_absolute() and path.suffix.lower()==".gguf" and path.is_file(), "需要本地 GGUF 文件")
    return path


def upload(stream, expected):
    conn = HTTPConnection("127.0.0.1",ollama_adapter.PORT,timeout=600)
    try:
        conn.request("POST","/api/blobs/sha256:"+expected,stream,
                     {"Content-Type":"application/octet-stream","Content-Length":str(os.fstat(stream.fileno()).st_size)})
        require(conn.getresponse().status == 201, "模型字节未确认")
    finally:
        conn.close()


def install(spec, authorized, managed=None):
    name = spec["name"]
    with (managed or choose()).open("rb") as stream:
        require(stream.read(4)==b"GGUF", "文件类型不符")
        stream.seek(0)
        expected = spec["pin"]
        require(hashlib.file_digest(stream,"sha256").hexdigest()==expected, "来源摘要不符")
        stream.seek(0)
        # Selection and hashing may outlive the queue's inventory check.
        require_vacant_import(name)
        authorized()
        upload(stream,expected)
    # An upload is already a write. Leave a later collision unresolved,
    # never adopt the competing tag or invite the caller to re-send.
    require_vacant_import(name)
    authorized()
    result = api("/api/create",dict(model=name,files={"model.gguf":"sha256:"+expected},stream=False))
    require(result.get("status")=="success", "导入结果未知")
    item, = [m for m in catalog(import_target=name) if m["name"]==name]
    return json.dumps({"source_sha256":expected,"installed":item}).encode()


def checked_weight(receipt, name, pin):
    """Check a recorded binding only after Studio has validated the task and result."""
    if not isinstance(receipt, dict) or not isinstance(pin, str) or not re.fullmatch("[a-f0-9]{64}",pin):
        return False
    item, proof = receipt.get("installed"), receipt.get("weight_check")
    if not isinstance(item, dict) or not isinstance(proof, dict):
        return False
    manifest = ollama_adapter.catalog_digest(item.get("digest"))
    return bool(manifest and item.get("name") == name and receipt.get("source_sha256") == pin
                and proof.get("kind") == "gguf-sha256-v1" and proof.get("source") == pin
                and proof.get("manifest") == manifest and type(proof.get("bytes")) is int
                and proof["bytes"] >= 4)


def _unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "导入清单字段重复。")
    return data


def task_id(name):
    """The reserved Studio tag identifies a receipt, not a file or a grant."""
    match = re.fullmatch(r"studio-([a-f0-9]{32})", ollama_adapter.catalog_key(name))
    return match[1] if match else None


def _weight_layer(root, item, source, size):
    # Reuse the original fixed layouts and byte verifier. Never use a path
    # from a client, a manifest or a proposed model name.
    from . import studio_install
    name = item["name"]
    path = studio_install.manifest_path(root, name)
    require(path, "未找到本次导入清单。")
    with path.open("rb") as stream:
        raw = stream.read((1 << 20) + 1)
    manifest = hashlib.sha256(raw).hexdigest()
    require(len(raw) <= 1 << 20 and manifest == ollama_adapter.catalog_digest(item["digest"]),
            "导入清单与引擎报告不一致。")
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    layers = data.get("layers") if isinstance(data, dict) else None
    require(isinstance(layers, list) and 0 < len(layers) <= 64
            and all(isinstance(layer, dict) and isinstance(layer.get("mediaType"), str)
                    for layer in layers), "导入清单缺少可核对的层。")
    weights = [layer for layer in layers if layer["mediaType"] == "application/vnd.ollama.image.model"]
    require(len(weights) == 1 and weights[0].get("digest") == "sha256:" + source
            and type(weights[0].get("size")) is int and weights[0]["size"] == size,
            "导入模型层与选定文件不一致。")
    return path, raw, weights, manifest


def _verify_weight(root, item, source, size, checkpoint):
    from . import studio_install
    name = item["name"]
    path, raw, weights, manifest = _weight_layer(root, item, source, size)
    # Only hash the one requested model layer. No traversal of other assets.
    identity = studio_install.verify_files(root, name, raw, weights, checkpoint=checkpoint)
    current = [m for m in catalog(import_target=name) if m["name"] == name]
    checkpoint()
    require(current == [item] and studio_install._identity(root, name, raw, weights) == identity
            and plain(path).read_bytes() == raw,
            "核验期间导入目标已变化。")
    return dict(kind="gguf-sha256-v1", source=source, manifest=manifest, bytes=size), identity


def check_current(access, receipt, spec, pin):
    """Recheck only the exact recorded manifest and the selected model layer's stamp."""
    from . import studio_install
    name = spec["name"]
    require(name == "studio-" + spec["request"] + ":latest" and task_id(name) == spec["request"]
            and receipt["installed"]["name"] == name and receipt["source_sha256"] == spec["pin"]
            and ollama_adapter.catalog_digest(pin)
            and ollama_adapter.catalog_digest(receipt["installed"]["digest"]) == ollama_adapter.catalog_digest(pin),
            "原导入版本不符。")
    if "weight_check" not in receipt and "file_binding" not in receipt:
        # Older, directory-only receipts keep the exact tag/version check.
        # They never acquire proof of ownership or a derived grant.
        return False
    require(checked_weight(receipt, name, spec["pin"]) and receipt.get("file_binding"),
            "原导入缺少文件核验记录。")
    service = getattr(getattr(access, "control", None), "services", None)
    require(service is not None and studio_install.supported(service.root), "无法核对原引擎。")
    base, process = service.root, service.process
    status = service.status()
    pid = status.get("pid")
    require(status.get("owned") is True and type(pid) is int and pid > 0, "无法核对原引擎。")
    root = plain(base / "Resources" / "Models" / "Ollama")
    _, raw, weights, _ = _weight_layer(root, receipt["installed"], spec["pin"], receipt["weight_check"]["bytes"])
    require(studio_install._identity(root, name, raw, weights) == receipt["file_binding"],
            "原导入文件有变。")
    now = service.status()
    require(now.get("owned") is True and now.get("pid") == pid and service is access.control.services
            and service.process is process and service.root == base, "核对时受管引擎已变化。")
    return True


def install_task(access, spec, authorized, managed=None):
    """Bind only a Studio-owned engine. An input asset is not engine ownership."""
    service = getattr(getattr(access, "control", None), "services", None)
    if service is None:
        return install(spec, authorized, managed)
    from . import studio_install
    status = service.status()
    if not status.get("owned") or not studio_install.supported(service.root):
        return install(spec, authorized, managed)
    pid, base, process = status.get("pid"), service.root, service.process
    name = spec["name"]
    require(type(pid) is int and pid > 0 and re.fullmatch(r"[0-9a-f]{32}", spec["request"])
            and name == "studio-" + spec["request"] + ":latest"
            and re.fullmatch(r"[0-9a-f]{64}", spec["pin"]), "无法确认托管导入目标。")
    root = plain(base / "Resources" / "Models" / "Ollama")

    def checkpoint():
        now = service.status()
        require(service is access.control.services and service.process is process and
                now.get("owned") is True and now.get("pid") == pid and service.root == base,
                "原托管引擎已变化。")
        authorized()

    def before_write():
        require(studio_install.manifest_path(root, name) is None, "同名导入清单已存在。")
        checkpoint()

    path = managed or choose()
    size = plain(path).stat().st_size
    receipt = json.loads(install(spec, before_write, path))
    try:
        checkpoint()
        item = receipt["installed"]
        require(item["name"] == name and receipt["source_sha256"] == spec["pin"], "导入记录不符。")
        receipt["weight_check"], receipt["file_binding"] = _verify_weight(
            root, item, spec["pin"], size, checkpoint)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ValueError("权重核验未通过。请核对原导入任务，勿重复提交。") from None
    return json.dumps(receipt).encode()
