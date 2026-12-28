"""Explicit local-only demo. No persistent Studio instance or device diagnostics."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import webbrowser

from cognitive_os.studio import Studio
from cognitive_os.studio_server import server
from init_instance import initialize
from . import attach, TARGETS


@contextmanager
def demo(targets):
    if not targets or len(set(targets)) != len(targets) or not set(targets) <= TARGETS.keys():
        raise ValueError("请明确选择不重复的平台")
    with tempfile.TemporaryDirectory() as tmp:
        config = initialize(Path(tmp) / "demo")
        app = Studio(config)
        app._mini_demo = True
        project = app.project("临时小程序示例")
        desk = attach(app, config)
        try:
            for target in targets:
                desk.packs.change("install", target)
                desk.allow(project, target, 300)
            yield app
        finally:
            for target in targets:
                desk.revoke(project, target)


def main():
    parser = argparse.ArgumentParser(description="仅限本机的临时 Studio 小程序示例")
    parser.add_argument("targets", nargs="+", choices=tuple(TARGETS))
    args = parser.parse_args()
    print("临时项目 · 预约示例 · 仅下载原生源码，不含账号或实际预约")
    print("每端一次，5 分钟有效。仅开放本机临时页面，其他工作室操作关闭。")
    print("、".join({"wechat":"微信", "douyin":"抖音"}[t] for t in args.targets))
    if input("输入 YES 打开，其他输入退出 > ") != "YES":
        return
    with demo(args.targets) as app:
        http, url = server(app)
        with http:
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                if not webbrowser.open(url):
                    print("无法打开浏览器，已取消。")
                    return
                input("按回车撤销剩余邀请并退出。已下载的副本由你保留。")
            finally:
                http.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
