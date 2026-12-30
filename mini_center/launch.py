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
def demo(targets, template="booking", color="jade"):
    if not targets or len(set(targets)) != len(targets) or not set(targets) <= TARGETS.keys():
        raise ValueError("请明确选择不重复的平台")
    with tempfile.TemporaryDirectory() as tmp:
        config = initialize(Path(tmp) / "demo")
        app = Studio(config)
        app._mini_demo = True
        project = app.project("临时小程序示例")
        desk = attach(app, config)
        try:
            revision = 0
            if (template, color) != ("booking", "jade"):
                revision = desk.save(project, 0, template, color)[0]
            for target in targets:
                desk.packs.change("install", target)
                desk.allow(project, target, 300, expected=revision)
            yield app
        finally:
            for target in targets:
                desk.revoke(project, target)


def main():
    parser = argparse.ArgumentParser(description="仅限本机的临时 Studio 小程序示例")
    parser.add_argument("targets", nargs="+", choices=tuple(TARGETS))
    parser.add_argument("--template", choices=("booking", "catalog"), default="booking")
    parser.add_argument("--color", choices=("jade", "blue"), default="jade")
    args = parser.parse_args()
    from .templates import TEMPLATES
    print("临时项目", TEMPLATES[args.template], "青绿" if args.color == "jade" else "蓝色",
          "· 仅下载原生源码，无真实交易")
    print("每端一次，5 分钟有效。仅开放本机临时页面，其他工作室操作关闭。")
    print("、".join({"wechat":"微信", "douyin":"抖音"}[t] for t in args.targets))
    if input("输入 YES 打开，其他输入退出 > ") != "YES":
        return
    with demo(args.targets, args.template, args.color) as app:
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
