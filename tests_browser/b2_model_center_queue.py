"""B2 real Chromium browser verification: 5-model sequential Model Center registration.

Verifies registering all 5 synthetic catalog models sequentially in real headless Chromium,
confirming duplicate registration is blocked, explicit authorization and cancellation work
through tasks.sqlite3, and no legacy SQLite ledgers are created.
"""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, inspection, installation
from init_instance import initialize


def main():
    executable = os.environ.get("STUDIO_CHROMIUM_EXECUTABLE", "/usr/bin/google-chrome")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = initialize(root / "b2_fixture")
        core = Core(config, installation.OWNER, slots=1)
        core.workflow(installation.OWNER, installation.FLOW,
                      installation.PROJECT, installation.GOAL)
        with ExitStack() as stack:
            http, url, _, _ = stack.enter_context(ship.workspaces(
                config.parent, root, remote_port=0, observe_performance=False))
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(http.shutdown)

            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=executable, headless=True)
                try:
                    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                    page = ctx.new_page()
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector("#modelCenterPanel", timeout=10000)

                    attempts = []
                    def interrupt(route):
                        args = route.request.post_data_json.get("args", {})
                        if args.get("operation") != "submit_catalog":
                            route.continue_()
                            return
                        attempts.append(args)
                        if len(attempts) == 2:
                            assert route.fetch().ok
                        route.abort()
                    page.route("**/api", interrupt)
                    first = page.locator("#modelCenterPanel [data-model]").first
                    first.get_by_role("button", name="登记排队").click()
                    expect(page.locator("#connection")).to_contain_text("暂未查到原登记")
                    assert len(attempts) == 1
                    # Sequentially register all 5 synthetic models in order.
                    for idx, (model_id, _) in enumerate(installation.SYNTHETIC_CATALOG, start=1):
                        row = page.locator(f"#modelCenterPanel [data-model='{model_id}']")
                        row.get_by_role("button", name="登记排队").click()
                        page.wait_for_selector(
                            f"#modelCenterPanel [data-model='{model_id}'][data-model-state='waiting_authorization']",
                            timeout=10000,
                        )
                        if idx == 1:
                            expect(page.locator("#connection")).to_contain_text("已找回原登记")
                            assert len(attempts) == 2 and attempts[0] == attempts[1]
                            page.unroute("**/api", interrupt)
                        # Once registered, duplicate registration button is gone.
                        assert row.get_by_role("button", name="登记排队").count() == 0
                        assert page.locator("#workspaceTotals").inner_text() == f"{idx} 项任务"

                    # Authorize the first model explicitly and cancel the fifth model.
                    first_id = installation.SYNTHETIC_CATALOG[0][0]
                    fifth_id = installation.SYNTHETIC_CATALOG[4][0]
                    page.locator(f"#modelCenterPanel [data-model='{first_id}']").get_by_role("button", name="确认授权").click()
                    page.wait_for_selector(
                        f"#modelCenterPanel [data-model='{first_id}'][data-model-state='queued']",
                        timeout=10000,
                    )
                    page.locator(f"#modelCenterPanel [data-model='{fifth_id}']").get_by_role("button", name="撤销排队").click()
                    page.wait_for_selector(
                        f"#modelCenterPanel [data-model='{fifth_id}'][data-model-state='cancelled']",
                        timeout=10000,
                    )

                    # A second view now authorizes a registration still shown as unapproved here.
                    second = installation.catalog_status(core.path)[1]
                    info = installation.inspect(core.path, second["task"])
                    installation.authorize(core, second["task"], fingerprint=info["fingerprint"],
                                           pin=info["pin"], until=info["deadline"], confirmed=True)
                    selector = f"#modelCenterPanel [data-model='{second['model']}']"
                    page.locator(selector + "[data-model-state=waiting_authorization]").get_by_role(
                        "button", name="撤销排队").click()
                    page.wait_for_selector(selector + "[data-model-state=queued]", timeout=10000)
                    page.locator("#connection").filter(has_text="撤销排队未确认").wait_for()
                    assert installation.inspect(core.path, second["task"])["state"] == "queued"
                    page.locator(selector).get_by_role("button", name="撤销排队").click()
                    page.wait_for_selector(selector + "[data-model-state=cancelled]", timeout=10000)

                    # Verify single authoritative ledger and zero legacy DBs.
                    dbs = {f.name for f in core.path.parent.glob("*.sqlite3")}
                    assert "tasks.sqlite3" in dbs and dbs.isdisjoint(inspection.LEGACY)
                    assert len(inspection.jobs(core.path, installs_only=True)) == 5
                    ctx.close()
                finally:
                    browser.close()
    print("B2_MODEL_CENTER_BROWSER_OK")


if __name__ == "__main__":
    main()
