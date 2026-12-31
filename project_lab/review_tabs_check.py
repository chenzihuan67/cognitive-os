"""Two offline Studio tabs sharing a synthetic, explicitly enabled local host."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from unittest.mock import patch

from cognitive_os.studio import Studio
from cognitive_os.studio_launch import review_selected
from cognitive_os.studio_server import _local_dispatch
from . import owner_console
from .selected_page_check import offline_page
from .test_studio_review import SelectedReview, _Panel


def main():
    from playwright.sync_api import sync_playwright

    case = SelectedReview()
    try:
        case.setUp()
        _, (_, project) = case.app()
        app = Studio(case.config, owner_reviews=True)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                context = browser.new_context(service_workers="block")
                context.set_default_timeout(5000)
                exercise(context, case, app, project)
            finally:
                browser.close()
    finally:
        case.doCleanups()


def exercise(context, case, app, project):
    a, b = context.new_page(), context.new_page()
    held = []
    delay = None

    def pause(action, route, body):
        if action == delay and not held:
            held.append((route, body))
            return True
        return False

    def release():
        nonlocal delay
        delay = None
        route, body = held.pop()
        route.fulfill(body=body, content_type="application/json")

    base, first, errors_a = offline_page(a, case, app, pause=pause)
    _, second, errors_b = offline_page(b, case, app)

    def wait_for(condition):
        for _ in range(140):
            if condition():
                return
            b.wait_for_timeout(25)
        raise AssertionError((first, second, errors_a, errors_b))

    def visit(page):
        if page.url.startswith(base):
            page.reload()
        else:
            page.goto(base + "/#offline")
        page.locator("#projects button").nth(1).wait_for()
        page.locator('#projects button[title$="' + project[:6] + '"]').click()
        page.locator("#localReview").wait_for()

    def arm():
        job = pool.submit(review_selected, app, project, case.owner, case.g)
        wait_for(lambda: "local_review" in _local_dispatch(app, "snapshot", {}))
        return job

    ready, accept = Event(), Event()

    def decide():
        ready.set()
        return "a" if accept.wait(0.05) else None

    panel = _Panel(decide)
    ra, rb = a.locator("#localReview"), b.locator("#localReview")
    with (
        ThreadPoolExecutor(1) as pool,
        patch.object(owner_console, "_terminal", return_value=nullcontext(panel)),
        patch("project_lab.project._View.asset", side_effect=AssertionError) as raw,
    ):
        try:
            job = arm()
            visit(a)
            visit(b)
            delay = "reviewOpen"
            ra.click()
            wait_for(lambda: held)
            rb.click()
            rb.wait_for(state="hidden")
            assert "其他页面" in b.locator("#status").inner_text()
            assert not panel.history
            assert not set(second).intersection({"reviewHere", "reviewLeave"})
            release()
            wait_for(ready.is_set)
            assert panel.visible
            b.reload()
            b.locator("#projects button").nth(1).wait_for()
            assert rb.is_hidden() and not job.done()
            accept.set()
            wait_for(job.done)
            assert job.result() == "report_accepted"
            ra.wait_for(state="hidden")
            assert first.count("reviewOpen") == second.count("reviewOpen") == 1

            # A is an observer only. An old unavailable response is held until
            # a replacement offer is already visible in that very same tab.
            waiting = arm()
            visit(a)
            visit(b)
            app.cancel_owner_review()
            wait_for(waiting.done)
            assert waiting.result() == "closed"
            rb.wait_for(state="hidden")
            assert "失效" in b.locator("#status").inner_text()
            ra.wait_for(state="hidden")

            delay = "reviewAvailable"
            stale = arm()
            visit(a)
            app.cancel_owner_review()
            wait_for(stale.done)
            wait_for(lambda: held)
            assert held[0][1] == "false"
            fresh = arm()
            before = first.count("snapshot")
            a.locator("#refresh").click()
            wait_for(lambda: first.count("snapshot") > before)
            a.wait_for_function("!document.getElementById('refresh').disabled")
            release()
            checks = first.count("reviewAvailable")
            wait_for(lambda: first.count("reviewAvailable") > checks)
            assert ra.is_visible() and not fresh.done()
            case.owner.withdraw(case.key)
            wait_for(fresh.done)
            assert fresh.result() == "unavailable"
            ra.wait_for(state="hidden")
            assert first.count("reviewOpen") == second.count("reviewOpen") == 1
            assert not set(second).intersection({"reviewHere", "reviewLeave"})
            raw.assert_not_called()
        finally:
            app.cancel_owner_review()
    assert not errors_a and not errors_b, (errors_a, errors_b)
    (task,) = Studio(case.config).snapshot()["tasks"]
    assert (task["project"], task["state"]) == (project, "accepted")
    print("two tabs: one acceptance, passive expiry, replacement and withdrawal passed")


if __name__ == "__main__":
    main()
