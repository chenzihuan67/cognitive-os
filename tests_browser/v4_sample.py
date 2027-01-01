"""Build a deliberate first training set from independently inspected local originals."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_retrieval import Retrieval
from tests.test_task_writes import OwnerFixture


def main():
    env = Retrieval()
    try:
        env.setUp()
        env.post(**env.args)
        env.accept("many", "\n".join("IR extra " + str(i) for i in range(21)), units=21)
        contexts = ("ranking query", "ranking index", "红外信号", "红外光谱")
        for i, text in enumerate(contexts):
            env.accept(f"sample{i}", "IR " + text)
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 840})
                page.goto(env.origin + "#" + env.key)
                panel = page.locator("#documentPanel")
                results = panel.locator("#citationResults")
                selector = panel.get_by_label("手选样本对应的解释")
                for i, text in enumerate(contexts):
                    panel.get_by_label("检索已验收资料").fill(text)
                    panel.get_by_role("button", name="检索原文", exact=True).click()
                    results.get_by_role("button", name="核对原件").click()
                    choose = results.get_by_role("button", name="暂选为相关" if i < 2 else "暂选为误中")
                    if not i:
                        choose.press("Enter")
                        expect(selector).to_be_focused()
                        selector.select_option(index=1)
                    choose.click()
                    expect(selector).to_be_disabled()
                expect(panel).to_contain_text("暂选相关 2 份 · 误中 2 份")
                choose.click()
                expect(results).to_contain_text("原件已选")
                consent = panel.get_by_label("确认长期保存手选判断及来源引用")
                consent.check()
                panel.get_by_role("button", name="移除暂选 sample3").click()
                expect(consent).not_to_be_checked()
                expect(results).not_to_contain_text("原件已选")
                choose.click()
                save = panel.get_by_role("button", name="保存手选标注组")
                save.click()
                expect(panel).to_contain_text("请核对两类各至少两份")
                panel.get_by_label("手选样本理由").fill("选择两个词义的独立例子")
                consent.check()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                save.click()
                expect(panel).to_contain_text("已长期保存 4 条标注")
                page.reload()
                expect(selector).to_have_count(0)
                panel.get_by_label("含别名的草稿片段").fill("IR ranking new")
                panel.get_by_role("button", name="核对草稿用词").click()
                expect(panel).to_contain_text("可考虑写出全称")
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_SAMPLE_BROWSER_OK")


if __name__ == "__main__":
    main()
