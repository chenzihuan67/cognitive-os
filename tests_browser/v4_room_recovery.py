"""A failed local room must not erase unrelated work or mask session loss."""
import os

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import cognition, document_domain as docs
from tests.test_v4_dialogue import lab


def main():
    with lab() as env, sync_playwright() as pw:
        env.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.goto(env.url)
            refresh = page.locator("#overviewRefresh")
            prompt = page.get_by_label("对话内容")
            prompt.fill("独立草稿")
            expect(page.locator("#documentPanel")).to_be_visible()
            note = cognition.record_entry(env.core.path, kind="opinion", content="sample", source_ref="lab")
            record = cognition._record_path(env.core.path, note["id"])
            good = record.read_bytes()
            record.write_bytes(b"{}")
            refresh.click()
            error = page.locator("#documentPanelError")
            expect(error).to_contain_text("资料与引用暂不可用")
            expect(page.locator("#documentPanel")).to_have_count(0)
            expect(page.locator("#taskList")).to_be_visible()
            expect(prompt).to_have_value("独立草稿")
            expect(page.locator("#modelCenterPanel")).to_be_visible()
            page.get_by_role("button", name="资料与引用", exact=True).click()
            expect(error).to_be_focused()
            expect(page.locator("#workbenchMenu").get_by_role("button", name="长期目标管理")).to_have_count(0)
            error.get_by_role("button", name="返回工作台目录").press("Enter")
            expect(page.get_by_role("button", name="资料与引用", exact=True)).to_be_focused()
            record.write_bytes(good)
            refresh.click()
            expect(page.locator("#documentPanel")).to_be_visible()
            expect(error).to_have_count(0)
            expect(prompt).to_have_value("独立草稿")

            def denied(route):
                if route.request.post_data_json["action"] == "sourceNote":
                    route.fulfill(status=403, body="{}")
                else:
                    route.continue_()

            page.route("**/api", denied)
            refresh.click()
            expect(page.locator("#connection")).to_contain_text("状态不可用")
            expect(page.locator("#workspaceRows")).to_be_empty()
            assert not env.calls
        finally:
            browser.close()
    print("V4_ROOM_RECOVERY_BROWSER_OK")


if __name__ == "__main__":
    main()
