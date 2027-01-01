"""Compare two explicit immutable source files, including byte differences invisible in extracted units."""
import os
from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import document_domain as docs
from tests.test_task_writes import OwnerFixture
from tests.test_v4_retrieval import Retrieval


def main():
    env = Retrieval()
    try:
        env.setUp()
        text = "🌱甲\r\n尾"
        env.accept("first", text, units=2)
        env.accept("duplicate", text, units=2)
        env.accept("linefeed", text.replace("\r", ""), units=2)
        changed = env.accept("changed", "🌱<em>" + "a"*520 + "\r\n尾", units=2)
        env.accept("temporary", "private", mode="temporary_study")
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 850})
                page.goto(env.origin + "#" + env.key)
                library = page.locator("#documentIndex")
                library.locator("summary").first.click()
                phrase = library.get_by_label("代号、版本或任务编号")
                choose = library.get_by_role("button", name="设为对照基准")
                compare = library.get_by_role("button", name="与基准核对原件")
                phrase.fill("temporary")
                expect(choose).to_have_count(0)
                phrase.fill("first")
                choose.press("Enter")
                phrase.fill("duplicate")
                compare.click()
                expect(library).to_contain_text("两份原件字节相同")
                phrase.fill("linefeed")
                expect(library).not_to_contain_text("两份原件字节相同")
                compare.click()
                expect(library).to_contain_text("第 3 个 Unicode 码点")
                expect(library).to_contain_text('"\\r"')
                expect(library).to_contain_text("对照差异范围 0")
                phrase.fill("changed")
                compare.click()
                expect(library).to_contain_text("第 2 个 Unicode 码点")
                expect(library).to_contain_text("524 个码点，仅显示前 500 个")
                expect(library).to_contain_text("<em>")
                expect(library.locator("em")).to_have_count(0)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                info = docs.inspect(env.core.path, changed)
                docs._obj_path(env.core.path, "inputs", info["input_hash"]).write_bytes(b"bad")
                compare.click()
                expect(library).to_contain_text("未能核对两份原件")
                expect(library).not_to_contain_text("524 个码点")
                library.get_by_role("button", name="清除对照基准").click()
                expect(choose).to_have_count(1)
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_ORIGINALS_OK")


if __name__ == "__main__":
    main()
