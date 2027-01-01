"""Show archived CJK transcription gaps at review and after a detached reopen."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import digest
from tests.test_v4_png_text import archived_sample
from tests_browser.v4_lab import opened


def main():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        lab = Path(tmp) / "lab"
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            pairs = {}
            for language in ("chi_sim", "jpn"):
                raw, original = archived_sample(language)
                args = ["--ocr-data", os.environ["V4_TEST_TESSDATA"], "--trusted-png", digest(raw),
                        language, digest(original.encode()), "--ocr-join-cjk"]
                with opened(browser, lab, "--reopen" if pairs else "--new", *args) as page:
                    panel = page.locator("#documentPanel")
                    panel.get_by_label("来源代号").fill(language)
                    panel.get_by_label("选择文件").set_input_files(
                        dict(name="sample.png", mimeType="image/png", buffer=raw))
                    panel.get_by_role("button", name="登记资料").click()
                    row = panel.locator("[data-document]").filter(has_text=language)
                    expect(row).to_contain_text("可按独立参考核对中日文空格")
                    for name in ("授权本机解析", "执行解析", "预览解析结果"):
                        row.get_by_role("button", name=name, exact=True).click()
                    expect(row).to_contain_text("核对空格后拟收录")
                    before, after = row.locator("pre").all_text_contents()
                    assert before != after and before.replace(" ", "") == after == original
                    pairs[original] = before
                    row.get_by_label("独立核对条数").fill("1")
                    row.get_by_role("button", name="确认收录").click()
                    expect(row).to_have_attribute("data-doc-state", "accepted")
            with opened(browser, lab, "--reopen") as page:
                panel = page.locator("#documentPanel")
                for original, before in pairs.items():
                    panel.get_by_label("检索已验收资料").fill(original)
                    panel.get_by_role("button", name="检索原文").click()
                    expect(panel.get_by_text(original, exact=True)).to_be_visible()
                    panel.get_by_role("button", name="核对原件", exact=True).click()
                    expect(panel.get_by_text("原始识别行", exact=True)).to_be_visible()
                    expect(panel.get_by_text(before, exact=True)).to_be_visible()
                    expect(panel).to_contain_text("已按参考核对空格")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
    print("V4_CJK_SPACING_OK processes=3")


if __name__ == "__main__":
    main()
