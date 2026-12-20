"""Cognitive OS practical Windows entry: one private instance, existing workspaces.

No installer, model download, deletion, migration or external service is implicit.
The caller selects the instance; the existing Studio and control-plane contracts
remain independent, and the Vault is still copy-only. Do not parallelize GPU jobs
across the two original execution lanes.
"""
from contextlib import closing, contextmanager
import argparse
import os
from pathlib import Path
import sqlite3
from threading import Thread
import webbrowser

from init_instance import initialize
from . import dashboard, studio_server
from .private_state import state_database
from .vault_candidate import plain


def default_instance():
    # Deliberately do not point at an old Studio or control-plane instance.
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CognitiveOS-Ship-v1"


def instance_config(directory):
    directory = Path(directory).absolute()
    if directory.exists() or directory.is_symlink():
        plain(directory)
        config = directory / "instance.toml"
        if not config.is_file():
            raise ValueError("现有目录不是有效的 Cognitive OS 实例；不会覆盖它。")
        plain(config)
    else:
        plain(directory.parent)
    return initialize(directory)


def stop_dashboard(server):
    with server.action_lock:
        server.worker.closing = True
        server.runtime.close()
        worker = server.worker.thread
    if worker is not None:
        worker.join()
    with server.action_lock:
        server.services.stop()


@contextmanager
def workspaces(directory, software_root=None, disks=()):
    config = instance_config(directory)
    lock = state_database(config, "studio-session.sqlite3")
    if lock.exists():
        plain(lock)
    with closing(sqlite3.connect(lock, timeout=0)) as lease:
        try:
            lease.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("此实例已有工作台在运行；请先退出旧工作台。") from exc
        app = studio_server.Studio(config)
        app.recover()
        with dashboard.make_server(config, software_root, disks, port=0,
                                   vault_research_copy=True) as control:
            studio, url = studio_server.server(app, companion_port=control.server_port)
            # Graceful closure waits for HTTP operations before stopping the owned engine.
            studio.daemon_threads = False
            control.daemon_threads = False
            thread = Thread(target=control.serve_forever, name="cognitive-control-plane")
            thread.start()
            try:
                with studio:
                    yield studio, url, control, config
            finally:
                if thread.is_alive():
                    control.shutdown()
                thread.join()
                stop_dashboard(control)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", type=Path, default=default_instance(),
                        help="新或现有的私人实例目录（不是程序目录）")
    parser.add_argument("--software-root", type=Path,
                        help="已有 Software/Resources 的共同上级，可省略")
    parser.add_argument("--disk", action="append", type=Path, default=[])
    parser.add_argument("--no-browser", action="store_true")
    args=parser.parse_args(argv)
    root=args.software_root
    checkout=Path(__file__).resolve().parents[1]
    if root is None and checkout.parent.name.casefold()=="projects":
        root=checkout.parent.parent
    try:
        with workspaces(args.instance, root, args.disk) as (studio, url, control, config):
            print("Cognitive OS — 已启动私人实例：", config.parent, flush=True)
            print("工作台（会话地址勿分享）：", url, flush=True)
            print("资料与对话控制台：", f"http://127.0.0.1:{control.server_port}/", flush=True)
            print("等待正在执行的任务和归档结束后，再按 Ctrl+C 关闭。", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                studio.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"启动失败：{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
