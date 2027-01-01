"""Browser cannot install a grant. Synthetic loopback and disposable ledger only."""
from contextlib import ExitStack
import os
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import pull_permission
from tests.test_a3_ollama_bridge import A3OllamaBridgeTests


def main():
    with sync_playwright() as pw, ExitStack() as stack:
        fixture = A3OllamaBridgeTests()
        stack.callback(fixture.doCleanups)
        fixture.setUp()
        grant = fixture._accepted_pull()
        http, url, _, _ = stack.enter_context(ship.workspaces(
            fixture.config.parent, fixture.root, remote_port=0, observe_performance=False))
        http.remote_access.app.dialogue_engine = fixture.bridge
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 320, "height": 800})
        page.set_default_timeout(7000)
        page.goto(url)
        panel = page.locator("#dialoguePanel")
        expect(panel).to_contain_text("当前无已许可模型")
        token = pull_permission.decide(fixture.core, fixture.bridge, **grant, previous=None, allowed=True)
        page.reload()
        expect(panel).to_contain_text("带标签模型仅可手选")
        select = panel.get_by_label("选择许可模型")
        expect(select.locator("option").first).to_be_disabled()
        select.select_option(fixture.model)
        panel.get_by_label("对话内容").fill("公开测试")
        for label in ("登记对话轮次", "确认授权轮次", "执行本轮", "确认采纳回复"):
            panel.get_by_role("button", name=label, exact=True).click()
        follow = panel.get_by_role("button", name="引用追问")
        expect(follow).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        pull_permission.decide(fixture.core, fixture.bridge, **grant, previous=token, allowed=False)
        page.reload()
        expect(panel).to_contain_text("当前无已许可模型")
        expect(follow).to_have_count(0)
        expect(panel).to_contain_text("synthetic reply")
        assert fixture.state.chat_models == [fixture.model]
    print("V4_PULL_PERMISSION_BROWSER_OK")


if __name__ == "__main__":
    main()
