"""Real Studio browser flow with a local, synthetic protocol peer."""
import os
import time
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from cognitive_os.task_core import digest

from tests.test_v4_dialogue import lab


def main():
    with lab() as env, sync_playwright() as pw:
        env.app.dialogue_engine = env.engine
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            prompt = panel.locator("#dialoguePromptInput")

            def click(label):
                panel.get_by_role("button", name=label, exact=True).click()

            def submit(text):
                prompt.fill(text)
                click("登记对话轮次")
                click("确认授权轮次")
                if text == "第二轮":
                    click("核对本轮上下文")
                    box = panel.locator("[data-dialogue-preview]:visible")
                    box.get_by_text("预览未发送给模型", exact=False).wait_for()
                    assert box.locator("pre").all_text_contents() == ["第一轮", "回执 第一轮", "第二轮"]
                    assert len(env.calls) == 1
                    click("收起上下文")
                    assert not box.count()
                click("执行本轮")
                panel.locator("[data-dialogue-state=review]").wait_for()

            now = int(time.time())
            with patch("time.time", return_value=now - 60):
                old = env.post("submit", request="9"*32, thread_id="old", prompt="过期文字", deadline=now - 1)
            page.reload()
            panel.get_by_text("轮次或授权已过期", exact=False).wait_for()
            assert not panel.get_by_role("button", name="确认授权轮次").count()
            prompt.fill("保留")
            click("复制为新对话草稿")
            assert prompt.input_value() == "保留"
            prompt.fill("")
            click("复制为新对话草稿")
            panel.locator("#dialoguePromptInput:focus").wait_for()
            assert prompt.input_value() == "过期文字" and not env.calls
            click("撤销轮次")
            panel.locator("[data-dialogue-state=cancelled]").wait_for()
            assert prompt.input_value() == "过期文字" and old["task"] and not env.calls
            env.regrant()
            click("登记对话轮次")
            panel.get_by_text("登记时的模型或许可已变更", exact=False).wait_for()
            assert prompt.input_value() == "过期文字" and not env.calls
            click("登记对话轮次")
            assert not panel.locator("[data-dialogue-state=waiting_authorization]").count()
            click("新对话")
            env.metrics = dict(prompt_eval_count=1000001, eval_count=9, eval_duration=500000000)
            submit("第一轮")
            env.metrics = {}
            page.reload()
            panel.get_by_text("回执 第一轮", exact=True).wait_for()
            click("确认采纳回复")
            panel.locator("[data-dialogue-state=accepted]").wait_for()
            page.reload()
            panel.get_by_text("本轮引擎读数 · 输出 9 token", exact=True).click()
            panel.get_by_text("输入 1000001 token · 解码速度 18 token/s", exact=True).wait_for()
            panel.get_by_text("引擎总耗时 未知", exact=False).wait_for()
            follow = panel.get_by_role("button", name="引用追问")
            follow.focus()
            follow.press("Enter")
            panel.locator("#dialoguePromptInput:focus").wait_for()
            submit("第二轮")
            panel.get_by_text("回执 第一轮 / 第二轮", exact=True).wait_for()
            assert len(env.calls) == 2 and len(env.calls[-1]["messages"]) == 3
            click("拒绝回复")
            panel.locator("[data-dialogue-state=failed]").wait_for()
            # A missing response must not silently change the request id or its parent.
            requests = []
            def lose(route):
                args = route.request.post_data_json["args"]
                assert args["operation"] == "submit"
                requests.append(args)
                if len(requests) == 2:
                    assert route.fetch().ok
                route.abort()
            follow.click()
            panel.locator("#dialoguePromptInput:focus").wait_for()
            prompt.fill("文"*5500)
            click("登记对话轮次")
            expect(page.locator("#connection")).to_contain_text("超过 16 KiB")
            expect(prompt).to_be_editable()
            prompt.fill("登记确认测试")
            for _ in range(2):
                page.route("**/api", lose, times=1)
                click("登记对话轮次")
                if len(requests) == 1:
                    expect(panel).to_contain_text("已保留原请求")
                    expect(prompt).not_to_be_editable()
                    expect(panel.locator("#dialogueModelSelect")).to_be_disabled()
                    follow.click()
                    expect(page.locator("#connection")).to_contain_text("未替换原请求")
                    expect(prompt).to_have_value("登记确认测试")
            expect(panel).to_contain_text("已按原登记请求找到轮次")
            assert len(requests) == 2 and requests[0] == requests[1] and requests[0]["parent_task"]
            expect(prompt).to_have_value("")
            expect(prompt).to_be_editable()
            expect(panel.locator("[data-dialogue-state=waiting_authorization]")).to_have_count(1)
            click("撤销轮次")
            expect(panel.locator("[data-dialogue-state=waiting_authorization]")).to_have_count(0)
            assert len(env.calls) == 2
            prompt.fill("未提交草稿")
            page.locator("#overviewRefresh").click()
            panel.locator("[data-dialogue-state=failed]").wait_for()
            assert prompt.input_value() == "未提交草稿"
            parent = panel.locator("[data-dialogue-state=accepted]")
            failed = panel.locator("[data-dialogue-state=failed]")
            sibling = panel.locator('[data-dialogue-state=cancelled]').filter(has_text="登记确认测试")
            page.set_viewport_size({"width": 320, "height": 740})
            parent.get_by_text("直接追问 · 2 轮").click()
            parent.get_by_role("button", name="第二轮").press("Enter")
            expect(failed).to_be_focused()
            failed.get_by_role("button", name="查看上轮").click()
            expect(parent).to_be_focused()
            parent.get_by_role("button", name="登记确认测试").click()
            expect(sibling).to_be_focused()
            sibling.get_by_role("button", name="返回对话查找").click()
            term = panel.get_by_role("searchbox", name="对话原文或轮次编号")
            expect(term).to_be_focused()
            finder = term.locator("..")
            failed.get_by_role("button", name="只查这组对话").press("Enter")
            scope = finder.get_by_label("筛选对话组")
            expect(scope).to_be_focused()
            expect(finder).to_contain_text("共 3 轮")
            state_filter = finder.get_by_label("筛选轮次状态")
            state_filter.select_option("failed")
            expect(finder).to_contain_text("共 1 轮")
            expect(finder.get_by_role("button", name="第二轮")).to_be_visible()
            term.fill("第一轮")
            expect(finder).to_contain_text("没有匹配的轮次")
            state_filter.select_option("")
            scope.select_option("")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            term.fill("回执 第一轮 / 第二轮")
            expect(finder).to_contain_text("没有匹配的轮次")  # rejected content is absent
            term.fill("第二轮")
            finder.get_by_role("button").click()
            expect(failed).to_be_focused()
            failed.get_by_role("button", name="返回对话查找").click()
            expect(term).to_have_value("第二轮")
            term.fill("回执 第一轮")
            expect(finder.locator("mark")).to_have_text("回执 第一轮")
            expect(finder).not_to_contain_text("提问命中")
            finder.get_by_role("button").click()
            expect(parent).to_be_focused()
            term.fill(parent.get_attribute("data-dialogue-task"))
            finder.get_by_role("button").click()
            expect(parent).to_be_focused()
            term.fill("[.*")
            expect(finder).to_contain_text("没有匹配的轮次")
            assert prompt.input_value() == "未提交草稿" and len(env.calls) == 2
            retry = failed.get_by_role("button", name="恢复提问和上轮引用")
            retry.click()
            expect(prompt).to_have_value("未提交草稿")
            prompt.fill("")
            sibling.get_by_role("button", name="复制为新对话草稿").click()
            expect(prompt).to_have_value("登记确认测试")
            expect(panel).to_contain_text("新对话，不自动引用")
            prompt.fill("")
            retry.click()
            expect(prompt).to_be_focused()
            expect(prompt).to_have_value("第二轮")
            expect(panel).to_contain_text("将引用同一模型已采纳的问答（最多八轮） · " +
                                          parent.get_attribute("data-dialogue-task")[:8])
            prompt.fill("")
            sibling.get_by_role("button", name="复制为新对话草稿").click()
            expect(prompt).to_have_value("")
            expect(panel).to_contain_text("将引用同一模型")
            assert len(env.calls) == 2
            click("新对话")
            prompt.fill("未提交草稿")
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 840})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            follow.click()
            panel.locator("#dialoguePromptInput:focus").wait_for()
            env.regrant()
            page.locator("#overviewRefresh").click()
            panel.get_by_text("引用所用许可已变更", exact=False).wait_for()
            expect(retry).to_have_count(0)
            assert follow.count() == 0 and prompt.input_value() == "未提交草稿"
            click("登记对话轮次")
            assert not panel.locator("[data-dialogue-state=waiting_authorization]").count()
            click("新对话")
            assert prompt.input_value() == "未提交草稿"
            env.fault = "partial"
            prompt.fill("异常")
            click("登记对话轮次")
            click("确认授权轮次")
            click("执行本轮")
            panel.locator("[data-dialogue-state=unknown]").wait_for()
            page.reload()
            panel.get_by_text("资源仍受保护", exact=False).wait_for()
            assert len(env.calls) == 3 and len(env.calls[-1]["messages"]) == 1
            assert len(env.core.resources("owner")) == 2
            current, = [t for t in env.app.snapshot()["tasks"] if t["state"] == "unknown"]
            record = env.core.attempt_record("owner", current["id"], current["current_attempt"])
            page.get_by_role("button", name="核对本次停止证据").click()
            session = page.get_by_label("已核实的执行会话标识")
            evidence = page.get_by_label("外部停止证据 SHA-256")
            consent = page.get_by_label("本人已独立核实此次执行停止")
            send = page.get_by_role("button", name="提交停机核实")
            session.fill("wrong")
            # This synthetic peer emits a single response, without a background generator.
            assert env.fault == "partial" and env.calls[-1]["messages"][-1]["content"] == "异常"
            proof = digest(("synthetic single response ended " + record["id"]).encode())
            evidence.fill(proof)
            consent.check()
            send.click()
            expect(page.get_by_text("请核实本次执行会话", exact=False)).to_be_visible()
            session.fill(record["session_ref"])
            expect(consent).not_to_be_checked()
            evidence.fill(proof + "a")
            consent.check()
            send.click()
            expect(page.get_by_text("请核实本次执行会话", exact=False)).to_be_visible()
            evidence.fill(proof)
            expect(consent).not_to_be_checked()
            consent.check()
            page.once("dialog", lambda d: d.dismiss())
            send.click()
            assert len(env.core.resources("owner")) == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.once("dialog", lambda d: d.accept())
            send.click()
            expect(panel.locator("[data-dialogue-state=unknown]")).to_have_count(0)
            page.reload()
            expect(panel.locator("[data-dialogue-state=failed]")).to_have_count(2)
            assert len(env.calls) == 3 and not env.core.resources("owner")
            assert env.core.attempt_record("owner", current["id"], record["id"])["stop_digest"] == proof
            for i in range(11):
                env.post("submit", request=f"{100+i:032x}", thread_id=f"lookup{i}",
                         prompt=f"定位样本 <em>{i}</em>", deadline=env.until)
            page.reload()
            panel.get_by_text("查找提问与回复", exact=False).click()
            term.fill("定位样本")
            expect(finder).to_contain_text("共 11 轮 · 第 1 页")
            expect(finder.locator("em")).to_have_count(0)
            finder.get_by_role("button", name="较早轮次").click()
            expect(finder).to_contain_text("共 11 轮 · 第 2 页")
            expect(finder.locator("mark")).to_have_text("定位样本")
            expect(finder.locator("em")).to_have_count(0)
            scope.select_option("lookup8")
            expect(finder).to_contain_text("共 1 轮 · 第 1 页")
            expect(finder.get_by_role("button", name="定位样本 <em>8</em>")).to_be_visible()
            scope.select_option("")
            finder.get_by_role("button", name="较早轮次").click()
            finder.get_by_role("button", name="定位样本 <em>0</em>").click()
            expect(panel.locator("[data-dialogue-task]:focus > p").first).to_have_text("定位样本 <em>0</em>")
            finder.get_by_role("button", name="较新轮次").click()
            expect(finder).to_contain_text("共 11 轮 · 第 1 页")
            assert len(env.calls) == 3
        finally:
            browser.close()
    print("V4_DIALOGUE_BROWSER_OK")


if __name__ == "__main__":
    main()
