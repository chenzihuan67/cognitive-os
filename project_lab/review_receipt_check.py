"""Verify the offline display of constant markers alongside ordinary CPU reports."""

from cognitive_os.studio import Studio
from .selected_page_check import offline_page
from .test_studio_review import SelectedReview
from cognitive_os.studio_server import _local_dispatch, dispatch
from project_lab.studio_project import _MARKER
from uuid import uuid4


def main():
    from playwright.sync_api import sync_playwright

    case = SelectedReview()
    try:
        case.setUp()
        _, (p, q) = case.app()
        app = Studio(case.config, owner_reviews=True)
        marker, ordinary, unrelated = [uuid4().hex for _ in range(3)]
        for task, data, name in [
            (marker, _MARKER, "owner review"),
            (ordinary, b"id,amount\nnormal,1\n", "owner review"),
            (unrelated, _MARKER, "normal"),
        ]:
            app.submit(p, task, "report", data, name=name)
            app.run(task)
        for snapshot in (
            dispatch(app, "snapshot", {}),
            _local_dispatch(Studio(case.config), "snapshot", {}),
        ):
            assert not any("local_receipt" in t for t in snapshot["tasks"])
        assert [
            t["id"]
            for t in _local_dispatch(app, "snapshot", {})["tasks"]
            if t.get("local_receipt")
        ] == [marker]
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                page = browser.new_page(service_workers="block")
                page.set_default_timeout(4000)
                base, calls, errors = offline_page(page, case, app, receipt_id=marker)
                page.goto(base + "/#offline")
                page.locator('#projects button[title$="' + p[:6] + '"]').click()
                row = page.locator('[data-task="' + marker + '"]')
                assert "已中断" in row.inner_text()
                assert page.get_by_text("预览并验收", exact=True).count() == 2
                row.get_by_text("查看回执", exact=True).click()
                page.get_by_text("仅保留回执", exact=True).wait_for()
                assert "不会确认" in page.locator("#preview").inner_text()
                assert not errors and calls.count("result") == 1
                assert all(t["state"] == "review" for t in app.snapshot()["tasks"])
                print(
                    "one isolated receipt, two ordinary reports, no decision or stored labels"
                )
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
