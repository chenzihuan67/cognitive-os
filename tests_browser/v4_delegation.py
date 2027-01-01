"""Owner-only task output and explicit clearance, isolated synthetic text."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import Request, digest, document_domain as docs, inspection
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
            panel.get_by_label("保留方式", exact=True).select_option("pure_delegation")
            panel.get_by_label("选择文件").set_input_files(
                dict(name="sample.txt", mimeType="text/plain", buffer="\n".join([sample]+[f"marker{i}" for i in range(1,42)]).encode()))
            for name in ("登记资料", "授权本机解析", "执行解析", "预览解析结果"):
                click(name)
            count = panel.get_by_label("独立核对条数")
            count.fill("42")
            expect(panel).not_to_contain_text("marker41")
            panel.get_by_role("button", name="末页解析预览").press("Enter")
            expect(panel.get_by_text("解析预览 · 第 3/3 页")).to_be_focused()
            expect(panel).to_contain_text("行 42 · marker41")
            panel.get_by_label("在本次解析预览中查找").fill("仅代办文本")
            expect(panel).to_contain_text(sample)
            expect(count).to_have_value("42")
            click("确认代办结果")
            panel.get_by_text("核对或清除代办内容").click()
            click("查看本次代办结果")
            expect(panel).to_contain_text(sample)
            expect(panel.locator("em")).to_have_count(0)
            click("下一页代办结果")
            expect(panel).to_contain_text("行 21 · marker20")
            field = panel.get_by_label("在本次代办结果中查找")
            field.fill("MARKER41")
            expect(panel).to_contain_text("此结果中没有匹配文字")
            field.fill("marker41")
            expect(panel).to_contain_text("行 42 · marker41")
            click("收起代办结果")
            expect(field).to_have_count(0)
            expect(panel).not_to_contain_text("marker41")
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
            click("查看本次代办结果")
            expect(panel).to_contain_text(sample)
            with patch.object(Path, "unlink", interrupt):
                click("清除代办内容")
                expect(page.locator("#connection")).to_contain_text("资料操作未确认")
            expect(field).to_have_count(0)
            expect(panel).not_to_contain_text(sample)
            expect(consent).not_to_be_checked()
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
            panel.get_by_label("来源代号").fill("declined")
            panel.get_by_label("保留方式", exact=True).select_option("temporary_study")
            panel.get_by_label("选择文件").set_input_files(
                dict(name="declined.txt", mimeType="text/plain", buffer=b"not-to-learn"))
            for name in ("登记资料", "授权本机解析", "执行解析", "预览解析结果", "拒绝结果"):
                click(name)
            expect(panel).to_contain_text("本人已拒收")
            page.once("dialog", lambda d: d.dismiss())
            click("清除拒收内容")
            page.once("dialog", lambda d: d.accept())
            click("清除拒收内容")
            expect(panel).to_contain_text("拒收内容已清场")
            page.reload()
            expect(panel).to_contain_text("拒收内容已清场")
            expect(panel).not_to_contain_text("查找已清场的学习经验")
            # Simulate old shared input addressing, before per-request isolation.
            raw = json.dumps(dict(kind="txt", retention="pure_delegation", source_label="shared",
                                  version="v1", text="shared-original"), sort_keys=True, separators=(",", ":")).encode()
            ref = digest(raw)
            docs._store(env.core.path, docs._obj_path(env.core.path, "inputs", ref), raw)
            for key in ("1", "2"):
                task = env.core.submit("owner", "doc_"+key*32, Request(
                    docs.FLOW, docs.CAPABILITY, ref, ref, env.until))
            page.reload()
            old = panel.locator(f'[data-document="{task}"]')
            for action in ("授权本机解析", "执行解析", "预览解析结果"):
                old.get_by_role("button", name=action).click()
            old.get_by_label("独立核对条数").fill("1")
            old.get_by_role("button", name="确认代办结果").click()
            expect(old).to_contain_text("共 2 个任务引用同一份原件")
            old.get_by_text("核对共享原件的代办结果").click()
            old.get_by_role("button", name="查看本次代办结果").click()
            expect(old).to_contain_text("shared-original")
            expect(old.get_by_role("button", name="清除代办内容")).to_have_count(0)
            # The older temporary-study format could also share its input.
            raw = raw.replace(b"pure_delegation", b"temporary_study")
            ref = digest(raw)
            docs._store(env.core.path, docs._obj_path(env.core.path, "inputs", ref), raw)
            for key in ("3", "4"):
                task = env.core.submit("owner", "doc_"+key*32, Request(
                    docs.FLOW, docs.CAPABILITY, ref, ref, env.until))
            page.reload()
            old = panel.locator(f'[data-document="{task}"]')
            for action in ("授权本机解析", "执行解析", "预览解析结果"):
                old.get_by_role("button", name=action).click()
            old.get_by_label("独立核对条数").fill("1")
            old.get_by_role("button", name="确认收录").click()
            expect(old).to_contain_text("共 2 个任务引用同一份临时原件")
            expect(old.get_by_role("button", name="清场并保留摘要")).to_have_count(0)
            assert not inspection.unresolved(env.core.path)
            for i in range(11):
                docs.submit(env.core, f"{1000+i:032x}", kind="txt", content_bytes=b"not-listed",
                            retention="pure_delegation", deadline=env.until, source_label=f"sample_{i}")
            page.reload()
            library = panel.locator("#documentIndex")
            library.locator("summary").first.click()
            library.get_by_label("代号、版本或任务编号").fill("sample_")
            expect(library).to_contain_text("匹配资料 11 项 · 第 1/2 页")
            library.get_by_role("button", name="下一页资料").press("Enter")
            expect(library).to_contain_text("第 2/2 页")
            expect(library).to_contain_text("sample_0")
            expect(library).not_to_contain_text("not-listed")
            library.get_by_role("button", name="上一页资料").click()
            expect(library).to_contain_text("sample_10")
            library.get_by_label("筛选收录进度").select_option("cleared")
            expect(library).to_contain_text("匹配资料 0 项")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
