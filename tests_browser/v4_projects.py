"""Isolated project lifecycle from browser through verified file export."""
from contextlib import ExitStack
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu, digest
from init_instance import initialize


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "projects")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        http, url, _, _ = stack.enter_context(ship.workspaces(config.parent, root, remote_port=0,
                                                              observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.goto(url)
            picker = page.locator("#projectPicker")

            def click(label):
                page.get_by_role("button", name=label, exact=True).click()

            click("新建计算项目")
            expect(picker).to_have_attribute("data-project-state", "open")
            original = picker.get_attribute("data-project")
            page.get_by_label("被减数").fill("0080")
            page.get_by_label("减数", exact=True).fill("33")
            click("提交差值计算")
            for state, action in (("waiting_authorization", "确认授权一次"), ("queued", "执行已授权计算"),
                                  ("review", "确认验收")):
                page.locator(f"[data-state={state}]").wait_for()
                assert picker.get_by_text("核对并结项").count() == 0
                if state == "waiting_authorization":
                    with patch("cognitive_os.task_core.local.pin", return_value="f"*64):
                        click("核对计算")
                        click(action)
                        page.locator("[data-state=queued]").wait_for()
                    continue
                click("核对计算")
                if state == "queued":
                    expect(page.get_by_text("本机计算程序已换版", exact=True)).to_be_visible()
                    assert not page.get_by_role("button", name=action).count()
                    page.once("dialog", lambda dialog: dialog.dismiss())
                    click("重新授权本次计算")
                    page.once("dialog", lambda dialog: dialog.accept())
                    click("重新授权本次计算")
                    expect(page.get_by_role("button", name="重新授权本次计算")).to_have_count(0)
                    click("核对计算")
                if state == "review":
                    page.get_by_label("独立核算的预期值").fill("47")
                click(action)
            page.locator("[data-state=accepted]").wait_for()
            timing = page.locator("#attemptTiming")
            timing.locator("summary").click()
            expect(timing).to_contain_text("毫秒")
            expect(timing).to_contain_text("已交回结果")
            expect(timing).to_contain_text("当前已验收")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            closings = []
            def lose(route):
                payload = route.request.post_data_json
                if payload["args"].get("operation") != "close_project":
                    route.continue_()
                    return
                closings.append(payload["args"])
                if len(closings) == 2:
                    assert route.fetch().ok
                route.abort()
            page.route("**/api", lose)
            page.once("dialog", lambda dialog: dialog.accept())
            click("核对并结项")
            expect(page.locator("#connection")).to_contain_text("结项未确认")
            expect(picker).to_have_attribute("data-project-state", "open")
            assert len(closings) == 1
            page.once("dialog", lambda dialog: dialog.accept())
            click("核对并结项")
            expect(picker).to_have_attribute("data-project-state", "closed")
            expect(page.locator("#connection")).to_contain_text("确认已结项，未重发")
            assert len(closings) == 2 and closings[0] == closings[1]
            page.unroute("**/api", lose)
            assert not page.locator("#cpuPanel").count()
            click("新建计算项目")
            expect(picker).to_have_attribute("data-project-state", "open")
            assert picker.get_attribute("data-project") != original
            assert not page.locator("[data-state=accepted]").count()
            second = picker.get_attribute("data-project")
            page.get_by_label("被减数").fill("57")
            click("核对并结项")
            expect(page.locator("#connection")).to_contain_text("未提交")
            picker.locator("#projectResults summary").click()
            search = picker.get_by_label("按项目或任务编号查找")
            search.fill(second)
            expect(picker).to_contain_text("没有匹配")
            search.fill(original)
            assert not picker.get_by_role("button", name="下载已验收结果").count()
            click("定位到原单")
            page.locator('[data-calculation]:focus').wait_for()
            expect(picker).to_have_attribute("data-project", original)
            click("返回全部任务")
            expect(page.get_by_label("被减数")).to_have_value("")
            query = picker.get_by_label("筛选计算项目或所属任务编号")
            state_filter = picker.get_by_label("计算项目状态")
            state_filter.select_option(label="需要处理")
            expect(picker).to_contain_text("有未提交输入")
            expect(picker).to_contain_text("找到 1 个项目")
            state_filter.select_option(label="已结项")
            expect(picker).to_contain_text(original)
            expect(picker).not_to_contain_text(second)
            state_filter.select_option(label="全部项目")
            click("进入项目 " + second[:8])
            expect(page.get_by_label("被减数")).to_have_value("57")
            assert not page.evaluate("JSON.stringify(localStorage).includes('57')")
            click("清空本次输入")
            page.reload()
            click("打开所属项目")
            expect(picker).to_have_attribute("data-project-state", "closed")
            click("核对计算")
            with page.expect_download() as download:
                click("下载已验收结果")
            single = download.value.path().read_bytes()
            data = json.loads(single)
            assert data["project"] == original and data["values"] == [80, 33]
            assert data["result"] == 47 and data["result_sha256"] == digest(b"47")
            assert core.result("owner", data["task"])["digest"] == data["result_sha256"]
            page.set_viewport_size({"width": 320, "height": 800})
            verify = page.get_by_text("核对单项计算副本", exact=True)
            verify.press("Enter")
            file = page.get_by_label("选择单项计算副本")
            observed = []
            def capture(route):
                observed.append(route.request.post_data_json["args"])
                route.continue_()
            page.route("**/api", capture)
            for body, expected in ((single, "单项副本与已验收原单一致"),
                                   (single.replace(original.encode(), b"other"), "单项副本不一致"),
                                   (single + b" ", "单项副本不一致"),
                                   (bytes(4097), "请选择不超过 4 KiB")):
                file.set_input_files(dict(name="copy.json", mimeType="application/json", buffer=body))
                page.get_by_role("button", name="复核单项计算副本").press("Enter")
                expect(page.get_by_text(expected, exact=False)).to_be_visible()
            page.unroute("**/api", capture)
            assert observed == [dict(operation="inspect", task=data["task"], project=original)] * 3
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            verify.press("Enter")
            expect(file).to_have_value("")
            picker.get_by_text("结项成果清单 · 下载与复核", exact=True).click()
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_download() as saved:
                click("下载本页结项清单")
            raw = saved.value.path().read_bytes()
            manifest = json.loads(raw)
            assert manifest["project"] == original and manifest["accepted"] == 1
            assert manifest["results"][0]["task"] == data["task"]
            expect(picker).to_contain_text(digest(raw))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for body, expected in ((raw, "副本与重建结果一致"), (raw+b" ", "副本不一致")):
                picker.get_by_label("选择结项清单副本").set_input_files(
                    dict(name="results.json", mimeType="application/json", buffer=body))
                page.once("dialog", lambda dialog: dialog.accept())
                click("重建并核对本页")
                expect(picker).to_contain_text(expected)
            picker.get_by_label("结项清单页码").fill("2")
            expect(picker).not_to_contain_text("副本不一致")
            page.once("dialog", lambda dialog: dialog.accept())
            click("下载本页结项清单")
            expect(picker).to_contain_text("无法重建清单")
            peers = ["deadbeef" + n*24 for n in "12"]
            for project in peers:
                cpu.command(core.path, dict(operation="create_project", project=project, confirmed=True))
            task = cpu.command(core.path, dict(operation="submit", project=peers[1], request="3"*32,
                                               deadline=int(time.time())+600, values=[6, 4]))["task"]
            page.set_viewport_size({"width": 320, "height": 800})
            page.reload()
            query.fill("DEADBEEF")
            expect(picker).to_contain_text("找到 2 个项目")
            for project in peers:
                expect(picker.get_by_role("button", name="进入项目 " + project, exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            state_filter.select_option(label="待核对结项")
            expect(picker).to_contain_text(peers[0])
            expect(picker).not_to_contain_text(peers[1])
            query.fill(task.upper())
            expect(picker).to_contain_text("没有匹配的计算项目")
            state_filter.select_option(label="需要处理")
            expect(picker).to_contain_text("需处理 1 项")
            picker.get_by_role("button", name="进入项目 " + peers[1]).press("Enter")
            expect(picker).to_have_attribute("data-project", peers[1])
            expect(page.locator("[data-state=waiting_authorization]")).to_have_attribute("data-calculation", task)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            click("返回全部任务")
            click("进入项目 " + peers[0])
            page.get_by_label("被减数").fill("007")
            page.get_by_label("减数", exact=True).fill("3")
            lost = []
            def closed_during_submit(route):
                payload = route.request.post_data_json["args"]
                assert payload["operation"] == "submit" and payload["project"] == peers[0]
                task = route.fetch().json()["task"]
                lost.append(task)
                cpu.command(core.path, dict(operation="cancel", project=peers[0], task=task, confirmed=True))
                project, = (p for p in cpu.command(core.path, dict(operation="projects"))["projects"]
                            if p["project"] == peers[0])
                cpu.command(core.path, dict(operation="close_project", project=peers[0],
                                            seal=project["seal"], confirmed=True))
                route.abort()

            page.route("**/api", closed_during_submit, times=1)
            click("提交差值计算")
            expect(page.locator("#connection")).to_contain_text("刷新只查询")
            page.locator("#overviewRefresh").press("Enter")
            expect(picker).to_have_attribute("data-project-state", "closed")
            copy = picker.get_by_label("结项前的差值输入")
            expect(copy).not_to_be_editable()
            expect(copy).to_have_value("被减数 007\n减数 3")
            before = core.path.read_bytes()
            click("只读核对结项前请求")
            expect(picker).to_contain_text("原单 " + lost[0] + " · 已取消。未重发")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for agree in (False, True):
                page.once("dialog", lambda d: d.accept() if agree else d.dismiss())
                click("清空结项前的本页输入")
                expect(copy).to_have_count(0 if agree else 1)
            click("返回全部任务")
            expect(page.get_by_label("被减数")).to_have_value("")
            assert before == core.path.read_bytes()
            page.get_by_label("被减数").fill("81")
            page.get_by_label("减数", exact=True).fill("4")
            sends = []
            def disconnect(route):
                args = route.request.post_data_json["args"]
                if args.get("operation") != "submit":
                    route.continue_()
                    return
                sends.append(args)
                if len(sends) == 2:
                    assert route.fetch().ok
                route.abort()
            page.route("**/api", disconnect)
            click("提交差值计算")
            click("只读核对本次计算请求")
            expect(page.locator("#cpuPanel")).to_contain_text("查询时未发现这次登记")
            click("提交差值计算")
            expect(page.locator("#connection")).to_contain_text("刷新只查询")
            page.get_by_label("被减数").fill("0081")
            page.locator("#overviewRefresh").press("Enter")
            click("只读核对本次计算请求")
            expect(page.locator("#cpuPanel")).to_contain_text("后续输入已保留，尚未提交")
            expect(page.get_by_label("被减数")).to_have_value("0081")
            assert len(sends) == 2 and sends[0] == sends[1]
            expect(page.get_by_role("button", name="只读核对本次计算请求")).to_have_count(0)
            page.unroute("**/api", disconnect)
        finally:
            browser.close()
    print("V4_PROJECTS_BROWSER_OK")


if __name__ == "__main__":
    main()
