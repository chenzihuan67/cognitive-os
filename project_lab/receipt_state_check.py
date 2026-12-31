"""Offline receipt transitions from another isolated Studio instance."""

from cognitive_os.studio import Studio
from .selected_page_check import offline_page
from .studio_project import _MARKER
from .test_studio_review import SelectedReview


def main(*, timeout_only=False):
    from playwright.sync_api import sync_playwright

    case = SelectedReview()
    try:
        case.setUp()
        _, (project, _) = case.app()
        app = Studio(case.config, owner_reviews=True)
        peer = Studio(case.config)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                if not timeout_only:
                    exercise(browser, case, app, peer, project)
                stalled_check(browser, case, app, peer, project)
            finally:
                browser.close()
    finally:
        case.doCleanups()


def exercise(browser, case, app, peer, project):
    def issue(number):
        ident = "12345678" + str(number) * 24
        app.submit(project, ident, "report", _MARKER, name="owner review")
        app.run(ident)
        return ident

    first = issue(1)
    pending = []

    def pause(action, route, body):
        if action == "result":
            pending.append((route, body))
            return True
        return False

    def open_page(ident, delay=False):
        page = browser.new_page(service_workers="block")
        page.set_default_timeout(5000)
        base, calls, errors = offline_page(
            page, case, app, receipt_id=ident, pause=pause if delay else None
        )
        page.goto(base + "/#offline")
        page.locator('#projects button[title$="' + project[:6] + '"]').click()
        return page, calls, errors

    def row(page, ident):
        return page.locator('[data-task="' + ident + '"]')

    page, calls, errors = open_page(first)
    row(page, first).get_by_text("查看回执", exact=True).click()
    page.get_by_text("仅保留回执", exact=True).wait_for()
    peer.decide(first, "accept", peer.snapshot()["tasks"][0]["hash"])
    second = issue(2)
    page.locator("#panel").wait_for(state="hidden")
    row(page, second).wait_for()
    assert "已保留" in row(page, first).inner_text()
    for task in (first, second):
        assert task[:12] in row(page, task).inner_text()
    details = '[aria-label="任务回执和授权"]'
    row(page, second).locator(details).click()
    page.locator("#panel").wait_for()
    assert second[:12] in page.locator("#panelTitle").inner_text()
    peer.decide(second, "revoke")
    page.locator("#panel").wait_for(state="hidden")
    row(page, second).get_by_text("已撤销", exact=True).wait_for()
    assert not errors and calls.count("result") == 1
    page.close()

    # The earlier response must not replace a later selection, even with
    # identical marker bytes, project and first eight task characters.
    third = issue(3)
    page, calls, errors = open_page(third, delay=True)
    row(page, third).get_by_text("查看回执", exact=True).click()
    for _ in range(80):
        if pending:
            break
        page.wait_for_timeout(20)
    route, body = pending.pop()
    row(page, first).locator(details).click()
    page.locator("#panel").wait_for()
    peer.decide(third, "revoke")
    route.fulfill(body=body, content_type="application/json")
    page.wait_for_function(
        """id => !document.querySelector('[data-task="' + id + '"] .link:disabled')""",
        arg=third,
    )
    assert first[:12] in page.locator("#panelTitle").inner_text()
    assert not page.get_by_text("仅保留回执", exact=True).count()
    assert not errors and calls.count("result") == 1
    page.close()
    fourth = issue(4)
    page, calls, errors = open_page(fourth, delay=True)
    row(page, fourth).get_by_text("查看回执", exact=True).click()
    for _ in range(80):
        if pending:
            break
        page.wait_for_timeout(20)
    route, body = pending.pop()
    peer.decide(fourth, "revoke")
    route.fulfill(body=body, content_type="application/json")
    row(page, fourth).get_by_text("已撤销", exact=True).wait_for()
    assert not page.locator("#panel").is_visible()
    assert not errors and calls.count("result") == 1
    page.close()
    assert {t["id"]: t["state"] for t in peer.snapshot()["tasks"]} == {
        first: "accepted",
        second: "cancelled",
        third: "cancelled",
        fourth: "cancelled",
    }
    print("accepted preview, revoked details, reissue and delayed result passed")


def stalled_check(browser, case, app, peer, project):
    ident = "abcdef01" + "5" * 24
    app.submit(project, ident, "report", _MARKER, name="owner review")
    app.run(ident)
    held = []
    stall = False

    def pause(action, route, body):
        if stall and action == "snapshot" and not held:
            held.append(route)
            return True
        return False

    page = browser.new_page(service_workers="block")
    page.set_default_timeout(4000)
    base, calls, errors = offline_page(page, case, app, pause=pause)
    page.goto(base + "/#offline")
    page.locator('#projects button[title$="' + project[:6] + '"]').click()
    row = page.locator('[data-task="' + ident + '"]')
    details = row.locator('[aria-label="任务回执和授权"]')
    details.click()
    panel = page.locator("#panel")
    panel.wait_for()
    stall = True
    try:
        panel.wait_for(state="hidden", timeout=8000)
        assert held and "关闭旧详情" in page.locator("#status").inner_text()
    finally:
        stall = False
        for route in held:
            route.abort()
    assert (
        next(t for t in peer.snapshot()["tasks"] if t["id"] == ident)["state"]
        == "review"
    )
    peer.decide(ident, "revoke")
    details.click()
    row.get_by_text("已撤销", exact=True).wait_for()
    assert not panel.is_visible() and not errors and "result" not in calls
    page.unroute_all(behavior="wait")
    page.close()
    print("timeout closed, no host decision, stale detail blocked")


if __name__ == "__main__":
    main()
