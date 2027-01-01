"""Native OCR against an approved synthetic PNG, including a detached cold reopen."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import digest
from tests.test_v4_png_text import sample, TEXT
from tests_browser.v4_lab import opened


def main():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        root = Path(tmp)
        lab = root / "lab"
        image = root / "sample.png"
        image.write_bytes(sample())
        sha = digest(image.read_bytes())
        offer = ["--ocr-data", os.environ["V4_TEST_TESSDATA"], "--trusted-png", sha, "eng"]
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            for correct in (False, True):
                label = "exact" if correct else "wrong"
                with opened(browser, lab, "--reopen" if correct else "--new", *offer,
                            digest(TEXT.encode()) if correct else "0"*64) as page:
                    panel = page.locator("#documentPanel")
                    picker = panel.get_by_label("选择文件")
                    assert ".png" in picker.get_attribute("accept")
                    picker.set_input_files(image)
                    panel.get_by_label("来源代号").fill(label)
                    panel.get_by_label("保留方式", exact=True).select_option("pure_delegation")
                    panel.get_by_role("button", name="登记资料").click()
                    expect(page.locator("#connection")).to_contain_text("PNG 仅支持长期存储")
                    panel.get_by_label("保留方式", exact=True).select_option("long_term")
                    panel.get_by_role("button", name="登记资料").click()
                    row = panel.locator("[data-document]").filter(has_text=label)
                    for name in ("授权本机解析", "执行解析", "预览解析结果"):
                        row.get_by_role("button", name=name, exact=True).click()
                    expect(row).to_contain_text("原图像素框")
                    expect(row).to_contain_text(TEXT)
                    if correct:
                        expect(row).to_contain_text("候选文字与独立转录一致")
                        row.get_by_label("独立核对条数").fill("1")
                        row.get_by_role("button", name="确认收录").click()
                        expect(row).to_have_attribute("data-doc-state", "accepted")
                    else:
                        expect(row).to_contain_text("不能收录")
                        expect(row.get_by_role("button", name="确认收录")).to_have_count(0)
                        row.get_by_role("button", name="拒绝结果").click()
                        expect(row).to_have_attribute("data-doc-state", "failed")
            with opened(browser, lab, "--reopen") as page:
                panel = page.locator("#documentPanel")
                assert ".png" not in panel.get_by_label("选择文件").get_attribute("accept")
                panel.get_by_label("检索已验收资料").fill(TEXT)
                panel.get_by_role("button", name="检索原文").click()
                panel.get_by_role("button", name="核对原件", exact=True).click()
                expect(panel).to_contain_text("原图像素框")
                expect(panel).to_contain_text(sha)
                with page.expect_download() as download:
                    panel.get_by_role("button", name="下载已收录原件").click()
                assert download.value.path().read_bytes() == image.read_bytes()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
    print("V4_PNG_TEXT_OK processes=3")


if __name__ == "__main__":
    main()
