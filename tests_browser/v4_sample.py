"""Build a deliberate first training set from independently inspected local originals."""
import json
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
        env.accept("unseen", "IR zebra")
        env.accept("holdout", "IR ranking today")
        env.post(operation="goal_create", content="检查 IR zebra", exit_rule="核对后停止",
                 confirmed=True, reason="样本歧义")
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
                panel.get_by_text("手选原件建立标注组或另测", exact=True).click()
                selector.select_option(index=1)
                expect(save).not_to_be_visible()
                for text in ("ranking query", "ranking today", "zebra"):
                    panel.get_by_label("检索已验收资料").fill(text)
                    panel.get_by_role("button", name="检索原文", exact=True).click()
                    results.get_by_role("button", name="核对原件").click()
                    results.get_by_role("button", name="暂选为相关").click()
                    if text == "ranking query":
                        panel.get_by_role("button", name="另测暂选原件").click()
                        expect(panel).to_contain_text("另测未完成")
                        panel.get_by_role("button", name="清空暂选样本").click()
                panel.get_by_role("button", name="另测暂选原件").click()
                expect(panel).to_contain_text("另测 2 份。未保存评估标注")
                expect(panel).to_contain_text("草稿建议判定")
                compare = panel.get_by_role("button", name="与上一版标注同批对比")
                expect(compare).to_have_count(0)
                panel.get_by_text("另测汇总与复核", exact=True).click()
                page.once("dialog", lambda d: d.accept())
                with page.expect_download() as saved:
                    panel.get_by_role("button", name="下载另测汇总").click()
                data = saved.value.path().read_bytes()
                report = json.loads(data)
                assert report["evaluated"] == 2 and "cases" not in report and b"zebra" not in data
                picker = panel.get_by_label("选择本机另测汇总")
                for body, expected in ((data, "副本与本次重算一致"), (data+b" ", "副本不一致")):
                    picker.set_input_files(dict(name="report.json", mimeType="application/json", buffer=body))
                    panel.get_by_role("button", name="重算并核对汇总").click()
                    expect(panel).to_contain_text(expected)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                panel.get_by_role("button", name="返回标注 holdout").click()
                expect(panel.get_by_role("button", name="移除暂选 holdout")).to_be_focused()
                panel.get_by_role("button", name="清空暂选样本").click()
                expect(panel).not_to_contain_text("另测 2 份")
                expect(panel).to_contain_text("已长期保存 4 条标注")
                panel.get_by_label("含别名的草稿片段").fill("IR ranking new")
                panel.get_by_role("button", name="核对草稿用词").click()
                expect(panel).to_contain_text("可考虑写出全称")
                panel.get_by_text("按目标找待复核样本", exact=True).click()
                panel.get_by_label("复核目标").select_option(index=1)
                focus = panel.get_by_label("目标中的原词")
                focus.fill("IR")
                suggest = panel.get_by_role("button", name="建议下一条")
                suggest.click()
                expect(panel).to_contain_text("改用更具体的目标原词")
                focus.fill("zebra")
                suggest.click()
                expect(panel).to_contain_text("一种方法不确定 · unseen")
                panel.get_by_role("button", name="核对推荐样本原件").click()
                panel.get_by_label("我的相关性判断").select_option("no")
                panel.get_by_label("补标理由", exact=True).fill("未见上下文另作判断")
                panel.get_by_label("已核对原件，同意长期追加这一条标注").check()
                panel.get_by_role("button", name="追加到已存标注").click()
                expect(panel).to_contain_text("已长期保存 5 条标注")
                expect(panel).to_contain_text("上次补标所用目标仍有效")
                page.reload()
                panel.get_by_text("手选原件建立标注组或另测", exact=True).click()
                selector.select_option(index=1)
                panel.get_by_label("检索已验收资料").fill("ranking today")
                panel.get_by_role("button", name="检索原文", exact=True).click()
                results.get_by_role("button", name="核对原件").click()
                results.get_by_role("button", name="暂选为相关").click()
                panel.get_by_role("button", name="另测暂选原件").click()
                page.once("dialog", lambda dialog: dialog.dismiss())
                compare.click()
                expect(panel).not_to_contain_text("上一版用")
                page.once("dialog", lambda dialog: dialog.accept())
                compare.click()
                expect(panel).to_contain_text("上一版用 4 条标注")
                expect(panel).to_contain_text("当前版用 5 条标注")
                expect(panel).to_contain_text("同批 1 份中，转为正确 0 份，不再正确 0 份")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                panel.get_by_role("button", name="清空暂选样本").click()
                expect(panel).not_to_contain_text("上一版用")
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_SAMPLE_BROWSER_OK")


if __name__ == "__main__":
    main()
