"""A concurrent correction can be previewed without committing or discarding the local edit."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_retrieval import Retrieval
from tests.test_task_writes import OwnerFixture


def main():
    env = Retrieval()
    try:
        env.setUp()
        note = env.post(**dict(env.args, content="甲 · 🪴 · 乙"))
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 860})
                page.goto(env.origin + "#" + env.key)
                panel = page.locator("#documentPanel")
                panel.get_by_text("修订我的记录", exact=True).click()
                def press(label):
                    panel.get_by_role("button", name=label, exact=True).press("Enter")
                content = panel.get_by_label("修订后的正文")
                reason = panel.get_by_label("修订理由")
                confirm = panel.get_by_label("已核对来源，保留旧版并修订正文")
                content.fill("甲 · 🪴 · 乙方")
                reason.fill("补充称谓")
                confirm.check()
                panel.get_by_text("修订我的记录", exact=True).click()
                refresh = page.locator("#overviewRefresh")
                messages = []
                def keep(dialog):
                    messages.append(dialog.message)
                    dialog.dismiss()
                page.once("dialog", keep)
                refresh.press("Enter")
                assert len(messages) == 1 and "1 处记录修订输入" in messages[0]
                expect(content).to_be_focused()
                expect(content).to_have_value("甲 · 🪴 · 乙方")
                expect(reason).to_have_value("补充称谓")
                def add_goal(name):
                    box = panel.locator("#ownerGoals")
                    if not box.evaluate("node => node.open"):
                        box.locator("summary").first.click()
                    box.get_by_label("新目标", exact=True).fill(name)
                    box.get_by_label("退出条件", exact=True).fill("原件齐全")
                    box.get_by_label("登记理由", exact=True).fill("交叉检查")
                    box.get_by_label("确认本人登记目标").check()
                    box.get_by_role("button", name="登记目标", exact=True).click()
                    expect(box).to_contain_text("当前目标 · " + name)
                add_goal("核对草稿")
                expect(content).to_be_visible()
                expect(content).to_have_value("甲 · 🪴 · 乙方")
                expect(reason).to_have_value("补充称谓")
                expect(confirm).not_to_be_checked()
                assert not page.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('补充称谓')")
                confirm.check()
                latest = env.post(operation="revise", id=note["id"], expected=note["entry_digest"],
                                  confirmed=True, content="甲方 · 🪴 · 乙", reason="另一窗口")
                press("保存修订")
                press("保留草稿并核对最新版本")
                press("预览分开修改的合并结果")
                expect(panel).to_contain_text("甲方 · 🪴 · 乙方")
                content.fill("丙 · 🪴 · 乙")
                press("将合并结果放回草稿")
                expect(content).to_have_value("丙 · 🪴 · 乙")
                press("预览分开修改的合并结果")
                expect(panel).to_contain_text("未找到可以分开处理")
                content.fill("甲 · 🪴 · <b>乙方</b>")
                press("预览分开修改的合并结果")
                assert not panel.locator("b").filter(has_text="乙方").count()
                page.once("dialog", lambda d: d.dismiss())
                press("将合并结果放回草稿")
                expect(content).to_have_value("甲 · 🪴 · <b>乙方</b>")
                page.once("dialog", lambda d: d.accept())
                press("将合并结果放回草稿")
                merged = "甲方 · 🪴 · <b>乙方</b>"
                expect(content).to_have_value(merged)
                expect(reason).to_have_value("补充称谓")
                expect(confirm).not_to_be_checked()
                assert env.post(operation="list")["notes"][0]["entry_digest"] == latest["entry_digest"]
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                confirm.check()
                press("保存修订")
                expect(panel).to_contain_text("修订历史 · 当前第 3 版")
                result, = env.post(operation="list")["notes"]
                assert result["content"] == merged and result["edits"][-1]["previous"] == latest["entry_digest"]
                panel.get_by_text("修订我的记录", exact=True).click()
                expect(reason).to_have_value("")
                reason.fill("只改理由")
                page.once("dialog", keep)
                refresh.press("Enter")
                assert len(messages) == 2
                expect(reason).to_have_value("只改理由")
                page.once("dialog", lambda d: d.accept())
                refresh.press("Enter")
                expect(reason).to_have_value("")
                expect(content).to_have_value(merged)
                expect(confirm).not_to_be_checked()
                assert env.post(operation="list")["notes"][0]["entry_digest"] == result["entry_digest"]
                panel.get_by_text("修订我的记录", exact=True).click()
                content.fill("不得自动移到另一版")
                env.post(operation="revise", id=note["id"], expected=result["entry_digest"],
                         confirmed=True, content="另一版", reason="同步调整")
                add_goal("核对版本")
                expect(content).to_have_value("另一版")
                expect(page.locator("#workspaceRows")).to_contain_text("未带入其修订输入")
                panel.get_by_text("找回第 3 版记录的未保存修订").click()
                stale = panel.get_by_label("基于第 3 版的修订草稿")
                expect(stale).to_have_value("不得自动移到另一版")
                assert stale.evaluate("node => node.readOnly")
                press("定位修订依据的第 3 版")
                assert page.evaluate("document.activeElement.textContent") == merged
                panel.get_by_text("修订我的记录", exact=True).click()
                content.fill("只保留这次新输入")
                reason.fill("最新理由")
                add_goal("核对多份草稿")
                expect(content).to_have_value("只保留这次新输入")
                expect(reason).to_have_value("最新理由")
                panel.get_by_text("找回第 3 版记录的未保存修订").click()
                expect(stale).to_have_value("不得自动移到另一版")
                page.once("dialog", lambda d: d.dismiss())
                press("清空这份修订草稿")
                expect(stale).to_have_count(1)
                page.once("dialog", lambda d: d.accept())
                press("清空这份修订草稿")
                expect(stale).to_have_count(0)
                expect(content).to_have_value("只保留这次新输入")
                assert env.post(operation="list")["notes"][0]["content"] == "另一版"
                current, = env.post(operation="list")["notes"]
                mixed = "第一行\r\n第二行\r第三行"
                visible = "第一行\n第二行\n第三行"
                original = env.post(operation="revise", id=note["id"], expected=current["entry_digest"],
                                    confirmed=True, content=mixed, reason="混合换行")
                page.reload()
                panel.get_by_text("修订我的记录", exact=True).click()
                expect(content).to_have_value(visible)
                reason.fill("只改理由不应改变换行")
                confirm.check()
                press("保存修订")
                expect(page.get_by_text("请修改正文、填写修订理由并确认。", exact=True)).to_be_visible()
                assert env.post(operation="list")["notes"][0]["entry_digest"] == original["entry_digest"]
                env.post(operation="revise", id=note["id"], expected=original["entry_digest"],
                         confirmed=True, content=visible, reason="外部换行")
                page.reload()
                panel.get_by_text("修订我的记录", exact=True).click()
                panel.get_by_label("记录旧版正文").select_option("v5")
                reason.fill("尚未提交")
                page.once("dialog", lambda d: d.dismiss())
                press("载入旧版正文")
                expect(reason).to_have_value("尚未提交")
                page.once("dialog", lambda d: d.accept())
                press("载入旧版正文")
                expect(reason).to_have_value("")
                add_goal("核对旧版换行")
                expect(panel).to_contain_text("正在恢复第 5 版正文")
                reason.fill("恢复混合换行")
                confirm.check()
                press("保存修订")
                expect(panel).to_contain_text("修订历史 · 当前第 7 版")
                saved, = env.post(operation="list")["notes"]
                assert saved["content"] == mixed and saved["edits"][-1]["restored_from"] == 5
                refresh.press("Enter")
                expect(page.locator("#workspaceRows")).not_to_contain_text("保留了同一版的本页输入")
                expect(content).to_have_value(visible)
                panel.get_by_text("修订我的记录", exact=True).click()
                content.fill("冲突后仍需找回")
                reason.fill("本地理由")
                changed = env.post(operation="revise", id=note["id"], expected=saved["entry_digest"],
                                   confirmed=True, content="新版本", reason="另一页替换")
                confirm.check()
                press("保存修订")
                expect(panel.get_by_role("button", name="保留草稿并核对最新版本")).to_be_visible()
                add_goal("核对失联修订")
                panel.get_by_text("找回第 7 版记录的未保存修订").click()
                conflict = panel.get_by_label("基于第 7 版的修订草稿")
                expect(conflict).to_have_value("冲突后仍需找回")
                expect(panel).to_contain_text("草稿理由 · 本地理由")
                env.post(operation="status", id=note["id"], expected=changed["entry_digest"],
                         new_status="retracted", reason="已停用", confirmed=True)
                add_goal("核对停用")
                expect(conflict).to_have_count(0)
                expect(content).to_have_count(0)
                expect(panel).not_to_contain_text("草稿理由 · 本地理由")
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_NOTE_MERGE_OK")


if __name__ == "__main__":
    main()
