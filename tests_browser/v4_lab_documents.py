"""Explicit host offers over four independent local workbench processes."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from cognitive_os.butler.file_fixture import create_fixture
from cognitive_os.task_core import digest
from tests_browser.v4_lab import opened


def main():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        root = Path(tmp)
        vault, _, _ = create_fixture(root)
        vault.close()
        lab = root / "lab"
        files = [root / "source" / name for name in ("invoice.pdf", "memo.docx", "inventory.xlsx")]
        offers = [arg for f in files for arg in ("--trusted-document", f.suffix[1:] + "=" + digest(f.read_bytes()))]
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            with opened(browser, lab, "--new", *offers) as page:
                panel = page.locator("#documentPanel")
                picker = panel.get_by_label("选择文件")
                for f in files:
                    assert f.suffix in picker.get_attribute("accept")
                    panel.get_by_label("来源代号").fill(f.stem)
                    picker.set_input_files(f)
                    panel.get_by_role("button", name="登记资料").click()
                    expect(panel.locator("[data-document]").filter(has_text=f.stem)).to_have_count(1)
            with opened(browser, lab, "--reopen", "--trusted-document", "pdf="+"0"*64) as page:
                panel = page.locator("#documentPanel")
                assert ".pdf" in panel.get_by_label("选择文件").get_attribute("accept")
                expect(panel.get_by_text("本次工作台未核准", exact=False)).to_have_count(3)
                expect(panel.get_by_role("button", name="授权本机解析")).to_have_count(0)
            with opened(browser, lab, "--reopen", *offers) as page:
                panel = page.locator("#documentPanel")
                for f in files:
                    row = panel.locator("[data-document]").filter(has_text=f.stem)
                    for label in ("授权本机解析", "执行解析", "预览解析结果"):
                        row.get_by_role("button", name=label, exact=True).click()
                    row.get_by_label("独立核对条数").fill("3" if f.suffix == ".xlsx" else "2")
                    row.get_by_role("button", name="确认收录").click()
                    expect(row).to_have_attribute("data-doc-state", "accepted")
            with opened(browser, lab, "--reopen") as page:
                panel = page.locator("#documentPanel")
                for f in files:
                    assert f.suffix not in panel.get_by_label("选择文件").get_attribute("accept")
                    row = panel.locator("[data-document]").filter(has_text=f.stem)
                    with page.expect_download() as download:
                        row.get_by_role("button", name="下载已收录原件").click()
                    assert download.value.path().read_bytes() == f.read_bytes()
                library = panel.locator("#documentIndex")
                library.locator("summary").first.click()
                phrase = library.get_by_label("代号、版本或任务编号")
                phrase.fill("invoice")
                library.get_by_role("button", name="设为对照基准").click()
                phrase.fill("memo")
                library.get_by_role("button", name="与基准核对原件").click()
                expect(library).to_contain_text("含二进制格式，未比较正文")
                for f in files[:2]:
                    expect(library).to_contain_text(digest(f.read_bytes()))
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
    print("V4_LAB_DOCUMENTS_OK processes=4 formats=3")


if __name__ == "__main__":
    main()
