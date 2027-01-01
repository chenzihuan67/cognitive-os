"""Explicit one-turn transfer across simultaneously permitted loopback models."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        root = answer(env, MODEL, prompt="历史问题")
        child = answer(env, MODEL, prompt="只复核这一轮", parent=root["task"])
        accepted = env.post("history")["turns"][-1]
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 820})
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            row = panel.locator('[data-dialogue-task="' + child["task"] + '"]')
            row.get_by_text("换模型沿用这轮问答").click()
            copy = row.get_by_role("button", name="复制问答到空白草稿")
            target = panel.get_by_label("选择许可模型")
            editor = panel.get_by_label("对话内容")
            target.select_option(MODEL)
            copy.press("Enter")
            expect(page.locator("#connection")).to_contain_text("请手选其他许可模型")
            target.select_option(OTHER)
            editor.fill("原草稿")
            copy.click()
            expect(editor).to_have_value("原草稿")
            editor.fill("")
            copy.press("Enter")
            expect(editor).to_be_focused()
            text = editor.input_value()
            assert child["artifact_digest"] in text and root["artifact_digest"] not in text
            assert "原问题\n只复核这一轮\n已采纳回复\n" + accepted["reply"] in text
            assert text.endswith("新问题\n")
            assert len(env.calls) == len(env.post("history")["turns"]) == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            editor.fill(text + "独立复核")
            panel.get_by_role("button", name="登记对话轮次").click()
            panel.get_by_role("button", name="核对本轮上下文").click()
            expect(panel.locator("[data-dialogue-preview]:visible")).to_contain_text("1 条消息")
            assert len(env.calls) == 2
            panel.get_by_role("button", name="确认授权轮次").click()
            panel.get_by_role("button", name="执行本轮").click()
            panel.get_by_role("button", name="确认采纳回复").click()
            panel.locator('[data-dialogue-state="review"]').wait_for(state="detached")
            last = env.post("history")["turns"][-1]
            assert last["model"] == OTHER and last["parent_task"] is None
            assert last["state"] == "accepted" and last["thread_id"] != accepted["thread_id"]
            assert len(env.calls) == 3
            assert env.calls[-1]["messages"] == [dict(role="user", content=text + "独立复核")]
        finally:
            browser.close()
    print("V4_TRANSFER_BROWSER_OK")


if __name__ == "__main__":
    main()
