"""Reload and restore text only, including delayed replies."""
import os
from playwright.sync_api import expect, sync_playwright

from tests.test_v4_dialogue import lab


def main():
    with lab() as env, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 800})
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            prompt = panel.get_by_label("对话内容")

            def click(name):
                panel.get_by_role("button", name=name, exact=True).click()

            sample = "  未登记的样本\n\n    缩进\n"
            prompt.fill(sample)
            click("暂存文字到本机会话")
            panel.get_by_text("本机会话已暂存", exact=False).wait_for()
            page.reload()
            expect(prompt).to_have_value("")
            prompt.fill("保留")
            click("恢复文字为新对话")
            expect(prompt).to_have_value("保留")
            prompt.fill("")

            def delay(route):
                assert route.request.post_data_json["action"] == "dialogueDraft"
                response = route.fetch()
                prompt.fill("恢复时新输入")
                route.fulfill(response=response)

            page.route("**/api", delay, times=1)
            click("恢复文字为新对话")
            expect(panel.get_by_role("button", name="恢复文字为新对话")).to_be_enabled()
            expect(prompt).to_have_value("恢复时新输入")
            prompt.fill("")
            click("恢复文字为新对话")
            expect(prompt).to_have_value(sample)
            assert not page.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('未登记的样本')")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.once("dialog", lambda dialog: dialog.accept())
            click("清除暂存文字")
            panel.get_by_role("button", name="暂存文字到本机会话").wait_for()
            expect(prompt).to_have_value(sample)
            page.reload()
            expect(prompt).to_have_value("")
            assert not panel.get_by_role("button", name="恢复文字为新对话").count()
            assert not env.calls and not env.post("history")["turns"]
        finally:
            browser.close()
    print("V4_DRAFTS_BROWSER_OK")


if __name__ == "__main__":
    main()
