"""Compare historical replies with the engine disconnected."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        answer(env, MODEL)
        answer(env, OTHER, prompt="其他问题")
        answer(env, OTHER)
        env.app.dialogue_engine = None
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 800})
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            panel.get_by_text("同题对照 · 已采纳回复", exact=True).click()
            box = panel.locator("details").filter(has_text="同题对照")
            expect(box.get_by_label("对照原轮次").locator("option")).to_have_count(2)
            expect(box.get_by_label("对照另一模型").locator("option")).to_have_count(1)
            box.get_by_role("button", name="核对两份回执").click()
            expect(box).to_contain_text("回复文字不同")
            expect(box).to_contain_text("另一份回执 同一问题")
            expect(box.get_by_text("模型回执", exact=False)).to_have_count(2)
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            box.get_by_label("对照原轮次").select_option(index=1)
            expect(box.get_by_text("回复文字不同", exact=False)).to_have_count(0)
            assert len(env.calls) == 3
        finally:
            browser.close()
    print("V4_COMPARE_BROWSER_OK")


if __name__ == "__main__":
    main()
