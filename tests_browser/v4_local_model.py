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
                lab.call("revoke", *review, token)
                page.reload()
                expect(panel).to_contain_text("当前无已许可模型")
                expect(panel.get_by_role("button", name="引用追问")).to_have_count(0)
            with serve(lab.lab, create=False, butler=False) as reopened:
                page.goto(reopened)
                expect(panel).to_contain_text("synthetic reply")
                expect(panel).to_contain_text("当前无已许可模型")
                assert lab.fake.state.requests == requests
            browser.close()
    finally:
        lab.doCleanups()
    print("V4_LOCAL_MODEL_BROWSER_OK")


if __name__ == "__main__":
    main()
