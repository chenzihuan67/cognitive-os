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
import subprocess
from threading import Event, Thread
import sys
import time
import webbrowser
from urllib.parse import urlsplit

from init_instance import initialize
from . import studio_server
from .private_state import require_live_access, state_database
from .vault_candidate import plain


def _probe_timeout(stage):
    # Keep the historical nonzero exit for older supervisors. Never relay
    # exception text, process arguments or partial output from a child.
    print("SHIP_HEALTH_TIMEOUT_" + stage, flush=True)
    return 1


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
    require_live_access(directory.resolve())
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


def _managed_slot(store, checkout):
    """Freeze the responding child's slot identity, not the mutable selection."""
    from .ship_update import SHA
    release = os.environ.get("COGNITIVE_SHIP_RELEASE", "")
    if SHA.fullmatch(release) and checkout == store.slot(release) / "code":
        return release
    return None


def _feed_start(release):
    """Report only this managed launch. No inference from automatic permission."""
    record = os.environ.pop("COGNITIVE_SHIP_FEED_START", "")
    if release and record:
        try:
            parent = os.getppid()
        except OSError:
            return "unconfirmed"
        for mode in ("requested", "not_requested", "pinned"):
            if parent > 0 and record == f"{parent}:{release}:{mode}":
                return mode
    return "unconfirmed"


def _entry_start(record, release, feed):
    """Compare declarations at launch. Never use this to allow a switch."""
    from .ship_update import entry_contract
    if record and release and feed in ("requested", "not_requested", "pinned"):
        try:
            parent = os.getppid()
        except OSError:
            return "unconfirmed"
        if parent > 0 and record == f"{parent}:{release}:{feed}:{entry_contract()}":
            return "matching_v1"
    return "unconfirmed"


@contextmanager
def workspaces(directory, software_root=None, disks=(), remote_port=51191, *, observe_performance=True,
               require_core=False):
    config = instance_config(directory)
    lock = state_database(config, "studio-session.sqlite3")
    if lock.exists():
        plain(lock)
    with closing(sqlite3.connect(lock, timeout=0)) as lease:
        try:
            lease.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("此实例已有工作台在运行；请先退出旧工作台。") from exc
        from .task_core.inspection import existing
        from .task_core.workspace import CoreWorkspace, LocalOwner
        path = existing(config)
        if path is not None:
            app = CoreWorkspace(path)
            app.snapshot()  # Refuse damaged authority before opening any socket.
            app.remote_access = LocalOwner(app)
            studio, url = studio_server.server(app)
            studio.remote_access = app.remote_access
            studio.daemon_threads = False
            with studio:
                yield studio, url, None, config
            return
        if require_core:
            raise ValueError("未找到统一内核账本，未启动旧工作台。")
        # The unified owner view never starts the legacy control or remote servers.
        from . import dashboard
        from .remote_access import RemoteAccess
        app = studio_server.Studio(config)
        app.recover()
        with dashboard.make_server(config, software_root, disks, port=0,
                                   vault_research_copy=True) as control:
            control.runtime.studio_busy = app.gpu_busy
            studio, url = studio_server.server(app, companion_port=control.server_port)
            # Same-tab return from the local tools, without sharing the Studio token.
            control.studio_origin = f"http://127.0.0.1:{studio.server_port}/"
            try:app.remote_access = RemoteAccess(config, app, remote_port,control=control)
            except BaseException:studio.server_close();raise
            # Graceful closure waits for HTTP operations before stopping the owned engine.
            studio.remote_access = app.remote_access
            # Never probe devices for the updater's disposable health test.
            if observe_performance:
                from .performance import initialize as start_performance
                app.performance = start_performance(config)
            studio.daemon_threads = False
            control.daemon_threads = False
            thread = Thread(target=control.serve_forever, name="cognitive-control-plane")
            thread.start()
            try:
                with studio:
                    yield studio, url, control, config
            finally:
                app.remote_access.stop()
                if getattr(app,"performance",None) is not None:
                    app.performance.stop()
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
    entry_record = os.environ.pop("COGNITIVE_SHIP_ENTRY_START", "")
    root=args.software_root
    checkout=Path(__file__).resolve().parents[1]
    if root is None and checkout.parent.name.casefold()=="projects":
        root=checkout.parent.parent
    from . import studio_comfy
    if root is not None:
        studio_comfy.configure_root(root.absolute())
    elif args.managed_child and os.environ.get('COGNITIVE_SHIP_IMAGE_ROOT'):
        # Older supervisors compute parent.parent even for a shallow checkout.
        # Do not infer an installation at a drive or share root from that hint.
        hint=Path(os.environ['COGNITIVE_SHIP_IMAGE_ROOT']).absolute()
        studio_comfy.configure_root(hint if hint != hint.parent else None)
    else:
        studio_comfy.configure_root(studio_comfy.default_root(checkout))
    try:
        if not 1 <= args.remote_port <= 65535:
            raise ValueError("远程端口无效")
        if args.health_probe:
            # Do not borrow a working entry from the stable supervisor. An
            # incomplete integrated tree must fail before opening listeners.
            from .host_check import _check_delivery, diagnose, legacy_controls_ready, studio_web_ready
            if not studio_web_ready(checkout):
                return 1
            # Normally imported only on a confirmed install. Verify the local
            # binding, but don't contact a registry, GPU or Ollama in a probe.
            from .studio_install import fresh_install
            if not callable(fresh_install):
                return 1
            delivery = _check_delivery(checkout)["state"]
            if delivery == "windows_python_313_required":
                print("SHIP_WINDOWS_PYTHON_313_REQUIRED", flush=True)
                return 3
            # Keep the integrated Windows runtime hold ahead of any worker
            # import probe. Standalone and older kits may not check workers.
            if delivery == "timeout":
                return _probe_timeout("DELIVERY")
            if delivery not in ("verified", "not_installed"):
                return 1
            try:
                if not legacy_controls_ready(checkout, propagate_timeout=True):
                    return 1
            except subprocess.TimeoutExpired:
                return _probe_timeout("CONTROLS")
            try:
                (checkout / "mini_center").lstat()
            except FileNotFoundError:
                pass
            else:
                state = diagnose()["state"]
                if state == "timeout":
                    return _probe_timeout("HOST")
                if state != "verified":
                    return 1
        with workspaces(args.instance, root, args.disk, args.remote_port,
                        observe_performance=not args.health_probe) as (studio, url, control, config):
            if control is None and (args.health_probe or args.managed_child):
                raise ValueError("隔离任务视图不参与正式版本验收或受管启动")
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
                except TimeoutError:
                    return _probe_timeout("LOOPBACK")
                finally:studio.shutdown();thread.join()
                print("SHIP_HEALTH_OK",flush=True)
                return 0
            print("Cognitive OS — 已启动私人实例：", config.parent, flush=True)
            print("工作台（会话地址勿分享）：", url, flush=True)
            if control is None:
                print("隔离实例，仅供本机核对任务状态。", flush=True)
            else:
                print("设备与兼容工具（通常从工作台打开）：", f"http://127.0.0.1:{control.server_port}/", flush=True)
            print("等待正在执行的任务和归档结束后，再按 Ctrl+C 关闭。", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            restart=Event()
            if args.managed_child:
                remote=studio.remote_access
                remote.responding_release = _managed_slot(remote.releases, checkout)
                remote.feed_at_launch = _feed_start(remote.responding_release)
                remote.entry_checks_at_launch = _entry_start(entry_record, remote.responding_release,
                                                             remote.feed_at_launch)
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
