"""Offline narrow Studio check. Session numbers must follow the owner desk."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from unittest.mock import patch

from cognitive_os.studio import Studio
from cognitive_os.studio_launch import review_selected
from cognitive_os.studio_server import _local_dispatch as local
from . import owner_console
from .selected_page_check import offline_page
from .test_studio_review import SelectedReview, _Panel


def main():
    from playwright.sync_api import sync_playwright

    case = SelectedReview()
    try:
        case.setUp()
        _, (other, selected) = case.app()
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                page = browser.new_page(
                    viewport={"width": 320, "height": 700}, service_workers="block"
                )
                page.set_default_timeout(4000)
                app = Studio(case.config, owner_reviews=True)
                assert app._owner_desk.reserve_slot(other) == 1
                old = check(page, case, app, selected, 2)
                page.unroute_all(behavior="wait")
                reopened = Studio(case.config, owner_reviews=True)
                check(page, case, reopened, selected, 1, old)
                tasks = Studio(case.config).snapshot()["tasks"]
                assert len(tasks) == 2
                assert all(t["project"] == selected for t in tasks)
                assert sorted(t["state"] for t in tasks) == ["accepted", "cancelled"]
            finally:
                browser.close()
    finally:
        case.doCleanups()


def check(page, case, app, selected, slot, old=None):
    ready, reply = Event(), Event()

    def decide():
        ready.set()
        if reply.wait(0.05):
            return "a" if old else "d"
        return None

    panel = _Panel(decide)
    base, calls, errors = offline_page(page, case, app)
    with (
        ThreadPoolExecutor(1) as pool,
        patch.object(owner_console, "_terminal", return_value=nullcontext(panel)),
        patch("project_lab.project._View.asset", side_effect=AssertionError) as raw,
    ):
        job = pool.submit(review_selected, app, selected, case.owner, case.g)
        try:
            for _ in range(100):
                invite = local(app, "snapshot", {}).get("local_review")
                if invite:
                    break
                page.wait_for_timeout(20)
            assert invite["slot"] == slot
            if old:
                for stale in (
                    old,
                    dict(old, slot=slot),
                    dict(invite, slot=old["slot"]),
                ):
                    assert not local(app, "reviewAvailable", stale)
                    assert local(app, "reviewOpen", stale) is None
                page.reload()
            else:
                page.goto(base + "/#offline")
            page.locator("#menu").click()
            buttons = page.locator("#projects button")
            buttons.nth(1).wait_for()
            marked = buttons.filter(has_text=f"复核 {slot}")
            assert marked.count() == 1
            assert marked.get_attribute("title").endswith(selected[:6])
            assert marked.locator("small").evaluate("e=>e.scrollWidth<=e.clientWidth")
            marked.click()
            action = page.locator("#localReview")
            hint = page.locator("#reviewNumber")
            text = f"本次工作室项目 {slot}"
            assert action.inner_text() == f"复核 {slot}"
            assert text in hint.inner_text()
            action.click()
            for _ in range(100):
                if ready.is_set():
                    break
                page.wait_for_timeout(30)
            assert ready.is_set() and text in panel.visible
            assert action.inner_text() == f"退出 {slot}"
            page.locator("#refresh").click()
            page.wait_for_function("!document.getElementById('refresh').disabled")
            assert text in hint.inner_text()
            for node in (action, hint):
                assert node.evaluate("""e=>e.scrollWidth<=e.clientWidth &&
                    e.getBoundingClientRect().right<=innerWidth""")
            for value in (
                selected,
                selected[:6],
                "Same name",
                invite["offer"],
                case.key,
                str(case.owner._view.root),
                "local-fixture",
            ):
                assert value not in str(panel.history)
            reply.set()
            action.wait_for(state="hidden")
            assert hint.is_hidden()
            assert job.result(timeout=2) == ("report_accepted" if old else "declined")
            assert not errors and calls.count("reviewOpen") == 1
            raw.assert_not_called()
            print("320px session", slot, "matched sidebar, button, hint and terminal")
            return invite
        finally:
            app.cancel_owner_review()


if __name__ == "__main__":
    main()
