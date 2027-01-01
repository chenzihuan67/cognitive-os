"""Check nested method selection and version-bound original review on a narrow viewport."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_retrieval import Retrieval
from tests.test_task_writes import OwnerFixture


def check_switch(browser):
    env = Retrieval()
    try:
        env.setUp()
        note = env.post(**env.args)
        ref = dict(id=note["id"], expected=note["entry_digest"])
        texts = ["map car parts", "map longbeta car", "cart longbeta bat", "cards cart lamp",
                 "longalpha cards lark", "parts cat car", "longalpha longbeta bat", "car longbeta parts"]
        truth = {env.accept(f"example{i}", "IR "+text): i < 4 for i, text in enumerate(texts)}
        sample = env.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant=truth[h["task"]]) for h in sample["additional"]]
        env.post(operation="start_sample", labels=labels, confirmed=True, reason="核对", **ref)
        OwnerFixture.start(env)
        page = browser.new_page(viewport={"width": 320, "height": 830})
        page.goto(env.origin + "#" + env.key)
        panel = page.locator("#documentPanel")
        panel.get_by_text("检验选择方法的表现", exact=True).press("Enter")
        panel.get_by_role("button", name="逐份留出并重新选法").press("Enter")
        expect(panel).to_contain_text("按全部标注选双字。逐份留出后，有 1 轮改变选法")
        jump = panel.get_by_role("button", name="为何改变选法")
        expect(jump).to_have_count(1)
        title = jump.inner_text().split("为何")[0].removeprefix("查看")
        jump.press("Enter")
        fold = panel.locator("summary:focus")
        expect(fold).to_contain_text(title + " · 不确定")
        expect(fold.locator("..")).to_contain_text("双字结果为正确，完整词串结果为不确定")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.close()
    finally:
        env.doCleanups()


def main():
    env = Retrieval()
    try:
        env.setUp()
        note = env.filled_note()
        ref = dict(id=note["id"], expected=note["entry_digest"])
        for i, prefix in enumerate(("cat", "dog")):
            for word in ("longalpha", "longbeta", "longgamma"):
                env.accept(prefix+word, "IR " + prefix + " " + word + "s"*i)
        sample = env.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="cat" in h["text"]) for h in sample["additional"]]
        saved = env.post(operation="start_sample", labels=labels, confirmed=True, reason="核对", **ref)
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                check_switch(browser)
                context = browser.new_context(viewport={"width": 320, "height": 830})
                page = context.new_page()
                page.goto(env.origin + "#" + env.key)
                panel = page.locator("#documentPanel")
                panel.get_by_text("检验选择方法的表现", exact=True).press("Enter")
                run = panel.get_by_role("button", name="逐份留出并重新选法")
                run.press("Enter")
                expect(panel).to_contain_text("共 6 轮")
                expect(panel).to_contain_text("固定完整词串 · 正确 6")
                expect(panel).to_contain_text("按全部标注选完整词串。逐份留出后，有 0 轮改变选法")
                expect(panel.get_by_role("button", name="为何改变选法")).to_have_count(0)
                panel.get_by_text("误中或漏掉的代价更高时，选法会变吗？", exact=True).press("Enter")
                expect(panel).to_contain_text("按同一代价计算留出结果")
                expect(panel).to_contain_text("误中计双倍")
                expect(panel).to_contain_text("漏掉计双倍")
                panel.locator("summary").filter(has_text="第 1 条 ·").press("Enter")
                expect(panel).to_contain_text("其余 5 份逐份留出")
                expect(panel).to_contain_text("本轮结果为")
                check = panel.get_by_role("button", name="核对本轮留出原件")
                check.press("Enter")
                first = sample["additional"][0]["text"]
                expect(panel.locator("div:focus")).to_contain_text(first)
                why = panel.get_by_text("哪些标注影响了本轮判断？", exact=True).first
                buttons = why.locator("..").locator("button")
                expect(buttons).to_have_count(0)
                why.press("Enter")
                group = "相关" if labels[0]["relevant"] else "误中"
                matches = [i for i in range(1, 6) if labels[i]["relevant"] == labels[0]["relevant"]]
                assert len(matches) == 2
                for pos in matches:
                    peer = panel.get_by_role("button", name=f"核对{group}组第 {pos+1} 条 · 1/3", exact=True)
                    peer.press("Enter")
                    expect(panel.locator("div:focus")).to_contain_text(sample["additional"][pos]["text"])
                    expect(panel.locator("div:focus")).not_to_contain_text(first)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                toggle = panel.locator("summary").filter(has_text="第 1 条 ·")
                toggle.press("Enter")
                expect(buttons).to_have_count(0)
                expect(why.locator("../..")).not_to_contain_text(sample["additional"][pos]["text"])
                toggle.press("Enter")
                why.press("Enter")
                assert env.post(operation="list")["notes"][0]["entry_digest"] == saved["entry_digest"]
                other = page.context.new_page()
                other.goto(env.origin + "#" + env.key)
                second = other.locator("#documentPanel")
                second.get_by_text("单独停用这组标注", exact=True).press("Enter")
                expect(second).to_contain_text("无法在本记录重新标注")
                second.get_by_label("停用标注理由").fill("停止复用")
                second.get_by_label("确认停用全部 6 条标注").check()
                second.get_by_role("button", name="停用已存标注").press("Enter")
                expect(second).to_contain_text("修订历史 · 当前第 34 版")
                expect(second).not_to_contain_text("已长期保存 6 条标注")
                other.close()
                peer.press("Enter")
                expect(panel.locator("div:focus")).to_contain_text("标注或原件未核对")
                expect(panel.locator("div:focus")).not_to_contain_text(sample["additional"][pos]["text"])
                expect(panel.locator("div:focus")).not_to_contain_text(first)
                run.press("Enter")
                expect(panel).to_contain_text("无法复算")
                expect(panel).not_to_contain_text("共 6 轮")
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_NESTED_SELECTION_OK")


if __name__ == "__main__":
    main()
