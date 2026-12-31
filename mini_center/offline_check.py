"""Full Studio frontend using intercepted requests, with synthetic projects only."""
from pathlib import Path
import json
import tempfile

from cognitive_os.studio import Studio
from cognitive_os.studio_server import _local_dispatch
from init_instance import initialize
from . import attach, TARGETS, bundle
from .launch import demo


def main(*, versions=False, delivery=False):
    from playwright.sync_api import sync_playwright, expect
    assets = Path(__file__).resolve().parents[1] / "cognitive_os"
    base = "https://studio.invalid"
    errors = []
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as driver:
        config = initialize(Path(tmp) / "demo")
        app = Studio(config)
        other = app.project("同名示例")
        project = app.project("同名示例")
        desk = attach(app, config)
        held = []
        if versions:
            desk.save(project, 0, "catalog", "blue")
        for target in TARGETS:
            desk.packs.change("install", target)
            desk.allow(project, target, 60, expected=int(versions))

        def intercept(route):
            req = route.request
            for uri, name in (("/", "studio.html"), ("/studio.js", "studio.js"), ("/studio.css", "studio.css")):
                if req.url == base + uri and req.method == "GET":
                    return route.fulfill(path=assets / name)
            if req.url == base + "/api" and req.method == "POST":
                msg = req.post_data_json
                action = msg["action"]
                if action in ("snapshot", "diagnostics", "miniExport"):
                    try:
                        result = {} if action == "diagnostics" else _local_dispatch(app, action, msg["args"])
                        if delivery and action == "miniExport" and msg["args"]["revision"] == "0":
                            if msg["args"]["target"] == "wechat":
                                result["data"] = "YWJj"
                            else:
                                held.append((route, result))
                                return
                        return route.fulfill(body=json.dumps(result), content_type="application/json")
                    except ValueError:
                        return route.fulfill(status=400, json={"error": "邀请已失效"})
            errors.append("unexpected request")
            route.abort()

        browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
        try:
            page = browser.new_page(service_workers="block")
            page.set_default_timeout(5000)
            page.route("**/*", intercept)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/#offline")
            card = page.locator("#miniCenter")
            expect(card.locator("button")).to_have_count(2)
            if delivery:
                downloads = []
                page.on("download", lambda d: downloads.append(d))
                card.get_by_text("下载微信工程").click()
                expect(page.locator("#status")).to_contain_text("工程校验失败")
                page.evaluate("""() => {
                    const b = document.querySelector('#miniCenter button');
                    window.oldClick = b.onclick();
                }""")
                for _ in range(50):
                    if held:
                        break
                    page.wait_for_timeout(20)
                route, result = held.pop()
                desk.save(project, 0, "catalog", "blue")
                desk.allow(project, "douyin", 60, expected=1)
                page.evaluate("refresh()")
                expect(card).to_contain_text("商品目录 · 蓝色 · v1")
                route.fulfill(json=result)
                page.evaluate("window.oldClick")
                assert not downloads
                with page.expect_download() as pending:
                    card.get_by_text("下载抖音工程").click()
                assert pending.value.path().read_bytes() == bundle("douyin", "catalog", "blue")
                assert len(downloads) == 1 and not errors, errors
                print("Corrupt ZIP and superseded response blocked, new grant downloaded")
                return
            if versions:
                changed = attach(Studio(config), config)
                downloads = []
                page.on("download", lambda d: downloads.append(d))
                page.set_viewport_size({"width": 320, "height": 650})
                expect(card).to_contain_text("商品目录 · 蓝色 · v1")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                changed.save(project, 1, "booking", "jade")
                changed.restore(project, 2, 1)
                card.get_by_text("下载微信工程").click()
                expect(page.locator("#status")).to_have_text("邀请已失效")
                expect(card).to_have_count(0)
                assert not downloads
                for target in TARGETS:
                    desk.allow(project, target, 60, expected=3)
                page.reload()
                for target, label in (("wechat", "微信"), ("douyin", "抖音")):
                    with page.expect_download() as pending:
                        card.get_by_text("下载" + label + "工程 · 商品目录 · 蓝色 · v3").click()
                    download = pending.value
                    assert download.suggested_filename == target + "-catalog-blue-v3.zip"
                    assert download.path().read_bytes() == bundle(target, "catalog", "blue")
                assert len(downloads) == 2 and not errors, errors
                print("Offline: stale v1 blocked, restored v3 both downloads verified")
                return
            page.locator("#projects button").nth(1).click()
            expect(card).to_have_count(0)
            page.locator("#projects button").first.click()
            desk.packs.change("disable", "wechat")
            card.get_by_text("下载微信工程").click()
            expect(page.locator("#status")).to_have_text("邀请已失效")
            desk.packs.change("enable", "wechat")
            desk.allow(project, "wechat", 60)
            page.reload()
            for target, label in (("douyin", "抖音"), ("wechat", "微信")):
                with page.expect_download() as pending:
                    card.get_by_text("下载" + label + "工程").click()
                download = pending.value
                assert download.suggested_filename == target + "-demo.zip"
                assert download.path().read_bytes() == bundle(target)
            expect(card).to_have_count(0)
            page.reload()
            expect(page.locator("#projects button")).to_have_count(2)
            expect(card).to_have_count(0)
            assert other != project and not app.snapshot()["tasks"] and not errors, errors
            with demo(["douyin"]) as app:
                page.set_viewport_size({"width": 320, "height": 650})
                page.reload()
                expect(card.get_by_text("下载抖音工程")).to_be_visible()
                expect(page.locator("#compose")).to_be_hidden()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                with page.expect_download() as pending:
                    card.get_by_text("下载抖音工程").click()
                assert pending.value.path().read_bytes() == bundle("douyin")
                expect(card).to_contain_text("已无待下载工程")
                assert not errors, errors
            print("Offline Studio: project switch, disable, reissue, both downloads and reload passed")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
