"""Cognitive OS practical Windows entry: one private instance, existing workspaces.

No installer, model download, deletion, migration or external service is implicit.
The caller selects the instance; the existing Studio and control-plane contracts
remain independent, and the Vault is still copy-only. Do not parallelize GPU jobs
across the two original execution lanes.
"""
from contextlib import closing, contextmanager
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
from threading import Event, Thread
import sys
import time
import webbrowser
from urllib.parse import urlsplit

from init_instance import initialize
from . import dashboard, studio_server
from .remote_access import RemoteAccess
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
def workspaces(directory, software_root=None, disks=(), remote_port=51191):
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
            try:app.remote_access = RemoteAccess(config, app, remote_port,control=control)
            except BaseException:studio.server_close();raise
            # Graceful closure waits for HTTP operations before stopping the owned engine.
            studio.remote_access = app.remote_access
            studio.daemon_threads = False
            control.daemon_threads = False
            thread = Thread(target=control.serve_forever, name="cognitive-control-plane")
            thread.start()
            try:
                with studio:
                    yield studio, url, control, config
            finally:
                app.remote_access.stop()
                if thread.is_alive():
                    control.shutdown()
                thread.join()
                stop_dashboard(control)
                # Asset intake uses the original background thread. Do not
                # terminate it during a managed version restart.
                while app.assets.status().get("state")=="busy":time.sleep(.1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", type=Path, default=default_instance(),
                        help="新或现有的私人实例目录（不是程序目录）")
    parser.add_argument("--software-root", type=Path,
                        help="已有 Software/Resources 的共同上级，可省略")
    parser.add_argument("--disk", action="append", type=Path, default=[])
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--health-probe", action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--managed-child", action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--remote-port", type=int, default=51191,
                        help="独立远程认证入口的本机 Tunnel 目标端口（默认关闭）")
    args=parser.parse_args(argv)
    root=args.software_root
    checkout=Path(__file__).resolve().parents[1]
    if root is None and checkout.parent.name.casefold()=="projects":
        root=checkout.parent.parent
    image_root=root
    if args.managed_child and not image_root and os.environ.get('COGNITIVE_SHIP_IMAGE_ROOT'):
        image_root=Path(os.environ['COGNITIVE_SHIP_IMAGE_ROOT'])
    if image_root:
        from . import studio_comfy
        studio_comfy.ROOT=image_root.absolute()
        studio_comfy.BASE=studio_comfy.ROOT/'Resources/ComfyUI-Studio'
    try:
        if not 1 <= args.remote_port <= 65535:
            raise ValueError("远程端口无效")
        if args.health_probe:
            # Only an integrated candidate needs the optional plugin. Run its
            # disposable check before opening the Ship instance or listeners.
            try:
                (checkout / "mini_center").lstat()
            except FileNotFoundError:
                pass
            else:
                from .host_check import diagnose
                if diagnose()["state"] != "verified":
                    return 1
        with workspaces(args.instance, root, args.disk, args.remote_port) as (studio, url, control, config):
            if args.health_probe:
                # Only the approved updater's disposable instance is supplied.
                addr=urlsplit(url)
                thread=Thread(target=studio.serve_forever);thread.start()
                try:
                    conn=HTTPConnection(addr.hostname,addr.port,timeout=5)
                    try:
                        conn.request("POST","/api",json.dumps({"action":"snapshot","args":{}}),
                                     {"Origin":"http://"+addr.netloc,"X-Session":addr.fragment,"Content-Type":"application/json"})
                        response=conn.getresponse();data=json.loads(response.read())
                        if response.status!=200 or data.get("companion_port")!=control.server_port:
                            raise ValueError("Ship health probe failed")
                    finally:conn.close()
                    conn=HTTPConnection("127.0.0.1",control.server_port,timeout=5)
                    try:
                        conn.request("GET","/vault");response=conn.getresponse();response.read()
                        if response.status!=200:raise ValueError("Vault health probe failed")
                    finally:conn.close()
                finally:studio.shutdown();thread.join()
                print("SHIP_HEALTH_OK",flush=True)
                return 0
            print("Cognitive OS — 已启动私人实例：", config.parent, flush=True)
            print("工作台（会话地址勿分享）：", url, flush=True)
            print("资料与对话控制台：", f"http://127.0.0.1:{control.server_port}/", flush=True)
            print("等待正在执行的任务和归档结束后，再按 Ctrl+C 关闭。", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            restart=Event()
            if args.managed_child:
                remote=studio.remote_access
                if remote.releases.status()['trial']:
                    from .remote_tunnel import verify_trial_transport
                    verify_trial_transport(remote)
                # Only the stable, local supervisor's private stdin pipe can
                # trigger a graceful restart. No HTTP command or OS shell.
                def managed_stop():
                    command=sys.stdin.readline().strip()
                    if command in ("UPDATE","STOP"):
                        if command=="UPDATE":restart.set()
                        studio.shutdown()
                Thread(target=managed_stop,daemon=True,name="ship-managed-stop").start()
                print("SHIP_MANAGED_READY",flush=True)
            try:
                studio.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"启动失败：{exc}\n")
    return 75 if args.managed_child and restart.is_set() else 0


if __name__ == "__main__":
    raise SystemExit(main())
