"""Use the actual file chooser and owner HTTP interface on disposable data."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "library")
        core = Core(config, "owner")
        core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        http, url, _, _ = stack.enter_context(ship.workspaces(config.parent, root, remote_port=0,
                                                              observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(7000)
            page.goto(url)
            page.get_by_role("button", name="资料与引用", exact=True).click()
            panel = page.locator("#documentPanel")
            expect(panel).to_be_focused()

            def click(name):
                panel.get_by_role("button", name=name, exact=True).click()

            original = '\ufeff标题\r\n\r\n<em>公开样本</em>\r\n'.encode()
            path = root / "never-share-name.md"
            path.write_bytes(original)
            panel.get_by_label("来源代号").fill("fixture")
            panel.get_by_label("保留方式").select_option("temporary_study")
            panel.get_by_label("选择文件").set_input_files(path)
            with page.expect_request(lambda r: r.method == "POST" and '"submit"' in r.post_data) as req:
                click("登记资料")
            assert path.name not in req.value.post_data
            assert json.loads(req.value.post_data)["args"]["text"].encode() == original
            click("授权本机解析")
            click("执行解析")
            click("预览解析结果")
            expect(panel).to_contain_text("行 3 · <em>公开样本</em>")
            assert not panel.locator("em").count()
            count = panel.get_by_label("独立核对条数")
            count.fill("1")
            click("确认收录")
            expect(page.locator("#connection")).to_contain_text("资料操作未确认")
            count.fill("2")
            click("确认收录")
            panel.locator("[data-doc-state=accepted]").wait_for()
            page.reload()
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            click("核对原件")
            expect(panel.locator("#citationResults")).to_contain_text(digest(original))
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 860})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            panel.get_by_label("保留的抽象经验").fill("先核对原件")
            panel.get_by_label("确认移除本次原件和解析全文").check()
            click("清场并保留摘要")
            expect(panel).to_contain_text("已清场")
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            expect(panel).to_contain_text("没有匹配的已验收资料")
            assert path.read_bytes() == original
        finally:
            browser.close()
    print("V4_DOCUMENTS_BROWSER_OK")


if __name__ == "__main__":
    main()
