"""Real file input and download, no persistent user instance."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize
from cognitive_os.butler.file_fixture import create_fixture


def run(kind):
    pdf = kind == "pdf"
    sheet = kind == "xlsx"
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "lab")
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
            page = browser.new_page(viewport={"width": 320, "height": 820})
            page.goto(url)
            panel = page.locator("#documentPanel")

            def click(label):
                panel.get_by_role("button", name=label, exact=True).click()

            vault, _, _ = create_fixture(root)
            vault.close()
            source = root / ("source/invoice.pdf" if pdf else "source/inventory.xlsx" if sheet else "source/memo.docx")
            app = http.remote_access.app
            picker = panel.get_by_label("选择文件")
            assert "." + kind not in picker.get_attribute("accept")
            setattr(app, "trusted_" + kind + "_digests", frozenset([digest(source.read_bytes())]))
            page.reload()
            expect(panel).to_contain_text("宿主已核准的文本 PDF" if pdf else "宿主已核准的 " + kind.upper())
            picker.set_input_files(source)
            panel.get_by_label("来源代号").fill("public_sample")
            panel.get_by_label("保留方式").select_option("pure_delegation")
            click("登记资料")
            expect(page.locator("#connection")).to_contain_text(kind.upper() + " 仅支持长期存储")
            panel.get_by_label("保留方式").select_option("long_term")
            for label in ("登记资料", "授权本机解析", "执行解析", "预览解析结果"):
                click(label)
            expect(panel).to_contain_text("第 2 页 · PDF invoice total is 73." if pdf else
                                          "工作表 Inventory · 行 2" if sheet else "正文块 2 · 表格行 1")
            panel.get_by_label("独立核对条数").fill("3" if sheet else "2")
            click("确认收录")
            panel.locator("[data-doc-state=accepted]").wait_for()
            setattr(app, "trusted_" + kind + "_digests", frozenset())
            page.reload()
            panel.get_by_label("检索已验收资料").fill("73" if pdf else "ALMOND" if sheet else "WILLOW")
            click("检索原文")
            click("核对原件")
            expect(panel.locator("#citationResults")).to_contain_text(digest(source.read_bytes()))
            if sheet:
                panel.get_by_text("按列精确查值", exact=True).click()
                for field, value in (("工作表全名", "Inventory"), ("查找列名", "item"),
                                     ("查找值", "ALMOND"), ("返回列名", "count")):
                    panel.get_by_label(field, exact=True).fill(value)
                click("查询单元格")
                expect(panel).to_contain_text("原值 29")
                expect(panel).to_contain_text("工作表 Inventory · 行 2 · 第 2 列")
            with page.expect_download() as download:
                click("下载已收录原件")
            assert download.value.path().read_bytes() == source.read_bytes()
            assert download.value.suggested_filename.endswith("." + kind)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
    print("V4_" + kind.upper() + "_TEXT_BROWSER_OK")


def main():
    run("pdf")
    run("docx")
    run("xlsx")


if __name__ == "__main__":
    main()
