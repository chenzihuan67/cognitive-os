"""Navigate failed and retried prerequisite tasks without changing their state."""
import os
from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import digest
from tests.test_task_writes import OwnerFixture
from tests.test_v4_workflow import Workflow


def main():
    env = Workflow()
    try:
        env.setUp()
        env.root = env.config.parent.parent
        parent = env.add("root", max_attempts=2)
        child = env.add("child", parent=parent, dependencies=(parent,))
        for _ in range(12):
            env.core.authorize("owner", parent, "local", env.pin, env.deadline)
        ticket = env.core.claim(parent, "local", env.pin)
        assert not env.core.dispatch(ticket, "local", env.pin, b"wrong", "failed")
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 800})
                page.set_default_timeout(7000)
                page.goto(env.origin + "#" + env.key)
                page.get_by_text("前置未通过 1 / 1 · 直接下游 0 项").press("Enter")
                page.get_by_role("button", name="父任务 · 失败 · " + parent).press("Enter")
                focused = page.locator("article:focus")
                expect(focused).to_contain_text(parent)
                history = page.locator("article.card").filter(has_text="前置未通过 0 / 0 · 直接下游 1 项")
                history.get_by_text("核对任务事件", exact=True).press("Enter")
                history.get_by_role("button", name="读取最近事件").press("Enter")
                expect(history.locator("div:focus")).to_contain_text("未发出")
                history.get_by_role("button", name="更早事件").press("Enter")
                expect(history.locator("div:focus")).to_contain_text("已登记")
                history.get_by_role("button", name="返回较新事件").press("Enter")
                expect(history.locator("div:focus")).to_contain_text("未发出")
                history.locator("summary").filter(has_text="直接下游 1 项").press("Enter")
                page.get_by_role("button", name="下游任务 · 已排队 · " + child).press("Enter")
                expect(focused).to_contain_text(child)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert env.core.claim(child, "local", env.pin) is None
                env.core.authorize("owner", parent, "local", env.pin, env.deadline)
                history.get_by_role("button", name="更早事件").press("Enter")
                expect(history.locator("div:focus")).to_contain_text("请刷新工作台")
                ticket = env.core.claim(parent, "local", env.pin)
                env.core.dispatch(ticket, "local", env.pin, b"x", "session")
                env.core.completed(ticket, "local", env.pin, "session", "answer", b"ok")
                env.core.review("owner", parent, ticket.attempt, b"ok", criteria_ref="verified",
                                evidence_hash=digest(b"ok"), accept=True)
                page.locator("#overviewRefresh").click()
                page.get_by_text("前置未通过 0 / 1 · 直接下游 0 项").press("Enter")
                expect(page.get_by_role("button", name="父任务 · 已验收 · " + parent)).to_be_visible()
                assert env.core.status("owner", child)["state"] == "queued"
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_PREREQUISITES_OK")


if __name__ == "__main__":
    main()
