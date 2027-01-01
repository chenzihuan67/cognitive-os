"""Two manual turns against a synthetic peer, then offline revocation and detached reopen."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_local_model import LocalInventory
from tests.v4_lab import serve
from tests.v4_local_model import chat, parse


def main():
    lab = LocalInventory()
    try:
        lab.setUp()
        review = lab.approved()
        options = parse([*lab.common, "chat", *review, "none"])
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            panel = page.locator("#dialoguePanel")
            with chat(options) as (url, token):
                page.goto(url)
                select = panel.get_by_label("选择许可模型")
                expect(select.locator("option").first).to_be_disabled()
                select.select_option(lab.fake.model)
                for index, prompt in enumerate(("合成首轮", "合成追问"), 1):
                    if index == 2:
                        panel.get_by_role("button", name="引用追问").click()
                        panel.locator("#dialoguePromptInput:focus").wait_for()
                    panel.get_by_label("对话内容").fill(prompt)
                    for label in ("登记对话轮次", "确认授权轮次", "执行本轮", "确认采纳回复"):
                        panel.get_by_role("button", name=label, exact=True).click()
                    expect(panel.locator("[data-dialogue-state=accepted]")).to_have_count(index)
                assert lab.fake.state.chat_models == [lab.fake.model]*2
                requests = list(lab.fake.state.requests)
                decision = lab.call("revoke", *review, token)["decision"]
                page.reload()
                expect(panel).to_contain_text("当前无已许可模型")
                expect(panel.get_by_role("button", name="引用追问")).to_have_count(0)
            with serve(lab.lab, create=False, butler=False) as reopened:
                page.goto(reopened)
                expect(panel).to_contain_text("synthetic reply")
                expect(panel).to_contain_text("当前无已许可模型")
                assert lab.fake.state.requests == requests
            resumed = parse([*lab.common, "chat", *review, decision])
            with chat(resumed) as (url, _):
                page.goto(url)
                expect(panel.get_by_role("button", name="引用追问")).to_have_count(0)
                second = panel.locator('[data-dialogue-state=accepted] > p:text-is("合成追问")').locator("..")
                second.get_by_text("换许可后沿用这轮问答").click()
                copy = second.get_by_role("button", name="复制问答到空白草稿")
                copy.click()
                expect(page.locator("#connection")).to_contain_text("请先手选目标模型")
                panel.get_by_label("选择许可模型").select_option(lab.fake.model)
                editor = panel.get_by_label("对话内容")
                editor.fill("已有输入")
                copy.click()
                expect(editor).to_have_value("已有输入")
                editor.fill("")
                before = list(lab.fake.state.requests)
                copy.click()
                expect(editor).to_be_focused()
                text = editor.input_value()
                assert "合成追问" in text and "synthetic reply" in text and "合成首轮" not in text
                assert text.endswith("新问题\n") and lab.fake.state.requests == before
                editor.fill(text + "换许可后提问")
                panel.get_by_role("button", name="登记对话轮次", exact=True).click()
                panel.get_by_role("button", name="核对本轮上下文").click()
                preview = panel.locator("[data-dialogue-preview]:visible")
                expect(preview).to_contain_text("1 条消息")
                expect(preview).to_contain_text("换许可后提问")
                assert lab.fake.state.requests == before
            browser.close()
    finally:
        lab.doCleanups()
    print("V4_LOCAL_MODEL_BROWSER_OK")


if __name__ == "__main__":
    main()
