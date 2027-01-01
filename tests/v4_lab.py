"""Local research workbench for approved synthetic examples only. No real engine."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
from threading import Thread

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu, dialogue, document_domain, inspection, installation
from cognitive_os.task_core.nodes import Principal
from cognitive_os.task_core.owner_session import OwnerSession
from cognitive_os.vault_candidate import plain
from init_instance import initialize

# Match the standard server shutdown check interval. Incoming requests wake the selector.
LAB_POLL_SECONDS = 0.5
ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = (cpu, installation, dialogue, document_domain)


def base_revision():
    revision = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT,
                                       text=True, timeout=10).strip()
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("需要明确的开发提交")
    return revision


def prepare(root, *, create, revision):
    root = root.absolute()
    if (root == ROOT or ROOT in root.parents or root in ROOT.parents
            or root.name.casefold() in ("data", "unverified") or root.resolve() != root):
        raise ValueError("请指定仓库外独立实验目录")
    plain(root.parent)
    marker = root / "V4-LAB"
    directory = root / "workspace"
    expected = ("isolated-v4-lab-v1 " + revision + "\n").encode("ascii")
    if create:
        root.mkdir(mode=0o700)
        core = Core(initialize(directory), "owner")
        for module in WORKFLOWS:
            core.workflow("owner", module.FLOW, module.PROJECT, module.GOAL)
        with marker.open("xb") as stream:
            stream.write(expected)
    if (not plain(marker).is_file() or marker.stat().st_nlink != 1 or marker.read_bytes() != expected):
        raise ValueError("实验实例或开发提交不匹配")
    config = plain(directory / "instance.toml")
    if not config.is_file() or config.stat().st_nlink != 1 or config.read_bytes() != b"schema_version = 1\n":
        raise ValueError("非空白实验配置")
    path = plain(directory / ".cognitive-os" / "tasks.sqlite3")
    if not all(module.enabled(path) for module in WORKFLOWS):
        raise ValueError("实验工作流不完整")
    with inspection.readonly(path) as db:
        if inspection.verify(db) != ("owner", 1):
            raise ValueError("实验权威不匹配")
    return directory


def document_offers(specs):
    """Only the operator sets exact, process-local sample digests."""
    allowed = {kind: set() for kind in document_domain.BINARY}
    for spec in specs:
        if type(spec) is not str or not re.fullmatch(r"(pdf|docx|xlsx)=[0-9a-f]{64}", spec):
            raise ValueError("请使用格式=小写 SHA-256 指定已核准样本")
        kind, sha = spec.split("=")
        if sha in allowed[kind]:
            raise ValueError("请勿重复指定同一份样本")
        allowed[kind].add(sha)
    for kind, hashes in allowed.items():
        if hashes and not document_domain._reader(kind).available():
            raise ValueError("缺少 " + kind.upper() + " 固定版解析依赖")
    return {kind: frozenset(hashes) for kind, hashes in allowed.items()}


@contextmanager
def serve(root, *, create, butler, documents=(), trusted_png=None, ocr_data=None, join_cjk=False):
    if (trusted_png is None) != (ocr_data is None) or join_cjk and trusted_png is None:
        raise ValueError("请同时提供 PNG、语言、参考转录摘要和固定语言包目录")
    offer = None
    if trusted_png is not None:
        from cognitive_os.task_core.png_text import Offer
        offer = Offer(*trusted_png, directory=ocr_data, join_cjk=join_cjk)
    offers = document_offers(documents)
    revision = base_revision()
    directory = prepare(root, create=create, revision=revision)
    with ship.workspaces(directory, directory.parent, remote_port=0, observe_performance=False) as workspace:
        http, url, remote, _ = workspace
        if remote is not None or http.server_address[0] != "127.0.0.1":
            raise PermissionError("需要纯本机工作台")
        app = http.remote_access.app
        app.trusted_png = offer
        for kind, hashes in offers.items():
            setattr(app, "trusted_" + kind + "_digests", hashes)
        with OwnerSession(app.path, revision=revision, principal=Principal("lab", "local")) as owner:
            if butler:
                app.owner_session = owner
            thread = Thread(target=http.serve_forever, args=(LAB_POLL_SECONDS,))
            thread.start()
            try:
                yield url
            finally:
                owner.stop()
                http.shutdown()
                thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--new", type=Path, help="create a new lab outside the checkout")
    group.add_argument("--reopen", type=Path, help="reopen this lab at the same base revision")
    parser.add_argument("--butler", action="store_true", help="offer manually selected local calculations")
    parser.add_argument("--trusted-document", action="append", default=[], metavar="TYPE=SHA256",
                        help="allow one approved synthetic pdf, docx or xlsx for this process only (repeatable)")
    parser.add_argument("--trusted-png", nargs=3, metavar=("PNG_SHA256", "LANG", "TRANSCRIPT_SHA256"),
                        help="one approved synthetic PNG and independent LF-separated line digest")
    parser.add_argument("--ocr-data", type=Path, help="absolute path to qualified public language data")
    parser.add_argument("--ocr-join-cjk", action="store_true",
                        help="compare a second CJK spacing candidate with the exact independent digest")
    args = parser.parse_args()
    try:
        with serve(args.new or args.reopen, create=args.new is not None, butler=args.butler,
                   documents=args.trusted_document, trusted_png=args.trusted_png, ocr_data=args.ocr_data,
                   join_cjk=args.ocr_join_cjk) as url:
            print("仅限获准合成资料。实例保留在磁盘。不要分享会话链接。", flush=True)
            print(url, flush=True)
            input("按回车退出，已派发计算可能继续至结束。")
    except (KeyboardInterrupt, EOFError):
        pass


if __name__ == "__main__":
    main()
