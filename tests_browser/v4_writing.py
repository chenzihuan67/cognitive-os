"""Offline, versioned writing from synthetic accepted turns."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_v4_compare import lab, answer, enable_pair, MODEL, OTHER


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        ref = answer(env, MODEL)
        env.app.dialogue_engine = None
        env.regrant()
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 850})
            page.set_default_timeout(8000)
            page.goto(env.url)
            row = page.locator('[data-dialogue-task="' + ref["task"] + '"]')

            def click(label, confirm=False):
                if confirm:
                    page.once("dialog", lambda dialog: dialog.accept())
                row.get_by_role("button", name=label, exact=True).click()

            click("打开文字成果")
            editor = row.get_by_label("成果正文")
            expect(editor).to_have_value("回执 同一问题")
            text = "核对清单\n<em>纯文本</em>"
            editor.fill(text)
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 1 版")
            editor.fill("修订版")
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 2 版")
            page.reload()
            click("打开文字成果")
            expect(editor).to_have_value("修订版")
            def lookup():
                row.get_by_text("跨页面暂存文字编辑", exact=True).click()
                click("查看编辑暂存状态")
            lookup()
            scratch = "  临时编辑\n  尚未定稿\n"
            editor.fill(scratch)
            click("暂存当前编辑", True)
            expect(row).to_contain_text("本轮有暂存编辑")
            page.reload()
            click("打开文字成果")
            expect(editor).to_have_value("修订版")
            lookup()
            def delay(route):
                assert route.request.post_data_json["args"]["operation"] == "restore"
                response = route.fetch()
                editor.fill("读取期间编辑")
                route.fulfill(response=response)
            page.route("**/api", delay, times=1)
            click("恢复本轮暂存编辑", True)
            expect(row).to_contain_text("读取期间输入已变化")
            expect(editor).to_have_value("读取期间编辑")
            click("恢复本轮暂存编辑", True)
            expect(editor).to_have_value(scratch)
            assert not page.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('尚未定稿')")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            expect(row).to_contain_text("文字成果 · 2 版")
            row.get_by_text("对照文字版本", exact=True).click()
            editor.fill("正在编辑")
            click("查看文字变更")
            expect(row.locator("mark")).to_have_text([text, "修订版"])
            expect(editor).to_have_value("正在编辑")
            assert not row.locator("em").count()
            row.get_by_label("文字对照目标版本").select_option(index=0)
            expect(row.locator("mark")).to_have_count(0)
            click("查看文字变更")
            expect(row).to_contain_text("请选择不同版本")
            click("放弃本页编辑", True)
            expect(editor).to_have_value("修订版")
            click("撤回第 2 版", True)
            expect(row).to_contain_text("第 2 版 · 本人编辑 · 续修自第 1 版 · 已撤回")
            expect(row.get_by_role("button", name="下载第 2 版正文")).to_have_count(0)
            lookup()
            click("恢复本轮暂存编辑", True)
            expect(row).to_contain_text("撤回的来源不能续修")
            expect(editor).to_have_value("回执 同一问题")
            click("清除本轮暂存编辑", True)
            expect(row.get_by_role("button", name="暂存当前编辑")).to_be_visible()
            click("读取第 1 版")
            expect(editor).to_have_value(text)
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 3 版")
            with page.expect_download() as download:
                click("下载第 3 版正文")
            assert download.value.path().read_bytes() == text.encode()
            assert download.value.suggested_filename.endswith("-v3.txt")
            expect(row).to_contain_text("续修自第 1 版")
            row.get_by_text("对照文字版本", exact=True).click()
            expect(row.get_by_label("文字对照目标版本").locator("option")).to_have_count(2)
            click("查看文字变更")
            expect(row).to_contain_text("两个版本正文完全一致")
            click("读取第 1 版")
            expect(row).to_contain_text("从第 1 版继续编辑")
            editor.fill("基于旧版的修改")
            env.post("writing_withdraw", **ref, id=env.post("writing_list", **ref)["versions"][0]["id"], confirmed=True)
            click("查看文字变更")
            expect(row).to_contain_text("无法核对这两个版本")
            expect(editor).to_have_value("基于旧版的修改")
            click("保存文字新版本", True)
            expect(row).to_contain_text("保存未确认")
            click("打开文字成果")
            expect(editor).to_have_value("基于旧版的修改")
            click("保存文字新版本")
            expect(row).to_contain_text("草稿所用版本已撤回")
            assert len(env.post("writing_list", **ref)["versions"]) == 3
            click("放弃本页编辑", True)
            expect(editor).to_have_value(text)
            assert not row.locator("em").count() and len(env.calls) == 1
            editor.fill("尚未保存")
            page.locator("#workbenchMenu").get_by_role("button", name="文字成果查找").press("Enter")
            library = page.locator("#writingLibrary")
            field = library.get_by_label("文字成果关键词")
            field.fill("清单")
            find = library.get_by_role("button", name="查找文字版本")
            find.click()
            hit = library.get_by_role("button", name="定位第 3 版")
            hit.click()
            expect(row.locator("[data-writing-version]")).to_be_focused()
            expect(editor).to_have_value("尚未保存")
            third = env.post("writing_list", **ref)["versions"][2]["id"]
            env.post("writing_withdraw", **ref, id=third, confirmed=True)
            hit.click()
            expect(library).to_contain_text("该版已不可用")
            expect(editor).to_have_value("尚未保存")
            field.fill("")
            expect(library).not_to_contain_text("该版已不可用")
            find.click()
            expect(library).to_contain_text("没有匹配")
            click("放弃本页编辑", True)
            expect(editor).to_have_value("回执 同一问题")
            editor.fill("断线时的文字")
            writes = []
            attempts = []
            page.on("request", lambda r: attempts.append(True) if r.method == "POST" and
                    '"writing_save"' in (r.post_data or "") else None)

            def lose(route):
                assert route.request.post_data_json["args"]["operation"] == "writing_save"
                writes.append(True)
                if len(writes) == 2:
                    assert route.fetch().ok
                route.abort()

            page.route("**/api", lose, times=1)
            click("保存文字新版本", True)
            expect(row).to_contain_text("保存未确认")
            expect(editor).to_have_value("断线时的文字")
            assert len(env.post("writing_list", **ref)["versions"]) == 3
            page.route("**/api", lose, times=1)
            click("保存文字新版本", True)
            expect(row).to_contain_text("已核对第 4 版与本次提交一致")
            expect(editor).to_have_value("断线时的文字")
            assert len(writes) == len(attempts) == 2 and len(env.post("writing_list", **ref)["versions"]) == 4
            assert len(env.calls) == 1
            env.app.dialogue_engine = env.engine
            other = answer(env, OTHER)
            saved = env.post("writing_save", **other, text="断线时的清单", previous=None,
                             previous_withdrawn=False, confirmed=True)
            env.app.dialogue_engine = None
            page.reload()
            row.get_by_role("button", name="打开文字成果").click()
            editor.fill("本页编辑待保存")
            library.locator("summary").first.click()
            field.fill("断线时的文字")
            find.click()
            library.get_by_role("button", name="选作对照第 4 版").click()
            field.fill("断线时的清单")
            find.click()
            library.get_by_role("button", name="选作对照第 1 版").click()
            compare = library.get_by_role("button", name="对照两轮文字成果")
            compare.press("Enter")
            expect(library).to_contain_text("两轮输入上下文一致")
            expect(library).to_contain_text("第一份 · " + MODEL + " · 第 4 版 · 本人编辑")
            expect(library.locator("mark")).to_have_text(["文字", "清单"])
            expect(editor).to_have_value("本页编辑待保存")
            env.post("writing_withdraw", **other, id=saved["id"], confirmed=True)
            compare.click()
            expect(library).to_contain_text("无法核对两轮成果")
            expect(library.locator("mark")).to_have_count(0)
            expect(editor).to_have_value("本页编辑待保存")
            fourth = env.post("writing_list", **ref)["head"]
            mixed = "原文\r\n第二段\r第三段\n🧭"
            fifth = env.post("writing_save", **ref, text=mixed, previous=fourth,
                             previous_withdrawn=False, confirmed=True)
            page.reload()
            click("打开文字成果")
            expect(editor).to_have_value("原文\n第二段\n第三段\n🧭")
            expect(row).to_contain_text("原样另存保留原换行")
            click("保存文字新版本")
            expect(row).to_contain_text("未提交新版本")
            assert env.post("writing_list", **ref)["head"] == fifth["id"]
            lookup()
            prompts = []
            page.once("dialog", lambda d: (prompts.append(d.message), d.dismiss()))
            click("暂存当前编辑")
            assert "统一为 LF" in prompts[0]
            editor.fill("另一个方向")
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 6 版")
            click("读取第 5 版")
            expect(row).to_contain_text("从第 5 版继续编辑")
            click("打开文字成果")
            expect(row).to_contain_text("已恢复本页未保存文字")
            click("保存文字新版本", True)
            expect(row).to_contain_text("文字成果 · 7 版")
            with page.expect_download() as exact:
                click("下载第 7 版正文")
            assert exact.value.path().read_bytes() == mixed.encode()
            library.locator("summary").first.click()
            field.fill("第三段")
            find.click()
            pick = library.get_by_role("button", name="选作对照第 7 版")
            pick.click()
            editor.fill("尚未定稿的修改")
            withdrawals = []

            def lose_withdraw(route):
                args = route.request.post_data_json["args"]
                assert args["operation"] == "writing_withdraw"
                withdrawals.append(args["id"])
                if len(withdrawals) == 2:
                    assert route.fetch().ok
                route.abort()

            page.route("**/api", lose_withdraw, times=1)
            click("撤回第 7 版", True)
            expect(row).to_contain_text("第 7 版撤回未确认")
            expect(editor).to_have_value("尚未定稿的修改")
            assert not env.post("writing_list", **ref)["versions"][-1]["withdrawn"]
            expect(pick).to_have_count(0)
            expect(library.get_by_role("button", name="移除对照")).to_have_count(0)
            click("打开文字成果")
            find.click()
            pick.click()
            page.route("**/api", lose_withdraw, times=1)
            click("撤回第 7 版", True)
            expect(row).to_contain_text("已核对第 7 版已撤回，未重发")
            expect(row.get_by_role("button", name="下载第 7 版正文")).to_have_count(0)
            expect(editor).to_have_value("尚未定稿的修改")
            expect(pick).to_have_count(0)
            expect(library.get_by_role("button", name="移除对照")).to_have_count(0)
            last = env.post("writing_list", **ref)["versions"][-1]
            assert last["withdrawn"] and withdrawals == [last["id"]]*2
            assert len(env.calls) == 2
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        finally:
            browser.close()
    print("V4_WRITING_BROWSER_OK")


if __name__ == "__main__":
    main()
