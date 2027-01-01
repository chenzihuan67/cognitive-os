"""Explicit one-turn transfer across simultaneously permitted loopback models."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab, legacy_dependency


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        root = answer(env, MODEL, prompt="历史问题")
        child = answer(env, MODEL, prompt="只复核这一轮", parent=root["task"])
        accepted = env.post("history")["turns"][-1]
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 820})
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            row = panel.locator('[data-dialogue-task="' + child["task"] + '"]')
            row.get_by_text("换模型沿用这轮问答").click()
            copy = row.get_by_role("button", name="复制问答到空白草稿")
            target = panel.get_by_label("选择许可模型")
            editor = panel.get_by_label("对话内容")
            target.select_option(MODEL)
            copy.press("Enter")
            expect(page.locator("#connection")).to_contain_text("请手选其他许可模型")
            target.select_option(OTHER)
            editor.fill("原草稿")
            copy.click()
            expect(editor).to_have_value("原草稿")
            editor.fill("")
            copy.press("Enter")
            expect(editor).to_be_focused()
            text = editor.input_value()
            assert child["artifact_digest"] in text and root["artifact_digest"] not in text
            assert "原问题\n只复核这一轮\n已采纳回复\n" + accepted["reply"] in text
            assert text.endswith("新问题\n")
            assert len(env.calls) == len(env.post("history")["turns"]) == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            editor.fill(text + "独立复核")
            panel.get_by_role("button", name="登记对话轮次").click()
            panel.get_by_role("button", name="核对本轮上下文").click()
            expect(panel.locator("[data-dialogue-preview]:visible")).to_contain_text("1 条消息")
            assert len(env.calls) == 2
            panel.get_by_role("button", name="确认授权轮次").click()
            panel.get_by_role("button", name="执行本轮").click()
            panel.get_by_role("button", name="确认采纳回复").click()
            panel.locator('[data-dialogue-state="review"]').wait_for(state="detached")
            last = env.post("history")["turns"][-1]
            assert last["model"] == OTHER and last["parent_task"] is None
            assert last["state"] == "accepted" and last["thread_id"] != accepted["thread_id"]
            assert len(env.calls) == 3
            assert env.calls[-1]["messages"] == [dict(role="user", content=text + "独立复核")]
            prior = answer(env, MODEL, prompt="不带早期文字" + "甲"*3800)
            part = "🪴仅此一段"
            long = answer(env, MODEL, prompt="不要附上原题" + "乙"*2100 + part + "不要尾部", parent=prior["task"])
            reply = env.post("history")["turns"][-1]["reply"]
            assert len(reply.encode()) > 16384
            page.reload()
            panel.get_by_text("查找提问与回复", exact=False).click()
            term = panel.get_by_label("对话原文或轮次编号")
            finder = term.locator("..")
            term.fill(part)
            expect(finder.locator("mark")).to_have_text([part, part])
            for label in ("提问命中", "回复命中"):
                snippet = finder.locator("small").filter(has_text=label)
                expect(snippet).to_contain_text("…" + "乙"*32 + part + "不要尾部")
                expect(snippet).not_to_contain_text("不带早期文字")
            term.fill("乙"*150)
            expect(finder.locator("mark")).to_have_text(["乙"*52, "乙"*52])
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            term.fill("")
            expect(finder.locator("mark")).to_have_count(0)
            expect(editor).to_have_value("")
            target.select_option(OTHER)
            original = panel.locator('[data-dialogue-task="' + long["task"] + '"]')
            original.get_by_text("换模型沿用这轮问答").click()
            original.get_by_role("button", name="复制问答到空白草稿").press("Enter")
            expect(page.locator("#connection")).to_contain_text("未截断原文")
            expect(editor).to_have_value("")
            original.get_by_text("只沿用回复中的选段").press("Enter")
            source = original.get_by_label("从已采纳回复选取文字")
            expect(source).to_have_value(reply)
            needle = original.get_by_label("在这份回复中查找")
            needle.fill("乙乙")
            needle.press("Enter")
            expect(source).to_be_focused()
            start = source.evaluate("n => n.selectionStart")
            original.get_by_role("button", name="查找下一处").press("Enter")
            assert source.evaluate("n => n.selectionStart") == start+2
            original.get_by_role("button", name="查找上一处").press("Enter")
            assert source.evaluate("n => n.selectionStart") == start
            needle.fill(part)
            needle.press("Shift+Enter")
            expect(source).to_be_focused()
            assert source.evaluate("n => n.value.slice(n.selectionStart,n.selectionEnd)") == part
            expect(original).to_contain_text(f"查找命中 · 字节偏移 {reply.encode().index(part.encode())}，长度 {len(part.encode())} 字节")
            expect(editor).to_have_value("")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            source.evaluate("n => n.setSelectionRange(0, 0)")
            expect(original).not_to_contain_text("查找命中 · 字节偏移")
            needle.fill("这份回复没有的内容")
            needle.press("Enter")
            expect(original).to_contain_text("回复中没有这段文字")
            assert source.evaluate("n => n.selectionStart === n.selectionEnd")
            original.get_by_text("只沿用回复中的选段").press("Enter")
            expect(needle).to_have_value("")
            original.get_by_text("只沿用回复中的选段").press("Enter")
            expect(source).to_have_value(reply)
            clip = original.get_by_role("button", name="复制回复选段到空白草稿")
            select = "(n, text) => { const i = n.value.indexOf(text); n.setSelectionRange(i, i+text.length); }"
            source.evaluate("n => { const i=n.value.indexOf('🪴'); n.setSelectionRange(i,i+1); }")
            clip.press("Enter")
            expect(page.locator("#connection")).to_contain_text("选择完整文字")
            source.evaluate(select, part)
            def change(route):
                assert route.request.post_data_json["args"]["operation"] == "accepted_context"
                response = route.fetch()
                source.evaluate(select, "不要尾部")
                route.fulfill(response=response)
            page.route("**/api", change, times=1)
            clip.press("Enter")
            expect(page.locator("#connection")).to_contain_text("选段已改变")
            expect(editor).to_have_value("")
            needle.fill(part)
            needle.press("Enter")
            clip.press("Enter")
            expect(editor).to_be_focused()
            text = editor.input_value()
            offset = reply.encode().index(part.encode())
            assert f"字节偏移 {offset}，长度 {len(part.encode())} 字节" in text
            assert part in text and long["artifact_digest"] in text
            assert not any(v in text for v in ("不要附上原题", "不要尾部", "不带早期文字"))
            assert len(env.calls) == len(env.post("history")["turns"]) == 5
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            register = panel.get_by_role("button", name="登记对话轮次")
            editor.fill(text + "仅凭这段复核")
            register.click()
            verify = panel.get_by_role("button", name="核对问题中的回复选段")
            verify.press("Enter")
            expect(panel.locator("div:focus")).to_contain_text("指定字节范围与已采纳回复一致")
            panel.get_by_role("button", name="定位选段原轮次").press("Enter")
            expect(original).to_be_focused()
            editor.fill(text.replace(part, "🪴仅此二段") + "改字")
            register.click()
            expect(verify).to_have_count(2)
            verify.last.press("Enter")
            expect(panel.locator("div:focus")).to_contain_text("未能唯一核对")
            editor.fill(text.replace(f"偏移 {offset}", f"偏移 {offset+1}") + "错位")
            register.click()
            expect(verify).to_have_count(3)
            verify.last.press("Enter")
            expect(panel.locator("div:focus")).to_contain_text("未能唯一核对")
            assert len(env.calls) == 5
            first = answer(env, MODEL, prompt="a"*16384)
            parent = answer(env, MODEL, prompt="b"*16384, parent=first["task"])
            page.reload()
            row = panel.locator('[data-dialogue-task="' + parent["task"] + '"]')
            row.get_by_role("button", name="引用追问").click()
            expect(editor).to_be_focused()
            editor.fill("c"*16384)
            register.click()
            expect(page.locator("#connection")).to_contain_text("超过 64 KiB")
            panel.get_by_role("button", name="新对话", exact=True).click()
            expect(editor).to_have_value("c"*16384)
            assert len(env.calls) == 7 and len(env.post("history")["turns"]) == 10
            legacy = legacy_dependency(env, first)
            page.reload()
            editor.fill("保留输入")
            row = panel.locator('[data-dialogue-task="' + legacy["task"] + '"]')
            row.get_by_role("button", name="引用追问").click()
            expect(page.locator("#connection")).to_contain_text("历史依赖无法")
            expect(editor).to_have_value("保留输入")
            assert len(env.calls) == 7 and len(env.post("history")["turns"]) == 11
        finally:
            browser.close()
    print("V4_TRANSFER_BROWSER_OK")


if __name__ == "__main__":
    main()
