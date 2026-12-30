"""Linux pseudo-terminal and intercepted Studio page. No listener or device calls."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import pty
import select
import tempfile
from unittest.mock import patch

from cognitive_os.studio_server import _local_dispatch
from . import workspace
from .templates import bundle


def main():
    from playwright.sync_api import sync_playwright, expect

    base = "https://studio.invalid"
    folder = Path(__file__).resolve().parents[1] / "cognitive_os"
    errors, downloads = [], []

    def intercept(route):
        req = route.request
        for uri, name in (("/", "studio.html"), ("/studio.js", "studio.js"), ("/studio.css", "studio.css")):
            if req.url == base + uri and req.method == "GET":
                return route.fulfill(path=folder / name)
        if req.url == base + "/api" and req.method == "POST":
            msg = req.post_data_json
            if msg["action"] in ("snapshot", "diagnostics", "miniExport"):
                try:
                    result = _local_dispatch(desk.app, msg["action"], msg["args"])
                except ValueError:
                    return route.fulfill(status=400, json={"error": "邀请已失效"})
                body = json.dumps(result)
                if handle in body or str(root) in body:
                    errors.append("unexpected local data")
                return route.fulfill(body=body, content_type="application/json")
        errors.append("unexpected request")
        route.abort()

    def prompt(line):
        os.write(slave, line.encode())
        value = os.read(slave, 128)
        if not value:
            raise EOFError
        return value.decode().rstrip("\r\n")

    def enter(*answers):
        for answer in (*answers, None):
            text = b""
            while not text.endswith(b" > "):
                assert select.select([master], [], [], 4)[0], "missing terminal prompt"
                text += os.read(master, 8192)
            if answer is not None:
                os.write(master, (answer+"\n").encode())

    with tempfile.TemporaryDirectory() as root, sync_playwright() as driver:
        with patch("tempfile.tempdir", root):
            handle = workspace.create()
            with workspace.reopen(handle) as (desk, slots):
                desk.save(slots[0], 0, "catalog", "blue")
            with workspace.reopen(handle) as (desk, slots), ThreadPoolExecutor(1) as thread:
                browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
                master, slave = pty.openpty()
                try:
                    page = browser.new_page(service_workers="block", viewport={"width": 320, "height": 700})
                    page.set_default_timeout(4000)
                    page.route("**/*", intercept)
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("download", lambda d: downloads.append(d))
                    page.goto(base + "/#offline")
                    card = page.locator("#miniCenter")
                    expect(card).to_contain_text("暂无下载")
                    worker = thread.submit(workspace.run, desk, slots, prompt,
                                           lambda msg: os.write(slave, (msg+"\n").encode()))
                    enter("1", "A", "1", "ALLOW")
                    card.get_by_text("刷新本机选择").click()
                    expect(card).to_contain_text("合成项目 1")
                    expect(card).to_contain_text("商品目录 · 蓝色 · v1")
                    os.write(master, b"\n")
                    enter("2", "A", "2", "ALLOW")
                    card.get_by_text("下载微信工程").click()
                    expect(card).to_contain_text("合成项目 2")
                    expect(card).to_contain_text("预约 · 青绿 · v0")
                    assert not downloads
                    with page.expect_download() as pending:
                        card.get_by_text("下载抖音工程").click()
                    assert pending.value.path().read_bytes() == bundle("douyin")
                    os.write(master, b"\n\n")
                    worker.result(timeout=4)
                    card.get_by_text("刷新本机选择").click()
                    expect(card).not_to_contain_text("合成项目 2")
                    assert len(downloads) == 1 and not errors and not desk.pending, errors
                    print("Reopened synthetic workspace: slot switch, stale refusal, single delivery and exit passed")
                finally:
                    os.close(master)
                    os.close(slave)
                    browser.close()


if __name__ == "__main__":
    main()
