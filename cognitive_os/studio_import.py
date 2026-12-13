"""Import one operator-selected, checksum-pinned GGUF into trusted local Ollama."""
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys

from . import ollama_adapter
from .studio_tools import api, catalog, require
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
        authorized()
        upload(stream,expected)
    tags = api("/api/tags")["models"]
    require(isinstance(tags,list) and all(m["name"]!=name for m in tags), "目标名称已存在")
    authorized()
    result = api("/api/create",dict(model=name,files={"model.gguf":"sha256:"+expected},stream=False))
    require(result.get("status")=="success", "导入结果未知")
    item, = [m for m in catalog() if m["name"]==name]
    return json.dumps({"source_sha256":expected,"installed":item}).encode()
