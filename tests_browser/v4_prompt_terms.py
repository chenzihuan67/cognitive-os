"""Reuse one local training group while switching synthetic chat models, without injecting evidence."""
import os

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import document_domain as docs
from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab
from tests.test_v4_retrieval import Retrieval


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        env.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        Retrieval.accept(env, "glossary", "信息检索 又称 IR")
        hit, = docs.search(env.core.path, "信息检索")
        def note(**args):
            return env.app.local_request("sourceNote", args)
        rule = note(operation="suggest_alias", kind="interpretation", content="私有测试解释",
                    confirmed=True, term="信息检索", alias="IR",
                    **{k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")})
        labels = []
        for i, text in enumerate(("ranking query", "ranking web", "红外信号", "红外光谱", "ranking text")):
            task = Retrieval.accept(env, f"sample{i}", "IR " + text)
            record = docs.inspect(env.core.path, task)
            labels.append(dict(task=task, index=0, artifact_digest=record["artifact_digest"], relevant=i < 2))
        saved = note(operation="start_sample", id=rule["id"], expected=rule["entry_digest"],
                     labels=labels, reason="词义核对", confirmed=True)
        previous = dict(id=rule["id"], expected=saved["entry_digest"], position=4)
        label = note(operation="review_label", **previous)
        saved = note(operation="correct_label", **previous, relevant=True,
                     content_digest=label["citation"]["content_digest"], confirmed=True, reason="修正合成判断")
        accepted = answer(env, MODEL)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 800})
            page.set_default_timeout(7000)
            page.goto(env.url)
            panel = page.locator("#dialoguePanel")
            prompt = panel.get_by_label("对话内容")
            selection = panel.get_by_label("选择许可模型")
            choose = panel.get_by_label("对话用词标注")
            def click(name):
                panel.get_by_role("button", name=name, exact=True).click()
            panel.get_by_text("发送前用本机标注核对用词").click()
            choose.select_option(rule["id"])
            question = "IR ranking text today"
            prompt.fill(question)
            before = env.core.path.read_bytes()
            for model in (MODEL, OTHER):
                selection.select_option(model)
                expect(panel).not_to_contain_text("当前版建议 ·")
                expect(panel).not_to_contain_text("本机试算 ·")
                click("核对输入框用词")
                expect(panel).to_contain_text("可考虑写出全称")
                panel.get_by_text("核对草稿近邻依据", exact=True).click()
                panel.get_by_role("button", name="草稿相关组第").first.press("Enter")
                expect(panel.locator("div:focus")).to_contain_text("IR ranking")
                page.once("dialog", lambda dialog: dialog.accept())
                click("对比两版提问建议")
                expect(panel).to_contain_text("上一版建议 ·")
                expect(panel).to_contain_text("当前版建议 ·")
                for title, group, version in (("上一版", "误中", 2), ("当前版", "相关", 3)):
                    panel.get_by_text("核对" + title + "近邻依据", exact=True).click()
                    panel.get_by_role("button", name="草稿" + group + "组第 5 条").press("Enter")
                    focused = panel.locator("div:focus")
                    expect(focused).to_contain_text(f"第 {version} 版 · {group}")
                    expect(focused).to_contain_text("IR ranking text")
                expect(prompt).to_have_value(question)
                expect(selection).to_have_value(model)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            prompt.fill("IR 红外设备")
            expect(panel).not_to_contain_text("本机试算 ·")
            click("核对输入框用词")
            expect(panel).to_contain_text("建议注明实际含义")
            assert len(env.calls) == 1 and env.core.path.read_bytes() == before
            row = panel.locator('[data-dialogue-task="' + accepted["task"] + '"]')
            click("打开文字成果")
            editor = row.get_by_label("成果正文")
            row.get_by_text("用本机标注核对成果选段").click()
            row.get_by_label("成果用词标注").select_option(rule["id"])
            text = question + " 信息检索 " + "长" * 1100
            editor.fill(text)
            click("核对选段用词")
            expect(row).to_contain_text("在正文中选中")
            editor.select_text()
            click("核对选段用词")
            expect(row).to_contain_text("在正文中选中")
            editor.evaluate("(el,n) => el.setSelectionRange(0,n)", len(question))
            click("核对选段用词")
            expect(row).to_contain_text("可考虑写出全称")
            row.get_by_text("核对草稿近邻依据", exact=True).click()
            row.get_by_role("button", name="草稿相关组第").first.press("Enter")
            expect(row.locator("div:focus")).to_contain_text("IR ranking")
            page.once("dialog", lambda dialog: dialog.dismiss())
            click("对比两版选段建议")
            expect(row).not_to_contain_text("上一版建议 ·")
            page.once("dialog", lambda dialog: dialog.accept())
            click("对比两版选段建议")
            expect(row).to_contain_text("上一版建议 ·")
            expect(row).to_contain_text("当前版建议 ·")
            row.get_by_text("核对上一版近邻依据", exact=True).click()
            row.get_by_role("button", name="草稿误中组第 5 条").press("Enter")
            expect(row.locator("div:focus")).to_contain_text("第 2 版 · 误中")
            expect(editor).to_have_value(text)
            editor.fill(question)
            expect(row).not_to_contain_text("当前版建议 ·")
            expect(row).not_to_contain_text("本机试算 ·")
            assert len(env.calls) == 1 and env.core.path.read_bytes() == before
            stopped = note(operation="stop_feedback", id=rule["id"], expected=saved["entry_digest"],
                 reason="撤回测试", confirmed=True)
            panel.get_by_text("核对草稿近邻依据", exact=True).click()
            panel.get_by_role("button", name="草稿误中组第").first.click()
            expect(panel.locator("div:focus")).to_contain_text("标注或原件未核对")
            click("核对输入框用词")
            expect(panel).to_contain_text("请核对标注是否仍有效")
            assert len(env.calls) == 1
            editor.select_text()
            click("核对选段用词")
            expect(row).to_contain_text("请核对标注是否仍有效")
            prompt.fill(question)
            for name in ("登记对话轮次", "确认授权轮次", "执行本轮"):
                click(name)
            expect(panel.locator("[data-dialogue-state=review]")).to_have_count(1)
            expect(choose).to_have_count(0)
            assert len(env.calls) == 2 and env.calls[-1]["model"] == OTHER + ":latest"
            assert env.calls[-1]["messages"] == [{"role": "user", "content": question}]
            click("打开文字成果")
            editor.fill("独立保存文字")
            page.once("dialog", lambda d: d.accept())
            click("保存文字新版本")
            expect(row).to_contain_text("文字成果 · 1 版")
            editor.fill("未保存文字")
            download = "下载第 1 版和所选参考资料"
            click(download)
            expect(row).to_contain_text("请先在资料区勾选")
            click("为第 1 版勾选参考资料")
            selected = page.locator("#selectedRecall").get_by_role("checkbox")
            expect(selected).to_be_focused()
            selected.check()
            page.get_by_role("button", name="返回文字成果第 1 版").press("Enter")
            expect(row.locator("[data-writing-version]")).to_be_focused()
            expect(row).to_contain_text("已勾选 1 条记录")
            page.once("dialog", lambda d: d.accept())
            with page.expect_download() as saved_file:
                click(download)
            from hashlib import sha256
            raw = saved_file.value.path().read_bytes()
            expect(row).to_contain_text(sha256(raw).hexdigest())
            text = raw.decode()
            for value in ("独立保存文字", "私有测试解释", "信息检索 又称 IR", "本人解释"):
                assert value in text
            for value in ("未保存文字", "ranking", "红外信号", "同一问题"):
                assert value not in text
            expect(editor).to_have_value("未保存文字")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert len(env.calls) == 2
            row.get_by_text("核对第 1 版的本地副本", exact=True).click()
            copy = row.get_by_label("选择第 1 版的本地副本")
            sent = []
            page.on("request", lambda r: sent.append(r.post_data or "") if r.method == "POST" else None)
            for packet, refs in ((b"local-only-check", True), (raw, True), ("独立保存文字".encode(), False),
                                 ("独立保存文字\n".encode(), False)):
                copy.set_input_files(dict(name="local-only-check.txt", mimeType="text/plain", buffer=packet))
                if refs:
                    page.once("dialog", lambda d: d.accept())
                click("核对带参考资料的副本" if refs else "仅核对正文副本")
                same = packet in (raw, "独立保存文字".encode())
                expect(row).to_contain_text("逐字节一致" if same else "副本不一致")
                expect(editor).to_have_value("未保存文字")
            assert len(sent) == 4 and all("local-only-check" not in body and "独立保存文字" not in body for body in sent)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            active = note(operation="start_sample", id=rule["id"], expected=stopped["entry_digest"],
                          labels=labels, reason="新建标注", confirmed=True)
            env.replies_by_model = {MODEL + ":latest": "IR ranking query today", OTHER + ":latest": "IR 红外信号设备"}
            for model in (MODEL, OTHER):
                answer(env, model, prompt=question)
            env.app.dialogue_engine = None
            page.reload()
            before = env.core.path.read_bytes()
            panel.get_by_text("同题对照 · 已采纳回复", exact=True).click()
            click("核对两份回执")
            panel.get_by_text("用同一组本机标注核对两份回复", exact=True).click()
            choice = panel.get_by_label("同题回复用词标注")
            choice.select_option(rule["id"])
            click("核对两份回复用词")
            pair = panel.get_by_text("用同一组本机标注核对两份回复", exact=True).locator("..")
            expect(pair.get_by_text("近邻：", exact=False)).to_have_count(2)
            for model, label, text in ((MODEL, "相关", "IR ranking query"), (OTHER, "误中", "IR 红外信号")):
                summary = pair.get_by_text("核对回复近邻依据 · " + model, exact=True)
                summary.click()
                summary.locator("..").get_by_role("button", name="回复" + label + "组第").first.press("Enter")
                expect(pair.locator("div:focus")).to_contain_text(text)
            assert env.calls[-1]["messages"] == env.calls[-2]["messages"]
            assert len(env.calls) == 4 and env.core.path.read_bytes() == before
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            choice.select_option("")
            expect(pair).not_to_contain_text("近邻：")
            expect(pair).not_to_contain_text("IR 红外信号")
            choice.select_option(rule["id"])
            note(operation="stop_feedback", id=rule["id"], expected=active["entry_digest"],
                 reason="停止使用", confirmed=True)
            click("核对两份回复用词")
            expect(pair.get_by_text("未能试算", exact=False)).to_have_count(2)
            assert len(env.calls) == 4
        finally:
            browser.close()
    print("V4_PROMPT_TERMS_OK")


if __name__ == "__main__":
    main()
