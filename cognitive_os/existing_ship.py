"""Windows handoff entry. Select an existing instance before preparing any dependencies."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from check_instance import check_instance
from .ship import default_instance
from .vault_candidate import plain

ROOT = Path(__file__).resolve().parents[1]


def inspect_instance(directory):
    """No initialization, new directory, connection to an engine or account change."""
    directory = plain(Path(directory).absolute())
    if ROOT == directory or ROOT in directory.parents or directory in ROOT.parents:
        raise ValueError("程序和实例目录不能重叠。")
    config = plain(directory / "instance.toml")
    if not config.is_file() or config.stat().st_nlink != 1:
        raise ValueError("请选择原实例的独立 instance.toml。")
    check_instance(config)
    database = directory.with_name(directory.name+".ship-versions") / "selection.sqlite3"
    if not database.exists():
        return None
    with closing(sqlite3.connect(plain(database).as_uri()+"?mode=ro", uri=True, timeout=2)) as db:
        active, = db.execute("SELECT active FROM selection WHERE id=1").fetchone() or (None,)
        return active


def choose():
    from tkinter import Tk, filedialog, messagebox
    root = Tk()
    root.withdraw()
    try:
        default = default_instance()
        if (default/"instance.toml").is_file():
            answer = messagebox.askyesnocancel("已有实例", f"沿用此实例？\n{default}\n选择“否”可定位其他 instance.toml。")
            if answer is None:
                return None
            if answer:
                return default
        name = filedialog.askopenfilename(title="选择已有实例的 instance.toml", filetypes=[("Ship", "instance.toml")])
        if not name:
            return None
        if Path(name).name.lower() != "instance.toml":
            raise ValueError("请选择 instance.toml。")
        return Path(name).parent
    finally:
        root.destroy()


def prerequisites(mode):
    # No user-provided paths, credentials or switches go through cmd.
    assert mode in ("--check", "--prepare")
    return subprocess.run(["cmd.exe","/d","/c","start-remote-prerequisites.cmd",mode],cwd=ROOT).returncode


def confirm(title, text):
    from tkinter import messagebox
    return messagebox.askyesno(title, text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance",type=Path)
    parser.add_argument("--check",action="store_true",help="Inspect only, no installation or launch")
    parser.add_argument("--software-root",type=Path)
    parser.add_argument("--disk",action="append",type=Path,default=[])
    parser.add_argument("--remote-port",type=int,default=51191)
    args = parser.parse_args(argv)
    try:
        directory = args.instance or (default_instance() if args.check else choose())
        if directory is None:
            return 0
        directory = directory.absolute()
        if not 1 <= args.remote_port <= 65535:
            raise ValueError("端口需为 1 到 65535。")
        active = inspect_instance(directory)
        print("已核对原实例。",flush=True)
        note = "实例已有选定的签名版本，将沿用选定版本，解压新程序不会覆盖它。" if active else ""
        if note:
            print(note,flush=True)
        code = prerequisites("--check")
        if args.check:
            return code
        if code:
            source = "本地离线包" if (ROOT/"offline-wheels").is_dir() else "在线下载"
            if not confirm("准备远程依赖", f"认证组件来源为{source}。是否准备独立 Python 环境，并在缺少连接器时通过 WinGet 联网安装 cloudflared？\n不会自动建立公网路由。"):
                return 1
            if prerequisites("--prepare") or prerequisites("--check"):
                print("依赖尚未就绪。请核对上方提示，安装后如需更新 PATH 请重开窗口。")
                return 1
        if not confirm("启动已有工作台", f"{directory}\n{note}\n请先关闭旧工作台。启动将沿用原有的入口恢复和签名更新设置。\n确认启动？"):
            return 0
        if inspect_instance(directory) != active:
            raise ValueError("签名版本状态已变化，请重新核对。")
        runtime = Path(os.environ["LOCALAPPDATA"])/"CognitiveOS-Runtime"/"remote-v1"/"Scripts"/"python.exe"
        cmd = [str(runtime),"-m","cognitive_os.ship_update","--instance",str(directory),
               "--remote-port",str(args.remote_port)]
        if args.software_root:
            cmd.extend(["--software-root",str(args.software_root.absolute())])
        for drive in args.disk:
            cmd.extend(["--disk",str(drive.absolute())])
        return subprocess.run([*cmd,"launch"],cwd=ROOT).returncode
    except (OSError,ValueError,sqlite3.Error,ImportError,KeyError) as exc:
        print("无法核实实例或运行环境。请确认已选择原实例，使用带 Tk 的 Python 3.11 以上版本。",type(exc).__name__,file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
