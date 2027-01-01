"""Original host selection, interrupted synthetic pull, read-only owner workspace."""
from contextlib import ExitStack
import os
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import digest
from tests.test_a3_ollama_bridge import A3OllamaBridgeTests


def main():
    with sync_playwright() as pw, ExitStack() as stack:
        fixture = A3OllamaBridgeTests()
        stack.callback(fixture.doCleanups)
        fixture.setUp()
        items = fixture._batch()
        fixture.state.interrupt_model = items[1]["model"]
        with fixture.assertRaisesRegex(ValueError, "without success"):
            fixture.bridge.pull_selected(fixture.core, items, confirmed=True, stop=lambda: False)
        requests = list(fixture.state.requests)
        http, url, _, _ = stack.enter_context(ship.workspaces(
            fixture.config.parent, fixture.root, remote_port=0, observe_performance=False))
        app = http.remote_access.app
        app.bind_pull_selection(items)
        task = items[1]["task"]
        items[1]["model"] = "changed:1b"
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 320, "height": 850})
        page.set_default_timeout(7000)
        page.goto(url)
        box = page.locator("#pullSelection")
        jump = page.get_by_role("button", name="拉取原单核对")
        jump.press("Enter")
        expect(box).to_be_focused()
        expect(box).to_contain_text("引擎或设备被占用")
        expect(box).to_contain_text("synthetic1:1b · 结果待核实")
        expect(box).not_to_contain_text("队尾候选")
        box.get_by_role("button", name="定位任务 " + task[:8]).press("Enter")
        record = page.locator("article:focus")
        expect(record).to_contain_text(task)
        history = page.locator("article.card").filter(has_text="models · 结果待核实 · " + task)
        history.get_by_text("核对任务事件", exact=True).press("Enter")
        history.get_by_role("button", name="读取最近事件").press("Enter")
        expect(history.locator("div:focus")).to_contain_text("当时阶段 · 下载中")
        expect(history.locator("div:focus")).not_to_contain_text("100 / 100 字节")
        expect(history).to_contain_text("不能据此判断当前可续传")
        expect(history).to_contain_text("结果待核实")
        history.get_by_role("button", name="返回拉取原单").press("Enter")
        expect(box.locator("div:focus")).to_contain_text(task)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        attempt = fixture.core.status("owner", task)["current_attempt"]
        stopped = fixture.core.attempt_record("owner", task, attempt)
        fixture.core.confirm_stopped("owner", task, attempt, session=stopped["session_ref"],
                                     evidence_hash=digest(b"fixture stopped"), verified_stopped=True)
        page.locator("#overviewRefresh").click()
        jump.press("Enter")
        expect(box).to_contain_text("候选队尾 3 项")
        expect(box.get_by_text("队尾候选", exact=False)).to_have_count(3)
        with fixture.assertRaises(PermissionError):
            app.bind_pull_selection(items)
        page.reload()
        page.locator("#workbenchMenu").wait_for()
        expect(box).to_have_count(0)
        assert fixture.state.requests == requests
    print("V4_PULL_SELECTION_OK")


if __name__ == "__main__":
    main()
