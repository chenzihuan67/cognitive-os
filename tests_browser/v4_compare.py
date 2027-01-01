"""Compare historical replies with the engine disconnected."""
import json
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        env.metrics = dict(eval_count=9, eval_duration=500000000, prompt_eval_count=0)
        first = answer(env, MODEL)
        env.metrics = {}
        answer(env, OTHER, prompt="其他问题")
        answer(env, OTHER)
        env.app.dialogue_engine = None
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 800})
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            panel.get_by_text("查找提问与回复", exact=False).click()
            term = panel.get_by_label("对话原文或轮次编号")
            term.fill("同一问题")
            finder = term.locator("..")
            finder.get_by_label("筛选历史模型").select_option(OTHER)
            expect(finder).to_contain_text("共 1 轮")
            finder.get_by_label("筛选历史模型").select_option(MODEL)
            finder.get_by_role("button", name="同一问题").press("Enter")
            expect(panel.locator('[data-dialogue-task="' + first["task"] + '"]')).to_be_focused()
            assert len(env.calls) == 3
            panel.get_by_text("同题对照 · 已采纳回复", exact=True).click()
            box = panel.locator("details").filter(has_text="同题对照")
            expect(box.get_by_label("对照原轮次").locator("option")).to_have_count(2)
            expect(box.get_by_label("对照另一模型").locator("option")).to_have_count(1)
            box.get_by_role("button", name="核对两份回执").click()
            expect(box).to_contain_text("回复文字不同")
            expect(box).to_contain_text("另一份回执 同一问题")
            expect(box.get_by_text("模型回执", exact=False)).to_have_count(2)
            expect(box).to_contain_text("输入 0 token · 解码速度 18 token/s")
            expect(box).to_contain_text("本轮引擎读数未知")
            box.get_by_role("button", name="定位这一轮").first.click()
            expect(panel.locator('[data-dialogue-task="' + first["task"] + '"]')).to_be_focused()
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            box.get_by_label("对照原轮次").select_option(index=1)
            expect(box.get_by_text("回复文字不同", exact=False)).to_have_count(0)
            assert len(env.calls) == 3
            env.app.dialogue_engine = env.engine
            prompt = "  保留缩进\n\n    下一行\n"
            source = answer(env, MODEL, prompt=prompt)
            child = answer(env, MODEL, parent=source["task"])
            page.reload()
            row = panel.locator('[data-dialogue-task="' + source["task"] + '"]')
            follow = panel.locator('[data-dialogue-task="' + child["task"] + '"]')
            env.app.dialogue_engine = None
            page.reload()
            follow.get_by_role("button", name="回查已采纳轮次的输入").click()
            context = follow.locator("[data-dialogue-preview]")
            expect(context).to_contain_text("3 条消息")
            expect(context).to_contain_text("与本轮回执一致，未重新发送")
            assert context.locator("pre").all_text_contents() == [m["content"] for m in env.calls[-1]["messages"]]
            page.set_viewport_size({"width": 320, "height": 800})
            context.get_by_text("保存或核对这轮问答").click()
            page.once("dialog", lambda d: d.accept())
            with page.expect_download() as received:
                context.get_by_role("button", name="下载已采纳问答").click()
            raw = received.value.path().read_bytes()
            data = json.loads(raw)
            assert data["messages"] == env.calls[-1]["messages"] and data["messages"][0]["content"] == prompt
            assert data["ancestors"] == [source["task"]] and data["artifact_digest"] == child["artifact_digest"]
            file = context.get_by_label("选择已采纳问答副本")
            check = context.get_by_role("button", name="核对问答副本")
            file.set_input_files(received.value.path())
            check.press("Enter")
            expect(context).to_contain_text("逐字节一致")
            file.set_input_files(dict(name="different.json", mimeType="application/json", buffer=raw[:-1] + b" "))
            expect(context).not_to_contain_text("逐字节一致")
            check.click()
            expect(context).to_contain_text("问答副本不一致")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert len(env.calls) == 5
            locate = context.get_by_role("button", name="定位上下文来源 1")
            locate.press("Enter")
            back = row.get_by_role("button", name="返回上下文来源")
            expect(back).to_be_focused()
            back.press("Enter")
            expect(locate).to_be_focused()
            locate.press("Enter")
            context.get_by_role("button", name="收起上下文").click()
            expect(context.locator("pre")).to_have_count(0)
            expect(back).to_have_count(0)
            panel.get_by_text("同问不同历史 · 核对输入差异").click()
            other = panel.get_by_label("不同历史的轮次")
            panel.get_by_label("同问原轮次").select_option(child["task"])
            expect(other.locator("option")).to_have_count(2)
            other.select_option(first["task"])
            panel.get_by_role("button", name="核对同问历史").click()
            expect(panel).to_contain_text("从末尾起连续相同 1 条消息")
            expect(panel).to_contain_text("共 3 条 · 前一条为回复")
            expect(panel).to_contain_text("共 1 条 · 已到输入开头")
            panel.get_by_role("button", name="查看原轮次 " + child["task"][:8]).press("Enter")
            expect(follow).to_be_focused()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            other.select_option(index=1)
            expect(panel).not_to_contain_text("从末尾起连续相同")
            assert len(env.calls) == 5
            env.app.dialogue_engine = env.engine
            page.reload()
            row.get_by_text("同题另选模型").click()
            assert not follow.get_by_text("同题另选模型").count()
            copy = row.get_by_role("button", name="复制原问题到新草稿")
            copy.click()
            expect(page.locator("#connection")).to_contain_text("请明确选择")
            row.get_by_label("同题目标模型").select_option(OTHER)
            editor = panel.get_by_label("对话内容")
            editor.fill("保留我的输入")
            copy.click()
            expect(editor).to_have_value("保留我的输入")
            editor.fill("")
            copy.press("Enter")
            expect(editor).to_be_focused()
            expect(editor).to_have_value(prompt)
            expect(panel.get_by_label("选择许可模型")).to_have_value(OTHER)
            assert len(env.calls) == 5
            panel.get_by_role("button", name="登记对话轮次").click()
            panel.get_by_role("button", name="确认授权轮次").click()
            panel.get_by_role("button", name="执行本轮").click()
            panel.get_by_role("button", name="确认采纳回复").click()
            panel.locator('[data-dialogue-state="review"]').wait_for(state="detached")
            assert len(env.calls) == 6
            assert env.calls[-1]["messages"] == [dict(role="user", content=prompt)]
            latest = env.post("history")["turns"][-1]
            assert latest["model"] == OTHER and latest["parent_task"] is None
            pair = env.post("compare", refs=[source, {k: latest[k] for k in source}])
            assert pair["messages"] == 1 and pair["prompt"] == prompt
            env.regrant()
            env.metrics = dict(eval_count=5, total_duration=2200000)
            answer(env, MODEL, prompt="补测")
            env.metrics = dict(eval_count=0, total_duration=800000)
            answer(env, MODEL, prompt="补测二", accept=False)
            env.app.dialogue_engine = None
            page.reload()
            panel.get_by_text("查找提问与回复", exact=False).click()
            finder.get_by_label("筛选历史模型").select_option(MODEL)
            heading = panel.get_by_text("筛选范围内的引擎用量", exact=True)
            heading.click()
            usage = heading.locator("..")
            expect(usage).to_contain_text("输入合计 0 token · 有读数 1/3 轮")
            expect(usage).to_contain_text("输出合计 9 token · 有读数 1/3 轮")
            expect(usage).to_contain_text("输出合计 5 token · 有读数 2/2 轮")
            expect(usage).to_contain_text("引擎总耗时合计 3 毫秒")
            term.fill("补测二")
            expect(usage).to_contain_text("输出合计 0 token · 有读数 1/1 轮")
            expect(usage).to_contain_text("输入合计 未知")
            expect(usage).not_to_contain_text("9 token")
            term.fill("无结果的查询")
            expect(usage).not_to_be_visible()
            term.fill("")
            expect(usage).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert len(env.calls) == 8
            env.app.dialogue_engine = env.engine
            env.metrics = dict(eval_count=1, total_duration=15)
            for i in range(3):
                answer(env, MODEL, prompt=f"翻页{i}")
            env.app.dialogue_engine = None
            page.reload()
            panel.get_by_text("查找提问与回复", exact=False).click()
            heading.click()
            expect(usage).to_contain_text("输出合计 9 token · 有读数 1/3 轮")
            expect(usage).to_contain_text("引擎总耗时合计 3.000045 毫秒")
            panel.get_by_role("button", name="较早轮次").click()
            expect(usage).to_contain_text("输出合计 8 token · 有读数 5/5 轮")
            assert len(env.calls) == 11
            env.app.dialogue_engine = env.engine
            chain = []
            for i in range(11):
                chain.append(answer(env, MODEL, f"较早提问{i}", parent=chain[-1]["task"] if i else None))
            env.regrant()
            env.app.dialogue_engine = None
            page.reload()
            last = panel.locator('[data-dialogue-task="' + chain[-1]["task"] + '"]')
            last.get_by_role("button", name="回查已采纳轮次的输入").click()
            context = last.locator("[data-dialogue-preview]")
            expect(context).to_contain_text("已纳入最近八轮历史")
            assert context.locator("pre").all_text_contents() == [m["content"] for m in env.calls[-1]["messages"]]
            earlier = context.get_by_role("button", name="定位最近一轮未纳入的问答")
            earlier.press("Enter")
            prior = panel.locator('[data-dialogue-task="' + chain[1]["task"] + '"]')
            back = prior.locator("[data-context-back]")
            expect(back).to_be_focused()
            back.press("Enter")
            expect(earlier).to_be_focused()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            earlier.click()
            context.get_by_role("button", name="收起上下文").click()
            expect(back).to_have_count(0)
            assert len(env.calls) == 22
        finally:
            browser.close()
    print("V4_COMPARE_BROWSER_OK")


if __name__ == "__main__":
    main()
