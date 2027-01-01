"""Real file input and download, no persistent user instance."""
from contextlib import ExitStack
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize
from tests.test_v4_csv import DATA


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "lab")
        core = Core(config, "owner")
        core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        http, url, _, _ = stack.enter_context(ship.workspaces(config.parent, root, remote_port=0,
                                                               observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            context = browser.new_context(viewport={"width": 320, "height": 820})
            page = context.new_page()
            page.goto(url)
            panel = page.locator("#documentPanel")

            def click(label):
                panel.get_by_role("button", name=label, exact=True).click()

            source = root / "sample.csv"
            source.write_bytes(DATA.encode())
            panel.get_by_label("选择文件").set_input_files(source)
            panel.get_by_label("来源代号").fill("totals")
            for label in ("登记资料", "授权本机解析", "执行解析", "预览解析结果"):
                click(label)
            panel.get_by_label("独立核对条数").fill("7")
            click("确认收录")
            panel.locator("[data-doc-state=accepted]").wait_for()
            page.reload()
            query = panel.get_by_label("检索已验收资料")
            query.fill('", "')
            click("检索原文")
            results = panel.locator("#citationResults")
            expect(results).to_contain_text("没有匹配的已验收资料")
            query.fill("9007199254740993")
            click("检索原文")
            expect(results).to_contain_text("匹配第 2 列 · 9007199254740993")
            click("核对原件")
            expect(results).to_contain_text(digest(DATA.encode()))
            query.fill("")
            panel.get_by_text("按列精确查值", exact=True).click()
            panel.get_by_label("查找列名").fill("id")
            panel.get_by_label("返回列名").fill("amount")
            key = panel.get_by_label("查找值")
            key.fill("x,y")
            click("查询单元格")
            expect(panel).to_contain_text("匹配 2 条，无法确定唯一值")
            key.fill("missing")
            expect(panel).not_to_contain_text("无法确定唯一值")
            click("查询单元格")
            expect(panel).to_contain_text("单元格为空")
            expect(panel).to_contain_text("原件逻辑记录 7 · 第 2 列")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            click("按 ID 汇总金额")
            expect(panel).to_contain_text("missing · 已知合计 未知")
            expect(panel).to_contain_text("z · 已知合计 0 · 缺失 1 / 3")
            panel.get_by_text("x,y · 已知合计 9007199254740995", exact=False).click()
            expect(panel.get_by_text("原件逻辑记录 2、3")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            with page.expect_download() as download:
                click("下载汇总 JSON")
            raw = download.value.path().read_bytes()
            expect(panel).to_contain_text(digest(raw))
            result = json.loads(raw)
            assert result["rows"][1]["known_sum"] == "9007199254740995"
            assert result["content_digest"] == digest(DATA.encode()) == digest(source.read_bytes())
            assert result["task"] == panel.locator("[data-doc-state=accepted]").get_attribute("data-document")
            attempts = []
            def observe(request):
                if request.method == "POST" and request.url.endswith("/api"):
                    op = request.post_data_json["args"].get("operation")
                    if op in ("result_save", "result_withdraw", "result_restore"):
                        attempts.append(op)
            page.on("request", observe)

            def lose(route):
                assert route.fetch().ok
                route.abort()

            page.route("**/api", lose, times=1)
            click("保存为成果版本")
            expect(page.locator("#connection")).to_contain_text("已回查保存结果")
            version = panel.locator("[data-result-id]")
            expect(version).to_contain_text("第 1 版")
            page.reload()
            with page.expect_download() as saved:
                click("下载此版")
            data = saved.value.path().read_bytes()
            assert json.loads(data)["report"] == result
            assert digest(data) == version.get_attribute("data-result-id")
            first_id = digest(data)

            def choose(row, content):
                row.get_by_label("选择汇总版本副本").set_input_files(
                    dict(name="local-copy.json", mimeType="application/json", buffer=content))

            version.get_by_text("核对本版汇总副本").press("Enter")
            click("按已保存版本核对")
            expect(version).to_contain_text("请先选择非空")
            reads = []
            def track(req):
                if req.url.endswith("/api") and req.method == "POST":
                    reads.append(req.post_data_json["args"])
            page.on("request", track)
            choose(version, data)
            version.get_by_role("button", name="按已保存版本核对").press("Enter")
            expect(version).to_contain_text("副本与第 1 版逐字节一致")
            choose(version, b"x" + data[1:])
            expect(version).not_to_contain_text("逐字节一致")
            click("按已保存版本核对")
            expect(version).to_contain_text("副本不一致")
            page.remove_listener("request", track)
            assert reads == [dict(operation="result_download", id=first_id)] * 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            until = int(time.time()) + 600
            updated = DATA.replace("9007199254740993", "-8") + "".join(f"行{i},2\n" for i in range(20))
            item = docs.submit(core, "a"*32, kind="csv", content_bytes=updated.encode(),
                               deadline=until, source_label="updated", retention="long_term")
            docs.authorize(core, item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                           until=until, confirmed=True)
            ready = docs.execute(core, item["task"])
            docs.review(core, item["task"], attempt=ready["attempt"], artifact_digest=ready["artifact_digest"],
                        expected_units=ready["unit_count"], accept=True, confirmed=True)
            totals = docs.command(core.path, dict(operation="csv_totals", task=item["task"],
                                  input_hash=item["input_hash"], artifact_digest=ready["artifact_digest"]))
            second = docs.command(core.path, dict(operation="result_save", task=item["task"], previous=first_id,
                                  report_digest=totals["digest"], confirmed=True))
            page.reload()
            version = panel.locator('[data-result-id="' + second["id"] + '"]')
            compare = panel.locator("#resultComparison")
            compare.locator("summary").press("Enter")
            expect(compare.get_by_label("对照旧版")).to_have_value(first_id)
            compare.get_by_text("核对汇总变化").press("Enter")
            expect(compare).to_contain_text("差额 -9007199254741001")
            expect(compare).to_contain_text("汇总变化 21 组 · 相同 2 组")
            compare.get_by_text("下一页变化").press("Enter")
            expect(compare.get_by_text("第 2 页", exact=False)).to_be_focused()
            expect(compare).to_contain_text("差额 未计算")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            compare.get_by_text("上一页变化").press("Enter")
            expect(compare).to_contain_text("差额 -9007199254741001")
            compare.locator("summary").press("Enter")
            expect(compare).not_to_contain_text("差额")
            stale = page.context.new_page()
            stale.goto(url)
            stale_row = stale.locator('[data-result-id="' + second["id"] + '"]')
            stale_row.get_by_text("核对本版汇总副本").click()
            choose(stale_row, data)
            page.once("dialog", lambda d: d.dismiss())
            version.get_by_text("撤回此版").click()
            expect(version).to_contain_text("最新版")
            page.once("dialog", lambda d: d.accept())
            page.route("**/api", lose, times=1)
            version.get_by_text("撤回此版").click()
            expect(page.locator("#connection")).to_contain_text("已回查撤回状态")
            stale_row.get_by_role("button", name="按已保存版本核对").click()
            expect(stale_row).to_contain_text("未能核对，请检查文件或版本撤回状态")
            stale.close()
            expect(version).to_contain_text("已撤回")
            page.reload()
            expect(version).to_contain_text("已撤回")
            expect(compare).to_have_count(0)
            expect(version.get_by_role("button")).to_have_count(0)
            page.once("dialog", lambda d: d.accept())
            page.route("**/api", lose, times=1)
            click("沿用此版另存新版")
            expect(page.locator("#connection")).to_contain_text("已回查另存结果")
            assert attempts == ["result_save", "result_withdraw", "result_restore"]
            page.remove_listener("request", observe)
            expect(panel).to_contain_text("第 3 版")
            page.reload()
            latest = panel.locator("[data-result-id]").filter(has_text="第 3 版")
            expect(latest).to_contain_text("取自第 1 版")
            compare.locator("summary").click()
            click("核对汇总变化")
            expect(compare).to_contain_text("第 1 版 → 第 3 版 · 汇总变化 0 组 · 相同 3 组")
            compare.locator("summary").click()
            library = panel.locator("#documentIndex")
            library.locator("summary").first.click()
            library.get_by_label("代号、版本或任务编号").fill(item["task"])
            expect(library).to_contain_text("匹配资料 1 项")
            library.get_by_role("button", name="定位资料任务").click()
            expect(panel.locator('[data-document="' + item["task"] + '"]')).to_be_focused()
            library.get_by_text("关联记录与成果 · 1").click()
            library.get_by_role("button", name="定位成果第 2 版 · 已撤回").click()
            expect(version).to_be_focused()
            library.locator("summary").first.click()
            with page.expect_download() as restored:
                latest.get_by_text("下载此版").click()
            assert json.loads(restored.value.path().read_bytes())["report"] == result
            latest.get_by_text("核对本版汇总副本").click()
            choose(latest, data)
            latest.get_by_role("button", name="按已保存版本核对").click()
            expect(latest).to_contain_text("副本不一致")
            choose(latest, restored.value.path().read_bytes())
            latest.get_by_role("button", name="按已保存版本核对").click()
            expect(latest).to_contain_text("副本与第 3 版逐字节一致")
            expect(version.get_by_role("button")).to_have_count(0)
            expect(panel.get_by_role("button", name="下载已收录原件")).to_have_count(2)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            source.write_text('id,amount\n"broken', encoding="utf-8")
            panel.get_by_label("选择文件").set_input_files(source)
            panel.get_by_label("来源代号").fill("incomplete")
            for label in ("登记资料", "授权本机解析", "执行解析"):
                click(label)
            failed = panel.locator("[data-doc-state=failed]")
            expect(failed).to_contain_text("解析进程已退出，未收录")
            expect(failed.get_by_role("button")).to_have_count(0)
            assert not core.resources("owner")
            until = int(time.time()) + 600
            item = docs.submit(core, "d"*32, kind="csv", content_bytes=DATA.encode(),
                               deadline=until, source_label="previous")
            core.authorize("owner", item["task"], docs.NODE, "1"*64, until)
            page.reload()
            expect(panel).to_contain_text("解析器已更新")
            expect(panel.get_by_role("button", name="执行解析", exact=True)).to_have_count(0)
            page.once("dialog", lambda d: d.dismiss())
            click("重新授权本机解析")
            assert core.status("owner", item["task"])["revision"] == 1
            page.once("dialog", lambda d: d.accept())
            click("重新授权本机解析")
            execute = panel.get_by_role("button", name="执行解析", exact=True)
            expect(execute).to_be_visible()
            assert core.status("owner", item["task"])["current_attempt"] is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            execute.click()
            expect(panel.locator("[data-doc-state=review]")).to_have_count(1)
            panel.get_by_label("保留方式", exact=True).select_option("pure_delegation")
            panel.get_by_label("来源代号", exact=True).fill("invalid_once")
            panel.get_by_label("选择文件").set_input_files(source)
            click("登记资料")
            invalid = panel.locator("[data-document]").filter(has_text="invalid_once")
            for label in ("授权本机解析", "执行解析"):
                invalid.get_by_role("button", name=label, exact=True).click()
            page.once("dialog", lambda d: d.accept())
            invalid.get_by_role("button", name="清除未解析原件").click()
            expect(invalid).to_contain_text("拒收内容已清场")
            page.reload()
            expect(invalid).to_contain_text("拒收内容已清场")
            expect(invalid.get_by_role("button")).to_have_count(0)
        finally:
            browser.close()
        stack.close()
        from cognitive_os import instance_archive
        archive = root / "cleaned"
        anchor = instance_archive.build(config.parent, archive)
        instance_archive.build(archive, root / "restored", anchor)
    print("V4_CSV_BROWSER_OK")


if __name__ == "__main__":
    main()
