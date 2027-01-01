"""A dropped synthetic delete response must not turn into a second delete."""
from contextlib import ExitStack
import os
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from tests.test_a3_ollama_bridge import A3OllamaBridgeTests


def main():
    with sync_playwright() as pw, ExitStack() as stack:
        fixture = A3OllamaBridgeTests()
        stack.callback(fixture.doCleanups)
        fixture.setUp()
        args = fixture.stopped_target()
        fixture.state.raw["/api/delete"] = (b"{}", 5)
        with fixture.assertRaises(ValueError):
            fixture.bridge.delete_stopped_model(fixture.core, confirmed=True, **args)
        http, url, _, _ = stack.enter_context(ship.workspaces(
            fixture.config.parent, fixture.root, remote_port=0, observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 320, "height": 800})
        page.goto(url)
        row = page.locator("article").filter(has_text="清理尝试 " + args["attempt"])
        expect(row).to_contain_text(args["task"])
        expect(row).to_contain_text("勿再次删除")
        expect(row).to_contain_text("库存与驻留")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        fixture.state.inventory = {}
        fixture.bridge.reconcile_cleanup(fixture.core, confirmed_stopped=True, **args)
        page.reload()
        expect(row).to_contain_text("当时复查未见该标签")
        expect(row).not_to_contain_text("勿再次删除")
        assert fixture.state.deleted == [fixture.model]
    print("V4_CLEANUP_HISTORY_OK")


if __name__ == "__main__":
    main()
