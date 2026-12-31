"""Owner-initiated Windows setup. Fixed sources, no shell commands from the browser."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

from . import studio_comfy as comfy
from .services import port_open
from .vault_candidate import plain

VERSION = "v0.48.0"
REPO = "Comfy-Org/ComfyUI"
ASSET = "ComfyUI_windows_portable_nvidia.7z"
ARCHIVE = f"https://github.com/{REPO}/releases/download/{VERSION}/{ASSET}"
HOME = comfy.ROOT / "Software" / ("ComfyUI-Studio-"+VERSION) if comfy.ROOT is not None else None
ENGINE = HOME / "ComfyUI_windows_portable" if HOME is not None else None
CACHE = comfy.BASE / "downloads" if comfy.BASE is not None else None


def require_layout():
    comfy.ensure(comfy.ROOT is not None and comfy.BASE is not None and HOME is not None
                 and ENGINE is not None and CACHE is not None, comfy.NO_ROOT)


def release():
    req=Request(f"https://api.github.com/repos/{REPO}/releases/tags/{VERSION}",
                headers={"User-Agent":"CognitiveOS-Local-Setup"})
    with urlopen(req,timeout=25) as reply:
        data=json.loads(reply.read(2<<20))
    comfy.ensure(data["tag_name"]==VERSION and not data["draft"] and not data["prerelease"],"发行版本不符")
    asset,=[a for a in data["assets"] if a["name"]==ASSET]
    sha=asset.get("digest") or ""
    comfy.ensure(re.fullmatch("sha256:[0-9a-f]{64}",sha) and asset["browser_download_url"]==ARCHIVE,
                 "官方发行包缺少有效摘要或地址不符")
    return sha[7:],asset["size"]


def mkdir(path):
    if path==comfy.ROOT or path.exists():
        comfy.ensure(plain(path).is_dir(),"目录不可用")
    else:
        comfy.ensure(comfy.ROOT in path.parents,"超出安装目录")
        mkdir(path.parent)
        path.mkdir()
        plain(path)


def fetch(url,target,sha):
    mkdir(target.parent)
    if target.exists():
        comfy.verify(target,sha)
        return
    partial=target.with_name(target.name+".part")
    if partial.exists():
        comfy.identity(partial)
    else:
        partial.touch(exist_ok=False)
    print("下载并校验",target.name,flush=True)
    try:
        comfy.verify(partial,sha)
    except ValueError:
        curl=Path(os.environ["SystemRoot"])/"System32/curl.exe"
        subprocess.run([str(curl),"-q","--fail","--location","--proto","=https","--proto-redir","=https",
                        "--connect-timeout","25","--retry","3","--continue-at","-","--output",str(partial),url],
                       check=True)
        try:
            comfy.verify(partial,sha)
        except ValueError:
            raise ValueError(f"{partial.name} 校验未通过，请移走这个临时文件后重试") from None
    # Windows rename refuses an existing destination.
    comfy.ensure(not target.exists(),"目标已存在，未覆盖")
    partial.rename(target)


def install(local_only=False):
    require_layout()
    missing=[name for name in comfy.FILES if not (comfy.BASE/"models"/name).is_file()]
    if local_only:
        missing=[]
    need_engine=not HOME.exists()
    if not (missing or need_engine):
        return
    if local_only:
        print("只安装独立 ComfyUI",VERSION,"不下载模型。目标",HOME)
        print("发行包",ARCHIVE)
    else:
        print("独立图片环境 · ComfyUI",VERSION,"NVIDIA · Z-Image-Turbo BF16")
        print("目标",HOME,comfy.BASE,sep="\n")
        print("三个模型文件合计约 20.7 GB。首次安装另需下载并解压引擎，需预留约 50 GiB。")
        print("来源",ARCHIVE,comfy.SOURCE,sep="\n")
        print("模型仓库许可 Apache-2.0。将启动本机服务，未确认前不下载。")
    if input("确认安装并启动？输入 Y 回车，其他键取消：").strip().lower()!="y":
        raise SystemExit(0)
    if need_engine:
        sha,size=release()
        print("发行包大小 %.2f GB · SHA-256 %s"%(size/1e9,sha))
        archive=CACHE/(VERSION+"-"+ASSET)
        fetch(ARCHIVE,archive,sha)
        mkdir(HOME.parent)
        seven=Path(os.environ["ProgramFiles"])/"7-Zip/7z.exe"
        tar=Path(os.environ["SystemRoot"])/"System32/tar.exe"
        with tempfile.TemporaryDirectory(dir=HOME.parent) as stage:
            args=[str(seven),"x",str(archive),"-o"+stage] if seven.is_file() else [
                str(tar),"-xf",str(archive),"-C",stage]
            print("正在解压引擎…",flush=True)
            if subprocess.run(args).returncode:
                raise ValueError("解压失败。请安装官方 7-Zip 后重试，将复用已校验的压缩包。")
            candidate=Path(stage)/ENGINE.name
            for file in ("python_embeded/python.exe","ComfyUI/main.py"):
                comfy.ensure(plain(candidate/file).is_file(),"未找到独立引擎入口")
            Path(stage).rename(HOME)
    for name in missing:
        fetch(comfy.SOURCE+"/resolve/main/split_files/"+name,comfy.BASE/"models"/name,comfy.FILES[name])


def main():
    require_layout()
    comfy.ensure(os.name=="nt" and Path(__file__).resolve().parent.parent.parent.name.casefold()=="projects",
                 "请在 Windows 的 Projects 下运行本程序")
    if port_open(comfy.PORT):
        print("8188 已在使用，不重复启动。请在工作台刷新设备。")
        return
    local_only = "--local-models" in sys.argv
    install(local_only)
    mkdir(comfy.BASE)
    plain(ENGINE/"python_embeded/python.exe")
    plain(ENGINE/"ComfyUI/main.py")
    if not local_only:
        print("核对模型文件，请稍候…",flush=True)
        for name,sha in comfy.FILES.items():
            comfy.verify(comfy.BASE/"models"/name,sha)
    print("请保持此窗口打开。出现 127.0.0.1:8188 后在工作台刷新设备。",flush=True)
    subprocess.run([str(ENGINE/"python_embeded/python.exe"),"-s","ComfyUI/main.py",
                    "--listen","127.0.0.1","--port",str(comfy.PORT),"--base-directory",str(comfy.BASE),
                    "--disable-auto-launch",*comfy.FLAGS],cwd=ENGINE,check=True)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,subprocess.CalledProcessError) as error:
        print("图片环境未就绪：",error,file=sys.stderr)
        raise SystemExit(1)
