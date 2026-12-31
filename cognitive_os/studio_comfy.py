"""Optional, dedicated loopback backend. Accept text, never executable user workflows."""
from functools import lru_cache
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from uuid import UUID

from .vault_candidate import plain


def default_root(checkout):
    # A portable Ship can sit directly under a drive or share root. There
    # is then no grandparent to use for its optional image installation.
    if len(checkout.parents) < 2:
        return None
    root = checkout.parents[1]
    if root == root.parent and checkout.parent.name.casefold() != "projects":
        return None
    return root


def configure_root(root):
    global ROOT, BASE
    ROOT = root
    BASE = root / "Resources/ComfyUI-Studio" if root is not None else None


configure_root(default_root(Path(__file__).resolve().parent.parent))
NO_ROOT = "未指定图片环境所在的软件目录，图片功能暂停。"
PORT = 8188
NAME = "Z-Image-Turbo · BF16"
SOURCE = "https://huggingface.co/Comfy-Org/Z-Image-Turbo"
FILES = {
    "diffusion_models/z_image_turbo_bf16.safetensors":"2407613050b809ffdff18a4ac99af83ea6b95443ecebdf80e064a79c825574a6",
    "text_encoders/qwen_3_4b.safetensors":"6c671498573ac2f7a5501502ccce8d2b08ea6ca2f661c458e708f36b36edfc5a",
    "vae/ae.safetensors":"afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38",
}
FLAGS = ("--disable-all-custom-nodes","--offline","--disable-metadata","--cache-none","--disable-smart-memory")
LIMIT = 16 << 20


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


@lru_cache(maxsize=12)
def _hash(path, identity):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def identity(path):
    st = plain(path).stat()
    ensure(path.is_file() and st.st_nlink == 1,"需要独立的常规文件")
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


def verify(path,expected):
    key = identity(path)
    ensure(_hash(path,key)==expected and identity(path)==key,"文件校验失败："+path.name)


def request(path, payload=None, *, png=False, timeout=8):
    ensure(BASE is not None, NO_ROOT)
    conn=HTTPConnection("127.0.0.1",PORT,timeout=timeout)
    try:
        body=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
        conn.request("POST" if body else "GET",path,body,{"Content-Type":"application/json"})
        res=conn.getresponse()
        ensure(res.status==200,f"ComfyUI 返回 HTTP {res.status}")
        size=res.getheader("Content-Length")
        raw=res.read(LIMIT+1)
        if path=="/free" and payload and not raw and size in (None,"0"):
            return {}
        ensure(0<len(raw)<=LIMIT and (size is None or size==str(len(raw))),"响应截断或过大")
        if png:
            ensure(res.getheader("Content-Type","").split(";")[0]=="image/png","回传格式非 PNG")
            return raw
        data=json.loads(raw)
        ensure(isinstance(data,dict) and not data.get("error"),"ComfyUI 回执无效")
        return data
    finally:
        conn.close()


def engine_version():
    system=request("/system_stats",timeout=3)["system"]
    args=system.get("argv") or []
    ensure("--base-directory" in args and all(flag in args for flag in FLAGS),
           "8188 服务不匹配，请使用 start-image.cmd")
    ensure(args.count("--base-directory")==1 and args.index("--base-directory")+1<len(args) and
           not any(a.split("=",1)[0] in ("--models-directory","--extra-model-paths-config",
                                         "--whitelist-custom-nodes","--enable-manager") for a in args),
           "独立引擎的模型路径或插件参数异常")
    ensure(Path(args[args.index("--base-directory")+1])==BASE,"ComfyUI 模型目录不匹配")
    version=system.get("comfyui_version")
    ensure(isinstance(version,str) and version,"无法核对 ComfyUI 版本")
    return version


def profile(verify_weights=True):
    version = engine_version()
    for name,sha in FILES.items():
        path=BASE/"models"/name
        if verify_weights:
            verify(path,sha)
        else:
            identity(path)
    pin=hashlib.sha256(json.dumps(FILES,sort_keys=True).encode()).hexdigest()
    return dict(name=NAME,digest=pin,files=FILES,source=SOURCE,license="Apache-2.0",
                engine="ComfyUI",version=version,workflow="z-turbo-v1")


def discover():
    if BASE is None:
        return [],NO_ROOT
    if not BASE.is_dir():
        return [],"首次使用请双击 start-image.cmd，独立安装 ComfyUI 与 Z-Image-Turbo。"
    try:
        return [profile(False)],""
    except ValueError as exc:
        return [],str(exc)[:140]
    except Exception:
        return [],"请双击 start-image.cmd，等待 ComfyUI 就绪后刷新设备。"


def idle():
    ensure(request("/prompt")["exec_info"]["queue_remaining"]==0,"ComfyUI 还有未完成的任务")


def graph(text,seed):
    def node(name,**fields):
        return dict(class_type=name,inputs=fields)
    model,encoder,vae=[Path(f).name for f in FILES]
    return {
        "1":node("UNETLoader",unet_name=model,weight_dtype="default"),
        "2":node("CLIPLoader",clip_name=encoder,type="lumina2",device="default"),
        "3":node("VAELoader",vae_name=vae),
        "4":node("CLIPTextEncode",clip=["2",0],text=text),
        "5":node("ConditioningZeroOut",conditioning=["4",0]),
        "6":node("EmptySD3LatentImage",width=1024,height=1024,batch_size=1),
        "7":node("ModelSamplingAuraFlow",model=["1",0],shift=3.0),
        "8":node("KSampler",model=["7",0],positive=["4",0],negative=["5",0],latent_image=["6",0],
                 seed=seed,steps=8,cfg=1.0,sampler_name="res_multistep",scheduler="simple",denoise=1.0),
        "9":node("VAEDecode",samples=["8",0],vae=["3",0]),
        "10":node("PreviewImage",images=["9",0]),
    }


def generate(spec,raw,record_id):
    from . import studio_xl
    if spec.get("model",{}).get("workflow")==studio_xl.WORKFLOW:
        flow=studio_xl.graph(spec,raw)
    else:
        flow=graph(raw.decode(),spec["seed"])
    reply=request("/prompt",dict(prompt=flow),timeout=30)
    uid=reply["prompt_id"]
    ensure(str(UUID(uid))==uid and not reply.get("node_errors"),"未取得有效图片任务编号")
    graph_sha256=hashlib.sha256(json.dumps(flow,sort_keys=True,ensure_ascii=False,
                                        separators=(",",":")).encode("utf-8")).hexdigest()
    record_id(uid,graph_sha256)
    deadline=time.monotonic()+600
    while time.monotonic()<deadline:
        item=request("/history/"+uid).get(uid)
        if item is None:
            time.sleep(1)
            continue
        prompt=item["prompt"]
        ensure(prompt[1]==uid and prompt[2]==flow,"图像任务或工作流不匹配")
        status=item["status"]
        if status.get("status_str")=="error" and status.get("completed") is False:
            raise EngineFailed("ComfyUI 报告生成失败，请查看图片窗口日志")
        ensure(status.get("completed") is True and status.get("status_str")=="success","图片状态未确认")
        image,=item["outputs"]["10"]["images"]
        name=image["filename"]
        ensure(image["type"]=="temp" and image["subfolder"]=="" and
               re.fullmatch(r"[A-Za-z0-9_-]{1,180}\.png",name),"未确认图片来源")
        return request("/view?"+urlencode(dict(filename=name,type="temp",subfolder="")),png=True)
    raise TimeoutError("图片请求超时，未重发")


class EngineFailed(ValueError):
    """The exact workflow has a terminal error in ComfyUI history."""
