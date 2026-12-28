"""Offline full Studio page. Requires local Chromium, Playwright and lab wheels."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path
from threading import Event
from time import sleep
from unittest.mock import patch

from cognitive_os.studio import Studio
from cognitive_os.studio_launch import review_selected
from cognitive_os.studio_server import _local_dispatch
from . import owner_console
from .project import head
from .test_studio_review import HostLessons, SelectedReview, _Panel


def main(modes=("switch", "leave", "decline", "accept", "reload"), *, lessons=False):
    from playwright.sync_api import sync_playwright

    case = HostLessons() if lessons else SelectedReview()
    try:
        case.setUp()
        if lessons:
            case.key = case.refs[0][0]
            stamp = head(case.root)
        _, (_, two) = case.app()
        app = Studio(case.config, owner_reviews=True)
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                page = browser.new_page(service_workers="block")
                page.set_default_timeout(4000)
                exercise(page, case, app, two, modes, lessons)
                if lessons:
                    assert head(case.root) == stamp
                    for secret in (
                        case.key,
                        *case.args[1:3],
                        "warm-label",
                        "cold-label",
                        "returned_errors",
                        "fragile_gain",
                    ):
                        assert secret.encode() not in app.path.read_bytes()
            finally:
                browser.close()
    finally:
        case.doCleanups()


def offline_page(page, case, app, lessons=False, *, pause=None, receipt_id=None):
    base = "http://studio.invalid"
    folder = Path(__file__).resolve().parents[1] / "cognitive_os"
    errors = []
    calls = []

    def intercept(route):
        req = route.request
        assets = {
            "/": "studio.html",
            "/studio.js": "studio.js",
            "/studio.css": "studio.css",
        }
        for url, name in assets.items():
            if req.url == base + url and req.method == "GET":
                return route.fulfill(path=folder / name)
        if req.url == base + "/api" and req.method == "POST":
            msg = req.post_data_json
            action = msg["action"]
            preview_receipt = (
                receipt_id is not None
                and action == "result"
                and msg["args"] == {"ident": receipt_id, "preview": True}
            )
            if preview_receipt or action in (
                "snapshot",
                "reviewAvailable",
                "reviewOpen",
                "reviewHere",
                "reviewLeave",
                "diagnostics",
            ):
                calls.append(action)
                result = (
                    {}
                    if action == "diagnostics"
                    else _local_dispatch(app, action, msg["args"])
                )
                body = json.dumps(result)
                for secret in (
                    case.key,
                    str(case.owner._view.root),
                    "local-fixture",
                    "compare_frames",
                    "warm-label",
                    "cold-label",
                    "check_removals",
                    "check_withheld_errors",
                    "returned_errors",
                    "fragile_gain",
                    *(case.args[1:3] if lessons else ()),
                ):
                    if secret in body:
                        errors.append("unexpected owner data")
                if pause and pause(action, route, body):
                    return
                return route.fulfill(body=body, content_type="application/json")
        errors.append("unexpected request")
        route.abort()

    page.route("**/*", intercept)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    return base, calls, errors


def exercise(page, case, app, two, modes, lessons):
    base, calls, errors = offline_page(page, case, app, lessons)
    page.goto(base + "/#offline")
    buttons = page.locator("#projects button")
    buttons.nth(1).wait_for()
    target = next(
        i for i in range(2) if two[:6] in buttons.nth(i).get_attribute("title")
    )
    review = page.locator("#localReview")
    assert review.is_hidden()
    for mode in modes:
        ready = Event()
        reply = Event()

        def decide():
            ready.set()
            if reply.wait(0.05):
                return "d" if mode == "decline" else "a"
            return None

        panel = _Panel(decide)
        if lessons:
            grant = case.paired()
            grant[
                "check_removals" if mode == "decline" else "check_withheld_errors"
            ] = True
        else:
            grant = case.g
        with (
            ThreadPoolExecutor(1) as pool,
            patch.object(owner_console, "_terminal", return_value=nullcontext(panel)),
            (
                nullcontext()
                if lessons
                else patch(
                    "project_lab.project._View.asset", side_effect=AssertionError
                )
            ) as asset,
        ):
            job = pool.submit(review_selected, app, two, case.owner, grant)
            try:
                for _ in range(120):
                    if _local_dispatch(app, "snapshot", {}).get("local_review"):
                        break
                    sleep(0.01)
                buttons.nth(1 - target).click()
                with page.expect_response(
                    lambda r: r.url == base + "/api"
                    and r.request.post_data_json["action"] == "snapshot"
                ):
                    page.locator("#refresh").click()
                assert review.is_hidden()
                buttons.nth(target).click()
                review.click()
                for _ in range(300 if lessons else 80):
                    if ready.is_set():
                        break
                    page.wait_for_timeout(40)
                assert ready.is_set() and panel.visible
                if mode == "reload":
                    page.reload()
                    buttons.nth(1).wait_for()
                elif mode in ("switch", "leave"):
                    with page.expect_request(
                        lambda r: r.url == base + "/api"
                        and r.post_data_json["action"] == "reviewLeave"
                    ):
                        if mode == "switch":
                            buttons.nth(1 - target).click()
                        else:
                            review.click()
                else:
                    reply.set()
                for _ in range(160):
                    if job.done():
                        break
                    page.wait_for_timeout(40)
                result = job.result(timeout=1)
                expected = {
                    "reload": "closed",
                    "switch": "closed",
                    "leave": "closed",
                    "accept": "report_accepted",
                    "decline": "declined",
                }
                assert result == expected[mode], (mode, result, errors)
                assert not panel.visible
                if lessons:
                    rows = panel.history[-1]
                    assert any(
                        row.startswith(("逐一试撤样例", "撤例复核")) for row in rows
                    ) == ("check_removals" in grant)
                    assert any(
                        row.startswith("出现这类错答的撤法") for row in rows
                    ) == ("check_withheld_errors" in grant)
                else:
                    asset.assert_not_called()
                review.wait_for(state="hidden")
            finally:
                app.cancel_owner_review()
    if lessons:
        with page.expect_response(
            lambda r: r.url == base + "/api"
            and r.request.post_data_json["action"] == "snapshot"
        ):
            page.locator("#refresh").click()
    tasks = Studio(case.config).snapshot()["tasks"]
    assert len(tasks) == len(modes) and all(t["project"] == two for t in tasks)
    assert sorted(t["state"] for t in tasks) == sorted(
        "accepted" if mode == "accept" else "cancelled" for mode in modes
    )
    assert calls.count("reviewOpen") == len(modes) and not errors, errors
    print(
        "offline selected page passed",
        modes,
        "leave requests",
        calls.count("reviewLeave"),
    )


if __name__ == "__main__":
    main()
    main(("decline", "accept"), lessons=True)
