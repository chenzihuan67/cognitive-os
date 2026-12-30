"""Windows handoff entry. Select an existing instance before preparing any dependencies."""
import argparse
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import NamedTuple

from check_instance import check_instance
from .ship import default_instance
from .ship_handoff import ExistingStore, Selection, read_selection, selection_reader
from .ship_update import selection_records
from .private_state import UnfinishedCopy, require_live_access
from .vault_candidate import plain

ROOT = Path(__file__).resolve().parents[1]


class SelectionUnavailable(ValueError):
    pass


class EntryState(NamedTuple):
    selection: Selection | None
    active_record: str = "not_selected"
    previous_record: str = "not_selected"

    def notice(self):
        state = self.selection
        lines = []
        if state and state.active:
            lines.append("已有版本选择记录。")
            if self.active_record != "qualified":
                lines.append("未确认所选版本的合格登记。")
            if state.previous and self.previous_record != "qualified":
                lines.append("上一版的合格登记未确认，不能据此判断可回退。")
        else:
            lines.append("没有选定更新版本。")
        if state and state.trial:
            lines.append("上次试运行尚未确认，启动时可能回退。")
        if state and (state.pending or (state.legacy and not state.trial)):
            lines.append("有待处理的更新，管理程序会按原设置核对。")
        lines.append("本次检查未验签，也未确认当前运行版本。实际启动版本由原管理程序核验后确定。")
        return "\n".join(lines)


def _entry_state(directory):
    """No initialization, new directory, connection to an engine or account change."""
    directory = plain(Path(directory).absolute())
    if ROOT == directory or ROOT in directory.parents or directory in ROOT.parents:
        raise ValueError("程序和实例目录不能重叠。")
    require_live_access(directory.resolve())
    config = plain(directory / "instance.toml")
    if not config.is_file() or config.stat().st_nlink != 1:
        raise ValueError("请选择原实例的独立 instance.toml。")
    check_instance(config)
    # Only an absent versions directory means no ledger yet. A partial
    # layout must not be reinitialized as a new, unselected workspace.
    try:
        directory.with_name(directory.name + ".ship-versions").lstat()
    except FileNotFoundError:
        return EntryState(None)
    try:
        with selection_reader(ExistingStore(directory)) as db:
            state = read_selection(db, allow_legacy=True)
            records = selection_records(db, state.active, state.previous)
            return EntryState(state, records["active"]["state"], records["previous"]["state"])
    except (OSError, ValueError, sqlite3.Error, RecursionError) as exc:
        raise SelectionUnavailable from exc


def inspect_instance(directory):
    state = _entry_state(directory).selection
    return state.active if state else None


def _recheck(directory, expected):
    if _entry_state(directory) != expected:
        raise SelectionUnavailable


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
        state = _entry_state(directory)
        note = state.notice()
        print(note, flush=True)
        # A failed trial must still reach the supervisor's recovery path.
        # An ordinary restart requires the exact registration before setup.
        if (state.selection and state.selection.active and not state.selection.trial
                and state.active_record != "qualified"):
            print("已停止检查。请保留原实例和版本目录，核对所选版本的登记。", file=sys.stderr)
            return 1
        code = prerequisites("--check")
        _recheck(directory, state)
        if args.check:
            return code
        if code:
            source = "本地离线包" if (ROOT/"offline-wheels").is_dir() else "在线下载"
            if not confirm("准备远程依赖", f"认证组件来源为{source}。是否准备独立 Python 环境，并在缺少连接器时通过 WinGet 联网安装 cloudflared？\n不会自动建立公网路由。"):
                return 1
            _recheck(directory, state)
            if prerequisites("--prepare") or prerequisites("--check"):
                print("依赖尚未就绪。请核对上方提示，安装后如需更新 PATH 请重开窗口。")
                return 1
            _recheck(directory, state)
        if not confirm("启动已有工作台", f"{directory}\n{note}\n请先关闭旧工作台。启动将沿用原有的入口恢复和签名更新设置。\n确认启动？"):
            return 0
        _recheck(directory, state)
        runtime = Path(os.environ["LOCALAPPDATA"])/"CognitiveOS-Runtime"/"remote-v1"/"Scripts"/"python.exe"
        cmd = [str(runtime),"-m","cognitive_os.ship_update","--instance",str(directory),
               "--remote-port",str(args.remote_port)]
        if args.software_root:
            cmd.extend(["--software-root",str(args.software_root.absolute())])
        for drive in args.disk:
            cmd.extend(["--disk",str(drive.absolute())])
        return subprocess.run([*cmd,"launch"],cwd=ROOT).returncode
    except SelectionUnavailable:
        print("无法核实原版本记录，或记录已变化。请保留原实例和版本目录，核对后再启动。", file=sys.stderr)
        return 1
    except UnfinishedCopy as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError,ValueError,sqlite3.Error,ImportError,KeyError) as exc:
        print("无法核实实例或运行环境。请确认已选择原实例，使用带 Tk 的 Python 3.11 以上版本。",type(exc).__name__,file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
