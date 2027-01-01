"""Offline, versioned writing from a single synthetic accepted turn."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import lab, answer, enable_pair, MODEL


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        answer(env, MODEL)
        env.app.dialogue_engine = None
        env.regrant()
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 850})
            page.set_default_timeout(8000)
            page.goto(env.url)
            row = page.locator("[data-dialogue-state=accepted]")

            def click(label, confirm=False):
                if confirm:
                    page.once("dialog", lambda dialog: dialog.accept())
                row.get_by_role("button", name=label, exact=True).click()

            click("打开文字成果")
            editor = row.get_by_label("成果正文")
            expect(editor).to_have_value("回执 同一问题")
            text = "核对清单\n<em>纯文本</em>"
            editor.fill(text)
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 1 版")
            editor.fill("修订版")
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 2 版")
            page.reload()
            click("打开文字成果")
            expect(editor).to_have_value("修订版")
            click("撤回第 2 版", True)
            expect(row).to_contain_text("第 2 版 · 本人编辑 · 已撤回")
            expect(row.get_by_role("button", name="下载第 2 版正文")).to_have_count(0)
            click("读取第 1 版")
            expect(editor).to_have_value(text)
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 3 版")
            with page.expect_download() as download:
                click("下载第 3 版正文")
            assert download.value.path().read_bytes() == text.encode()
            assert download.value.suggested_filename.endswith("-v3.txt")
            assert not row.locator("em").count() and len(env.calls) == 1
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        finally:
            browser.close()
    print("V4_WRITING_BROWSER_OK")


if __name__ == "__main__":
    main()
