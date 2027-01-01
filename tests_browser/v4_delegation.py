"""Owner-only task output and explicit clearance, isolated synthetic text."""
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import document_domain as docs, inspection
from tests.test_v4_dialogue import lab


def main():
    with lab() as env, sync_playwright() as pw:
        env.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 780})
            page.set_default_timeout(8000)
            page.goto(env.url)
            panel = page.locator("#documentPanel")

            def click(name):
                panel.get_by_role("button", name=name, exact=True).click()

            sample = "仅代办文本 <em>本机</em>"
            panel.get_by_label("来源代号").fill("once")
            panel.get_by_label("保留方式").select_option("pure_delegation")
            panel.get_by_label("选择文件").set_input_files(
                dict(name="sample.txt", mimeType="text/plain", buffer=sample.encode()))
            for name in ("登记资料", "授权本机解析", "执行解析", "预览解析结果"):
                click(name)
            panel.get_by_label("独立核对条数").fill("1")
            click("确认代办结果")
            panel.get_by_text("核对或清除代办内容").click()
            click("查看本次代办结果")
            expect(panel).to_contain_text(sample)
            expect(panel.locator("em")).to_have_count(0)
            click("收起代办结果")
            expect(panel).not_to_contain_text(sample)
            panel.get_by_label("检索已验收资料").fill("仅代办文本")
            click("检索原文")
            expect(panel.locator("#citationResults")).to_contain_text("没有匹配")
            consent = panel.get_by_label("确认仅清除本次代办内容")
            click("清除代办内容")
            expect(page.locator("#connection")).to_contain_text("请先确认")
            consent.check()
            page.once("dialog", lambda dialog: dialog.dismiss())
            click("清除代办内容")
            expect(consent).not_to_be_checked()
            item, = docs.list_documents(env.core.path)
            unlink = Path.unlink

            def interrupt(path):
                if path.name == item["attempt"]:
                    raise OSError("fixture interruption")
                unlink(path)

            consent.check()
            page.once("dialog", lambda dialog: dialog.accept())
            with patch.object(Path, "unlink", interrupt):
                click("清除代办内容")
                expect(page.locator("#connection")).to_contain_text("资料操作未确认")
            assert inspection.unresolved(env.core.path)
            page.reload()
            panel.get_by_text("继续代办清场").click()
            expect(consent).not_to_be_checked()
            expect(panel.get_by_role("button", name="查看本次代办结果")).to_have_count(0)
            consent.check()
            page.once("dialog", lambda dialog: dialog.accept())
            click("清除代办内容")
            expect(panel).to_contain_text("纯代办已清场")
            page.reload()
            expect(panel).to_contain_text("未生成学习记录")
            assert not inspection.unresolved(env.core.path)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
