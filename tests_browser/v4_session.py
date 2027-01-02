"""Manual selection and stop while a disposable local calculation is in progress."""
from contextlib import ExitStack
import json
import os
from threading import Event
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import local
from cognitive_os.task_core.nodes import Principal
from cognitive_os.task_core.owner_session import OwnerSession
from tests.test_v4_continuation import Continuation


def main():
    with ExitStack() as stack, sync_playwright() as pw:
        env = Continuation()
        stack.callback(env.doCleanups)
        env.setUp()
        items = env.ready_batch()
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 840})
            page.goto(env.origin + "#" + env.key)
            expect(page.get_by_label("被减数")).to_be_visible()
            panel = page.locator("#ownerSession")
            expect(panel).to_have_count(0)
            owner = stack.enter_context(OwnerSession(env.core.path, revision="f"*40,
                                        principal=Principal("test", "local", max_budget_units=2)))
            env.http.remote_access.app.owner_session = owner
            started, release = Event(), Event()
            calculate = local.calculate

            def delayed(data):
                started.set()
                assert release.wait(30)
                return calculate(data)

            def click(label):
                panel.get_by_role("button", name=label).click()

            page.reload()
            panel.get_by_text("核对本机接力包", exact=True).click()
            click("查看当前摘要")
            expect(panel).to_contain_text("续领候选 4")
            expect(panel.get_by_text("临时许可不随包转交", exact=False)).to_be_visible()
            token = panel.get_by_label("默认接力包摘要")
            saved = token.input_value()
            assert len(saved) == 64 and owner._current is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.reload()
            panel.get_by_text("核对本机接力包", exact=True).click()
            token.fill(saved)
            click("核对已有摘要")
            expect(panel).to_contain_text("本次核对一致")
            with patch.object(local, "pin", return_value="0"*64):
                with page.expect_download() as stale:
                    click("下载接力摘要")
                assert stale.value.path().read_bytes() == saved.encode()
                expect(panel).to_contain_text("续领候选从 4 项变为 0 项")
                expect(panel).to_contain_text("待授权 4")
                expect(panel).not_to_contain_text("续领候选 4")
            with page.expect_download() as refreshed:
                click("下载接力摘要")
            assert refreshed.value.path().read_bytes() == saved.encode()
            expect(panel).to_contain_text("续领候选从 0 项变为 4 项")
            expect(panel).to_contain_text("待授权 0")
            assert owner._current is None and page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            token.fill("0"*64)
            expect(panel).not_to_contain_text("本次核对一致")
            click("核对已有摘要")
            expect(panel).to_contain_text("接力包未能核对")
            assert owner._current is None

            with patch("cognitive_os.task_core.session_panel.PAGE_SIZE", 3):
                page.reload()
                click("查看可续领计算")
                checks = panel.get_by_role("checkbox")
                expect(checks).to_have_count(3)
                checks.first.check()
                click("下一页计算")
                expect(panel).to_contain_text("第 2/2 页，共 4 项")
                expect(checks).to_have_count(1)
                expect(panel).to_contain_text(items[-1]["task"])
                assert not checks.first.is_checked()
                click("上一页计算")
                expect(checks).to_have_count(3)
                assert not checks.first.is_checked() and owner._current is None

            with patch.object(local, "calculate", delayed):
                try:
                    page.reload()
                    click("查看可续领计算")
                    checks = panel.get_by_role("checkbox")
                    expect(checks).to_have_count(4)
                    assert not checks.first.is_checked()
                    expect(panel).to_contain_text("本页最早到期")
                    expect(panel).to_contain_text("已选 0 项，本页还可选 2 项")
                    panel.get_by_text("本页多项计算何时有足够预算？", exact=True).press("Enter")
                    expect(panel).to_contain_text("当前预算可覆盖 2 项")
                    expect(panel).to_contain_text("超过 2 项需分批重新核对")
                    for i in range(3):
                        checks.nth(i).check()
                    expect(panel).to_contain_text("已选 3 项，超出预算 1 项")
                    click("续领所选计算")
                    expect(panel).to_contain_text("不要超过剩余预算")
                    checks.nth(2).uncheck()
                    expect(panel).to_contain_text("已选 2 项，本页还可选 0 项")
                    expect(panel).not_to_contain_text("不要超过剩余预算")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    wakes = []
                    def lose(route):
                        args = route.request.post_data_json.get("args", {})
                        if args.get("operation") != "wake":
                            route.continue_()
                            return
                        wakes.append(args)
                        assert route.fetch().ok
                        route.abort()
                    page.route("**/api", lose)
                    page.once("dialog", lambda d: d.accept())
                    click("续领所选计算")
                    expect(page.locator("#connection")).to_contain_text("已找回同一批勾选记录，未重发")
                    assert len(wakes) == 1
                    page.unroute("**/api", lose)
                    assert started.wait(8)
                    expect(panel).to_contain_text("正在处理选中任务")
                    click("核对最近一批状态")
                    expect(panel).to_contain_text(items[0]["task"] + " · 运行中")
                    expect(panel).to_contain_text(items[1]["task"] + " · 已排队")
                    page.reload()
                    page.get_by_label("被减数").fill("74")
                    commands = []

                    def stop_loss(route):
                        args = route.request.post_data_json.get("args", {})
                        commands.append(args.get("operation"))
                        if args.get("operation") == "stop":
                            if commands.count("stop") == 2:
                                assert route.fetch().ok
                            route.abort()
                        else:
                            route.continue_()

                    page.route("**/api", stop_loss)
                    page.once("dialog", lambda d: d.accept())
                    click("停止本次管家会话")
                    expect(panel).to_contain_text("未确认停止")
                    assert not owner.status()["stopped"] and commands == ["stop", "status"]
                    page.once("dialog", lambda d: d.accept())
                    click("停止本次管家会话")
                    expect(panel).to_contain_text("会话已停止")
                    expect(panel).to_contain_text("已核对同一会话停止后续派发，未重发")
                    assert commands == ["stop", "status"] * 2
                    page.unroute("**/api", stop_loss)
                    expect(page.get_by_label("被减数")).to_have_value("74")
                    expect(panel).to_be_focused()
                    click("返回工作台目录")
                    back = page.get_by_role("button", name="核对已停管家会话")
                    expect(back).to_be_focused()
                    back.press("Enter")
                    expect(panel).to_be_focused()
                finally:
                    release.set()
                result = owner._current.result(timeout=10)
                assert result["review"] == [items[0]["task"]] and result["reason"] == "stopped"
            page.reload()
            expect(panel).to_contain_text("会话已停止")
            expect(panel.get_by_role("button")).to_have_text(["返回工作台目录", "核对最近一批状态"])
            click("核对最近一批状态")
            expect(panel).to_contain_text("最近勾选 2 项")
            expect(panel).to_contain_text(items[0]["task"] + " · 待验收")
            expect(panel).to_contain_text(items[1]["task"] + " · 已排队")
            expect(panel).not_to_contain_text(items[2]["task"])
            expect(panel.get_by_text("勾选时授权第 1 版 · 当前第 1 版", exact=True)).to_have_count(2)
            env.core.authorize("owner", items[1]["task"], local.NODE, local.pin(), env.until)
            click("定位批次原单 " + items[1]["task"][:8])
            expect(panel).to_contain_text("批次或原单状态无法确认")
            click("核对最近一批状态")
            expect(panel).to_contain_text("勾选时授权第 1 版 · 当前第 2 版 · 授权已更新")
            assert env.core.status("owner", items[1]["task"])["current_attempt"] is None
            page.get_by_label("被减数").fill("73")
            for item in items[:2]:
                panel.get_by_role("button", name="定位批次原单 " + item["task"][:8]).press("Enter")
                expect(page.locator('[data-calculation="' + item["task"] + '"]')).to_be_focused()
            expect(page.get_by_label("被减数")).to_have_value("73")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            expect(page.locator("#workbenchMenu").get_by_role("button", name="本机计算管家")).to_have_count(0)
            page.locator("#workbenchMenu").get_by_role("button", name="核对已停管家会话").press("Enter")
            expect(panel).to_be_focused()
            panel.get_by_text("核对本机接力包", exact=True).click()
            click("查看当前摘要")
            expect(panel).to_contain_text("待验收 1")
            expect(panel.get_by_role("button", name="查看可续领计算")).to_have_count(0)
            current = token.input_value()
            assert current != saved
            with page.expect_download() as download:
                click("下载接力摘要")
            checkpoint = download.value.path().read_bytes()
            assert checkpoint == current.encode() and len(checkpoint) == 64
            expect(page.locator("[data-state=review]")).to_have_count(1)
            expect(page.locator("[data-state=queued]")).to_have_count(3)
            assert not env.core.resources("owner")
            panel.get_by_text("跨会话查勾选清单", exact=True).click()
            page.once("dialog", lambda d: d.accept())
            with page.expect_download() as copy:
                click("下载最近勾选清单")
            refs = copy.value.path().read_bytes()
            assert json.loads(refs)["tasks"] == [item["task"] for item in items[:2]]
            assert set(json.loads(refs)) == {"schema", "tasks", "digest"}
            page.once("dialog", lambda d: d.accept())
            with page.expect_download() as versioned:
                click("下载含授权版本的清单")
            detail = versioned.value.path().read_bytes()
            assert json.loads(detail)["revisions"] == [1, 1]
            assert set(json.loads(detail)) == {"schema", "tasks", "digest", "revisions"}
            # A new host session for the same principal inherits the prior charge.
            env.http.remote_access.app.owner_session = stack.enter_context(OwnerSession(
                env.core.path, revision="f"*40, principal=Principal("test", "local", max_budget_units=1)))
            click("定位批次原单 " + items[1]["task"][:8])
            expect(panel).to_contain_text("批次或原单状态无法确认")
            expect(page.get_by_label("被减数")).to_have_value("73")
            click("下载接力摘要")
            expect(panel).to_contain_text("未能复核最新接力包，未下载")
            page.reload()
            panel.get_by_text("核对本机接力包", exact=True).click()
            panel.get_by_text("跨会话查勾选清单", exact=True).click()
            picker = panel.get_by_label("选择勾选清单")
            before = env.core.path.read_bytes()
            picker.set_input_files(dict(name="detail.json", mimeType="application/json", buffer=detail))
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单所列授权第 1 版 · 当前第 2 版 · 授权已更新")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            edited = detail.replace(b'"revisions":[1,1]', b'"revisions":[1,2]')
            assert edited != detail
            picker.set_input_files(dict(name="changed.json", mimeType="application/json", buffer=edited))
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单无法核对")
            picker.set_input_files(dict(name="refs.json", mimeType="application/json", buffer=refs))
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单原单 2 项")
            expect(panel).to_contain_text("清单未记录勾选时授权版本 · 当前第 2 版")
            expect(panel).to_contain_text(items[0]["task"] + " · 待验收")
            expect(panel).to_contain_text(items[1]["task"] + " · 已排队")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_label("被减数").fill("32")
            jump = panel.get_by_role("button", name="定位清单原单 " + items[1]["task"][:8])
            jump.press("Enter")
            target = page.locator('[data-calculation="' + items[1]["task"] + '"]')
            expect(target).to_be_focused()
            target.get_by_role("button", name="返回清单核对结果").press("Enter")
            expect(jump).to_be_focused()
            expect(page.get_by_label("被减数")).to_have_value("32")
            bad = refs.replace(items[0]["task"].encode(), items[2]["task"].encode())
            picker.set_input_files(dict(name="bad.json", mimeType="application/json", buffer=bad))
            expect(panel).not_to_contain_text("清单原单 2 项")
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单无法核对")
            assert before == env.core.path.read_bytes()
            panel.get_by_text("跨会话查勾选清单", exact=True).click()
            token.fill(checkpoint.decode())
            click("核对已有摘要")
            expect(panel).to_contain_text("本次核对一致")
            click("查看可续领计算")
            expect(panel.get_by_role("button", name="核对最近一批状态")).to_have_count(0)
            expect(panel).to_contain_text("宿主预算已用完。若无新增消耗，预计")
            panel.get_by_text("本页多项计算何时有足够预算？", exact=True).press("Enter")
            expect(panel).to_contain_text("秒后预算可覆盖 1 项")
            expect(panel).to_contain_text("不会自动重试")
            expect(panel).to_contain_text("本页最早到期")
            expect(panel).to_contain_text("未列入候选的任务 · 待验收 1")
            page.get_by_label("被减数").fill("83")
            click("核对未入选原因")
            expect(panel).to_contain_text("待验收 · " + items[0]["task"])
            panel.get_by_role("button", name="定位未入选原单 " + items[0]["task"][:8]).press("Enter")
            expect(page.locator('[data-calculation="' + items[0]["task"] + '"]')).to_be_focused()
            expect(page.get_by_label("被减数")).to_have_value("83")
            with patch("cognitive_os.task_core.session_panel.PAGE_SIZE", 2):
                click("核对未入选原因")
                expect(panel).to_contain_text("预览或原单未能核对")
                click("查看可续领计算")
                expect(panel).to_contain_text("任务可能先到期")
                expect(panel).to_contain_text("第 1/2 页，共 3 项")
                expect(panel).not_to_contain_text(items[3]["task"])
                click("下一页计算")
                expect(panel).to_contain_text(items[3]["task"])
                expect(panel.get_by_role("button", name="续领所选计算")).to_have_count(0)
                assert env.http.remote_access.app.owner_session._current is None
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            expect(panel.get_by_role("checkbox")).to_have_count(0)
            expect(page.locator("[data-state=queued]")).to_have_count(3)
            expect(token).to_be_visible()
            click("查看当前摘要")
            def check_page(name):
                page.once("dialog", lambda d: d.accept())
                panel.get_by_role("button", name=name).press("Enter")
            check_page("核对失败和撤销证据")
            expect(panel).to_contain_text("没有失败或撤销任务")
            panel.get_by_text("跨会话查勾选清单", exact=True).click()
            picker.set_input_files(dict(name="refs.json", mimeType="application/json", buffer=refs))
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单未记录勾选时授权版本 · 当前第 2 版")
            env.core.authorize("owner", items[1]["task"], local.NODE, local.pin(), env.until)
            jump.press("Enter")
            expect(panel).to_contain_text("清单或原单状态无法确认")
            expect(target).not_to_be_focused()
            click("只读核对清单原单")
            expect(panel).to_contain_text("清单未记录勾选时授权版本 · 当前第 3 版")
            assert env.core.status("owner", items[1]["task"])["current_attempt"] is None
            env.core.cancel("owner", items[0]["task"])
            env.core.cancel("owner", items[1]["task"])
            check_page("核对失败和撤销证据")
            expect(panel).to_contain_text("本页证据未能核对")
            click("查看当前摘要")
            with patch("cognitive_os.task_core.handoff.EVIDENCE_PAGE", 1):
                check_page("核对失败和撤销证据")
                expect(panel).to_contain_text("执行已结束 1")
                expect(panel).to_contain_text("失败与撤销共 2 项")
                check_page("复核下一页证据")
                expect(panel).to_contain_text("未领取 1")
                expect(panel).to_contain_text("第 2/2 页 · 账本及本机凭据 1")
                check_page("复核上一页证据")
                expect(panel).to_contain_text("执行已结束 1")
            expect(page.get_by_label("被减数")).to_have_value("83")
            assert env.http.remote_access.app.owner_session._current is None
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # A stopped replacement cannot prove that the displayed session stopped.
            previous = env.http.remote_access.app.owner_session
            env.http.remote_access.app.owner_session = owner
            page.once("dialog", lambda d: d.accept())
            click("停止本次管家会话")
            expect(panel).to_contain_text("未确认停止")
            expect(panel).not_to_contain_text("会话已停止")
            assert not previous.status()["stopped"] and owner.status()["stopped"]
            env.http.remote_access.app.owner_session = previous
            page.once("dialog", lambda d: d.accept())
            click("停止本次管家会话")
            expect(panel).to_contain_text("会话已停止")
            expect(panel).not_to_contain_text("未确认停止")
            expect(page.get_by_label("被减数")).to_have_value("83")
        finally:
            browser.close()
    print("V4_OWNER_SESSION_BROWSER_OK")


if __name__ == "__main__":
    main()
