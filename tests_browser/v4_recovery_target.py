"""Isolated Chromium owner intervention while a synthetic install holds its leases."""
import os
from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import installation
from tests.test_a2_unified_lifecycle import A2UnifiedLifecycleTests


def main():
    fixture = A2UnifiedLifecycleTests()
    try:
        fixture.setUp()
        core = fixture.core
        item = installation.submit(core, "ae"*16, fixture.manifest, fixture.until)
        task = item["task"]
        installation.authorize(core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                               until=fixture.until, confirmed=True)
        ticket = core.claim(task, installation.NODE, item["pin"], capability=installation.CAPABILITY)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            page = browser.new_page(viewport={"width": 320, "height": 840})
            page.set_default_timeout(7000)
            page.goto(fixture.url + "/#" + fixture.token)
            def key(label):
                button = page.get_by_role("button", name=label, exact=True)
                button.focus()
                button.press("Enter")
            key("核对本次心跳")
            expect(page.get_by_text("最近心跳", exact=False)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.once("dialog", lambda dialog: dialog.dismiss())
            key("结束未派发尝试")
            assert core.status("owner", task)["state"] == "admitted"
            assert core.dispatch(ticket, installation.NODE, item["pin"],
                                 installation.encode_manifest(fixture.manifest), "be"*16)
            page.on("dialog", lambda dialog: dialog.accept())
            key("结束未派发尝试")
            expect(page.get_by_text("心跳或阶段可能已变化", exact=False)).to_be_visible()
            assert core.status("owner", task)["state"] == "running"
            expect(page.get_by_role("button", name="核对本次心跳")).to_have_count(0)
            page.reload()
            key("核对本次心跳")
            key("标为结果待核实")
            expect(page.get_by_text("本次处理后状态为结果待核实", exact=False)).to_be_visible()
            assert core.status("owner", task)["state"] == "unknown"
            assert core.resources("owner")
            page.reload()
            expect(page.get_by_role("button", name="核对本次停止证据")).to_be_visible()
            expect(page.get_by_role("button", name="核对本次心跳")).to_have_count(0)
            browser.close()
    finally:
        fixture.doCleanups()
    print("V4_RECOVERY_TARGET_BROWSER_OK")


if __name__ == "__main__":
    main()
