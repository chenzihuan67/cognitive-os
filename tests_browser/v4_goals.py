"""Manual owner goal history in an isolated document workspace."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, current_thread
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core.workspace import CoreWorkspace
from cognitive_os.task_core import Core, document_domain as docs
from init_instance import initialize


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "library")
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
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(7000)
            page.goto(url)
            page.get_by_role("button", name="资料与引用", exact=True).click()
            panel = page.locator("#documentPanel")
            expect(panel).to_be_focused()
            box = panel.locator("#ownerGoals")
            box.locator("summary").first.click()
            box.get_by_label("新目标").fill("读两份资料")
            box.get_by_label("退出条件", exact=True).fill("原件齐全")
            box.get_by_label("登记理由").fill("核对来源")
            box.get_by_role("button", name="登记目标").click()
            expect(page.locator("#connection")).to_contain_text("勾选本人确认")
            box.get_by_label("确认本人登记目标").check()
            sent = []
            changes = []
            impacts = []
            # Count commands delivered by the HTTP server. A browser request
            # event can miss the immediate read following an intercepted abort.
            direct = current_thread()
            handle = CoreWorkspace.local_request

            def capture(workspace, action, payload):
                if current_thread() is not direct and action == "sourceNote":
                    if payload.get("operation") == "goal_exit":
                        impacts.append(payload.get("impact"))
                    if payload.get("operation") in ("goal_edit", "goal_restore", "goal_exit", "goal_check_change"):
                        changes.append(payload["operation"])
                    if payload.get("operation") in ("goal_create", "goal_branch"):
                        sent.append(payload["request"])
                return handle(workspace, action, payload)

            def lose(route):
                assert route.fetch().ok
                route.abort()

            stack.enter_context(patch.object(CoreWorkspace, "local_request", capture))
            page.route("**/api", lose, times=1)
            box.get_by_role("button", name="登记目标").click()
            expect(page.locator("#connection")).to_contain_text("本页保留请求编号")
            consent = box.get_by_label("确认本人登记目标")
            expect(consent).not_to_be_checked()
            consent.check()
            box.get_by_label("新目标").fill("另一个草稿")
            expect(consent).not_to_be_checked()
            box.get_by_role("button", name="只读核对上次登记").press("Enter")
            expect(box).to_contain_text("已核对上次登记，未重发")
            expect(box.get_by_label("新目标")).to_have_value("另一个草稿")
            assert len(sent) == 1
            box.get_by_label("新目标").fill("读两份资料")
            consent.check()
            box.get_by_role("button", name="登记目标").click()
            active = box.locator("[data-goal-state=active]")
            expect(active).to_contain_text("当前目标 · 读两份资料")

            def adjust(reason, button):
                active.get_by_label("调整理由").fill(reason)
                active.get_by_label("确认本人调整此目标").check()
                active.get_by_role("button", name=button).click()

            active.get_by_label("修订目标").fill("读三份资料")
            active.get_by_label("修订退出条件").fill("已完成三份核对")
            page.route("**/api", lambda route: route.abort(), times=1)
            adjust("新增依据", "保存目标修订")
            expect(page.locator("#connection")).to_contain_text("目标变更未确认")
            expect(active.get_by_label("修订目标")).to_have_value("读三份资料")
            expect(active.get_by_label("确认本人调整此目标")).not_to_be_checked()
            changes.clear()
            page.route("**/api", lose, times=1)
            adjust("新增依据", "保存目标修订")
            expect(page.locator("#connection")).to_contain_text("已核对目标第 2 版，后续变更 0 次。未重发")
            expect(active).to_contain_text("当前目标 · 读三份资料")
            expect(active).to_contain_text("目标改为 · 读两份资料")
            expect(active).to_contain_text("退出条件改为 · 原件齐全")
            expect(active).to_contain_text("当时的理由 · 核对来源")
            active.get_by_label("修订目标").fill("未保存的方向")
            page.once("dialog", lambda d: d.dismiss())
            adjust("范围回退", "恢复目标与退出条件")
            expect(active.get_by_label("修订目标")).to_have_value("未保存的方向")
            expect(active.get_by_label("确认本人调整此目标")).not_to_be_checked()
            assert changes == ["goal_edit", "goal_check_change"], changes
            page.once("dialog", lambda d: d.accept())
            page.route("**/api", lose, times=1)
            adjust("范围回退", "恢复目标与退出条件")
            expect(page.locator("#connection")).to_contain_text("已核对目标第 3 版，后续变更 0 次。未重发")
            expect(active).to_contain_text("目标历史 · 3 条")
            expect(active.get_by_label("修订退出条件")).to_have_value("原件齐全")
            active.get_by_label("修订目标").fill("核对反例")
            active.get_by_label("修订退出条件").fill("完成复核")
            page.once("dialog", lambda d: d.accept())
            page.route("**/api", lose, times=1)
            adjust("第二方向", "另立独立目标")
            expect(page.locator("#connection")).to_contain_text("本页保留请求编号")
            active.get_by_role("button", name="只读核对上次登记").click()
            expect(active).to_contain_text("已核对上次登记，未重发")
            expect(active).to_contain_text("有效 · 共 1 版")
            assert len(sent) == 3
            page.once("dialog", lambda d: d.accept())
            adjust("第二方向", "另立独立目标")
            expect(active).to_have_count(2)
            assert len(sent) == 4 and sent[0] == sent[1] != sent[2] == sent[3]
            both = active
            active = both.filter(has_text="当前目标 · 读两份资料")
            prompts = []
            def cancel_exit(dialog):
                prompts.append(dialog.message)
                dialog.dismiss()
            page.once("dialog", cancel_exit)
            adjust("核对完毕", "退出目标")
            expect(active.get_by_label("确认本人调整此目标")).not_to_be_checked()
            assert "有效直接分支 1 个" in prompts[0] and "有效记录 0 条" in prompts[0]
            expect(active).to_have_count(1)
            page.once("dialog", lambda d: d.accept())
            page.route("**/api", lose, times=1)
            adjust("核对完毕", "退出目标")
            expect(page.locator("#connection")).to_contain_text("已核对目标第 4 版，后续变更 0 次。未重发")
            assert len(impacts) == 1 and len(impacts[0]["branches"]) == 1 and not impacts[0]["records"]
            assert changes == ["goal_edit", "goal_check_change", "goal_restore", "goal_check_change",
                               "goal_exit", "goal_check_change"], changes
            expect(box.locator("[data-goal-state=retired]")).to_have_count(1)
            page.reload()
            box.locator("summary").first.click()
            box.get_by_text("目标历史 · 4 条").click()
            expect(box.get_by_text("恢复第 1 版", exact=False)).to_be_visible()
            expect(box.get_by_text("已退出 · 读两份资料")).to_be_visible()
            expect(active).to_have_count(0)
            active = both
            expect(active).to_have_count(1)
            expect(active).to_contain_text("分自「读两份资料」第 3 版。原目标已退出")
            expect(active.get_by_label("修订退出条件")).to_have_value("完成复核")
            active.get_by_role("button", name="定位原目标第 3 版").click()
            expect(box.locator("p:focus")).to_contain_text("第 3 版 · 恢复第 1 版")
            box.get_by_role("button", name="定位分支 · 核对反例 · 有效").click()
            expect(active).to_be_focused()
            finder = box.locator("#goalFinder")
            finder.locator("summary").click()
            query = finder.get_by_label("目标关键词")
            query.fill("三份核对")
            expect(finder).to_contain_text("匹配 0 个版本")
            finder.get_by_label("目标版本范围").select_option("history")
            expect(finder).to_contain_text("退出条件匹配")
            finder.get_by_label("目标现状").select_option("active")
            expect(finder).to_contain_text("匹配 0 个版本")
            finder.get_by_label("目标现状").select_option("retired")
            query.fill("新增依据")
            finder.get_by_role("button", name="已退出 · 读三份资料 · 第 2 版 · 理由匹配").press("Enter")
            expect(box.locator("p:focus")).to_contain_text("第 2 版 · 修订")
            expect(active.get_by_label("修订退出条件")).to_have_value("完成复核")
            page.once("dialog", lambda d: d.accept())
            adjust("第二方向结束", "退出目标")
            expect(box.locator("[data-goal-state=retired]")).to_have_count(2)
            app = CoreWorkspace(core.path)
            for index in range(11):
                app.local_request("sourceNote", dict(operation="goal_create", confirmed=True,
                    content=f"阅读 Book {index}", exit_rule="已读\r\n做笔记" if index == 6 else "已读", reason="复读"))
            page.reload()
            box.locator("summary").first.click()
            finder.locator("summary").click()
            query.fill("book")
            expect(finder).to_contain_text("匹配 11 个版本")
            finder.get_by_role("button", name="下一页目标").click()
            expect(finder).to_contain_text("第 2/2 页")
            expect(finder.get_by_role("button", name="目标匹配")).to_have_count(1)
            query.fill("")
            expect(finder).to_contain_text("匹配 13 个版本 · 第 1/2 页")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            title = "保留完整方向" * 9
            goal = app.local_request("sourceNote", dict(operation="goal_create", confirmed=True,
                content=title, exit_rule="第一批", reason="起点"))
            for text, rule in ((title + "第二版", "第二批"), (title, "第二批")):
                goal = app.local_request("sourceNote", dict(operation="goal_edit", id=goal["id"],
                    expected=goal["entry_digest"], confirmed=True, content=text, exit_rule=rule, reason="调整"))
            page.set_viewport_size({"width":320, "height":840})
            page.reload()
            box.locator("summary").first.click()
            active = both.filter(has_text="当前目标 · " + title)
            expect(active).to_contain_text("目标不变 · " + title)
            expect(active).to_contain_text("退出条件改为 · 第一批")
            consent = active.get_by_label("确认本人调整此目标")
            consent.check()
            active.get_by_label("目标旧版").select_option("2")
            expect(consent).not_to_be_checked()
            expect(active).to_contain_text("退出条件不变 · 第二批")
            expect(active).to_contain_text("目标改为 · " + title + "第二版")
            active.get_by_label("修订退出条件").fill("未提交的条件")
            page.once("dialog", cancel_exit)
            adjust("核对退出", "退出目标")
            assert "未保存" in prompts[-1]
            expect(active.get_by_label("修订退出条件")).to_have_value("未提交的条件")
            consent.check()
            box.get_by_label("新目标", exact=True).fill("异步登记")
            box.get_by_label("退出条件", exact=True).fill("核对完成")
            box.get_by_label("登记理由", exact=True).fill("另一条")
            box.get_by_label("确认本人登记目标").check()
            page.route("**/api", lose, times=1)
            box.get_by_role("button", name="登记目标", exact=True).click()
            expect(page.locator("#connection")).to_contain_text("本页保留请求编号")
            request_id = sent[-1]
            other = both.filter(has_text="当前目标 · 阅读 Book 6")
            expect(other.get_by_label("修订退出条件")).to_have_value("已读\n做笔记")
            other.get_by_label("修订目标").fill("已核对 Book 6\n核对摘录")
            other.get_by_label("调整理由").fill("保存另一条\n保留换行")
            other.get_by_label("确认本人调整此目标").check()
            other.get_by_role("button", name="保存目标修订").click()
            expect(box).to_contain_text("当前目标 · 已核对 Book 6")
            saved, = (n for n in app.local_request("sourceNote", {"operation":"goal_list"})["goals"]
                      if n["content"].startswith("已核对 Book 6"))
            assert saved["content"] == "已核对 Book 6\n核对摘录"
            step = saved["goal_history"][-1]
            assert step["exit_rule"] == "已读\r\n做笔记" and step["reason"] == "保存另一条\n保留换行"
            expect(active.get_by_label("修订退出条件")).to_have_value("未提交的条件")
            expect(active.get_by_label("调整理由")).to_have_value("核对退出")
            expect(active.get_by_label("目标旧版")).to_have_value("2")
            expect(consent).not_to_be_checked()
            expect(box.get_by_label("新目标", exact=True)).to_have_value("异步登记")
            box.get_by_role("button", name="只读核对上次登记").press("Enter")
            expect(box).to_contain_text("已核对上次登记，未重发")
            box.get_by_label("确认本人登记目标").check()
            box.get_by_role("button", name="登记目标", exact=True).click()
            expect(box.get_by_label("新目标", exact=True)).to_have_value("")
            assert sent[-2:] == [request_id, request_id]
            expect(both.filter(has_text="当前目标 · 异步登记")).to_have_count(1)
            page.once("dialog", cancel_exit)
            page.locator("#overviewRefresh").press("Enter")
            assert "目标或记录输入" in prompts[-1]
            expect(active.get_by_label("修订目标")).to_be_focused()
            expect(active.get_by_label("修订退出条件")).to_have_value("未提交的条件")
            app.local_request("sourceNote", dict(operation="goal_edit", id=goal["id"],
                expected=goal["entry_digest"], confirmed=True, content=title, exit_rule="其他页决定", reason="并发"))
            box.get_by_label("新目标", exact=True).fill("检查版本")
            box.get_by_label("退出条件", exact=True).fill("独立核实")
            box.get_by_label("登记理由", exact=True).fill("重新打开")
            box.get_by_label("确认本人登记目标").check()
            box.get_by_role("button", name="登记目标", exact=True).click()
            expect(active.get_by_label("修订退出条件")).to_have_value("其他页决定")
            expect(active.get_by_label("调整理由")).to_have_value("")
            recovered = active.get_by_text("找回基于第 3 版的未保存输入", exact=True)
            recovered.press("Enter")
            copy = active.get_by_label("第 3 版未保存的目标输入")
            expect(copy).not_to_be_editable()
            assert "未提交的条件" in copy.input_value() and "核对退出" in copy.input_value()
            active.get_by_role("button", name="核对输入所依据的第 3 版").press("Enter")
            expect(box.locator("p:focus")).to_contain_text("第 3 版 · 修订")
            expect(active.get_by_label("修订退出条件")).to_have_value("其他页决定")
            expect(active.get_by_label("确认本人调整此目标")).not_to_be_checked()
            active.get_by_label("修订退出条件").fill("再核一份")
            adjust("保留前一稿", "保存目标修订")
            expect(active).to_contain_text("目标历史 · 5 条")
            recovered.press("Enter")
            assert "未提交的条件" in copy.input_value()
            erase = active.get_by_role("button", name="清空这份未保存输入")
            page.once("dialog", lambda d: d.dismiss())
            erase.press("Enter")
            expect(copy).to_be_visible()
            page.once("dialog", lambda d: d.accept())
            erase.press("Enter")
            expect(copy).to_have_count(0)
            expect(active.get_by_label("修订退出条件")).to_have_value("再核一份")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not core.resources("owner")
        finally:
            browser.close()
    print("V4_GOALS_BROWSER_OK")


if __name__ == "__main__":
    main()
