"""Local recall beside synthetic questions and writing drafts after clearance."""
import os

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import document_domain as docs
from tests.test_v4_compare import MODEL, OTHER, answer, enable_pair, lab
from tests.test_v4_retrieval import Retrieval


def main():
    with lab() as env, sync_playwright() as pw:
        enable_pair(env)
        env.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        task = Retrieval.accept(env, "study", "temporary-original-143", mode="temporary_study")
        note = "先核对原件，再判断是否引用。"
        docs.clear_originals(env.core, task, abstract_note=note, confirmed=True)
        replies = [answer(env, model) for model in (MODEL, OTHER)]
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width":320, "height":840})
            page.set_default_timeout(10000)
            page.goto(env.url)
            before = env.core.path.read_bytes()
            captured = []
            def record(req):
                if req.method == "POST" and req.url.endswith("/api"):
                    captured.append(req.post_data_json["args"])
            dialogue = page.locator("#dialoguePanel")
            prompt = dialogue.get_by_label("对话内容")
            model = dialogue.get_by_label("选择许可模型")
            question = "怎样复核材料"
            prompt.fill(question)
            library = page.locator("#documentPanel")
            index = library.get_by_text("查找已清场的学习经验", exact=True)
            index.press("Enter")
            inside = index.locator("..")
            inside.get_by_label("经验原文关键词").fill("不记得关键词")
            page.on("request", record)
            inside.get_by_role("button", name="按清场登记顺序浏览").press("Enter")
            expect(inside).to_contain_text("有效经验 1 条")
            expect(inside).to_contain_text("清场登记 ·")
            expect(inside).not_to_contain_text(note)
            expect(inside.get_by_label("经验原文关键词")).to_have_value("")
            inside.get_by_role("button", name="查看这条经验").press("Enter")
            expect(inside).to_contain_text(note)
            expect(inside).not_to_contain_text("temporary-original-143")
            index.press("Enter")
            expect(inside).not_to_contain_text(note)
            page.remove_listener("request", record)
            assert captured[0] == dict(operation="study_index", page=1)
            assert len(captured) == 2 and captured[1]["operation"] == "recall_study"
            captured.clear()
            title = dialogue.get_by_text("提问时参考清场经验", exact=True)
            area = title.locator("..")
            phrase = area.get_by_label("提问参考经验关键词")
            page.on("request", record)
            for name in (MODEL, OTHER):
                model.select_option(name)
                expect(phrase).to_have_value("")
                expect(area).not_to_contain_text(note)
                title.press("Enter")
                phrase.fill("核对")
                area.get_by_role("button", name="查找经验").press("Enter")
                expect(area).to_contain_text("经验匹配 1 条")
                expect(area).not_to_contain_text(note)
                area.get_by_role("button", name="查看这条经验").press("Enter")
                expect(area).to_contain_text(note)
                expect(prompt).to_have_value(question)
                expect(model).to_have_value(name)
            page.remove_listener("request", record)
            assert [c["operation"] for c in captured] == ["find_study_notes", "recall_study"] * 2
            assert question not in str(captured) and note not in str(captured)
            assert len(env.calls) == 2 and env.core.path.read_bytes() == before
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            captured.clear()
            page.on("request", record)
            dialogue.get_by_role("button", name="登记对话轮次").click()
            expect(prompt).to_have_value("")
            page.remove_listener("request", record)
            submitted, = [c for c in captured if c.get("operation") == "submit"]
            assert submitted["prompt"] == question and submitted["model"] == OTHER
            assert note not in str(submitted) and "temporary-original-143" not in str(submitted)
            captured.clear()
            title.click()
            phrase.fill("核对")
            area.get_by_role("button", name="查找经验").click()
            area.get_by_role("button", name="查看这条经验").click()
            expect(area).to_contain_text(note)
            source_turn = dialogue.locator('[data-dialogue-task="' + replies[1]["task"] + '"]')
            source_turn.get_by_text("同题另选模型", exact=True).click()
            source_turn.get_by_label("同题目标模型").select_option(MODEL)
            source_turn.get_by_role("button", name="复制原问题到新草稿").click()
            expect(model).to_have_value(MODEL)
            expect(prompt).to_have_value("同一问题")
            expect(area).not_to_contain_text(note)
            expect(phrase).to_have_value("")
            env.app.dialogue_engine = None
            page.reload()
            expect(dialogue.get_by_text("提问时参考清场经验", exact=True)).to_have_count(0)
            before = env.core.path.read_bytes()
            drafts = []
            for ref in replies:
                turn = page.locator('[data-dialogue-task="' + ref["task"] + '"]')
                turn.get_by_role("button", name="打开文字成果").click()
                editor = turn.get_by_label("成果正文")
                editor.fill("未保存的写作片段")
                drafts.append(editor)
                title = turn.get_by_text("写作时参考清场经验", exact=True)
                title.click()
                area = title.locator("..")
                page.on("request", record)
                area.get_by_label("写作参考经验关键词").fill("核对")
                area.get_by_role("button", name="查找经验").click()
                expect(area).to_contain_text("经验匹配 1 条")
                expect(area).not_to_contain_text(note)
                area.get_by_role("button", name="查看这条经验").click()
                expect(area).to_contain_text(note)
                page.remove_listener("request", record)
                expect(editor).to_have_value("未保存的写作片段")
                expect(turn).not_to_contain_text("temporary-original-143")
            assert [c["operation"] for c in captured] == ["find_study_notes", "recall_study"] * 2
            assert "未保存的写作片段" not in str(captured)
            assert env.core.path.read_bytes() == before and len(env.calls) == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            area.get_by_role("button", name="定位清场记录").press("Enter")
            source = page.locator('[data-document="' + task + '"]')
            expect(source).to_be_focused()
            source.get_by_role("button", name="查看保留的经验").click()
            def lose(route):
                if route.request.post_data_json["args"].get("operation") == "retire_study":
                    route.abort()
                else:
                    route.continue_()
            page.route("**/api", lose)
            page.once("dialog", lambda dialog: dialog.accept())
            source.get_by_role("button", name="停用这条经验").click()
            expect(page.locator("#connection")).to_contain_text("经验停用未确认")
            expect(page.locator("#dialoguePanel")).not_to_contain_text(note)
            for draft in drafts:
                expect(draft).to_have_value("未保存的写作片段")
            assert len(env.calls) == 2
            page.unroute("**/api", lose)
            second = Retrieval.accept(env, "review", "temporary-original-222", mode="temporary_study")
            other_note = "先核对版本，再判断是否引用。"
            info = docs.clear_originals(env.core, second, abstract_note=other_note, confirmed=True)
            page.reload()
            index.press("Enter")
            picked = inside.get_by_role("button", name="选作经验对照")
            for keyword in ("原件", "版本"):
                inside.get_by_label("经验原文关键词").fill(keyword)
                inside.get_by_role("button", name="查找经验").press("Enter")
                picked.press("Enter")
            expect(inside).not_to_contain_text(note)
            expect(inside).not_to_contain_text(other_note)
            before = env.core.path.read_bytes()
            compare = inside.get_by_role("button", name="重新核对并对照经验")
            compare.press("Enter")
            expect(inside.locator("mark")).to_have_text(["原件", "版本"])
            assert env.core.path.read_bytes() == before
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            inside.get_by_role("button", name="查看这条经验").click()
            source2 = page.locator('[data-document="' + second + '"]')
            source2.get_by_role("button", name="查看保留的经验").click()
            expect(source2).to_contain_text(other_note)
            turn.get_by_role("button", name="打开文字成果").click()
            editor.fill("单独保留的写作草稿")
            title.click()
            area.get_by_label("写作参考经验关键词").fill("版本")
            area.get_by_role("button", name="查找经验").click()
            area.get_by_role("button", name="查看这条经验").click()
            expect(area).to_contain_text(other_note)
            from cognitive_os.task_core import digest
            docs.command(env.core.path, dict(operation="retire_study", task=second, confirmed=True,
                         input_hash=info["input_hash"], artifact_digest=info["artifact_digest"],
                         note_digest=digest(other_note.encode())))
            compare.press("Enter")
            expect(inside).to_contain_text("无法同时核对两条经验")
            expect(inside.locator("mark")).to_have_count(0)
            expect(source2).not_to_contain_text(other_note)
            expect(source2.get_by_role("button", name="停用这条经验")).to_have_count(0)
            expect(area).not_to_contain_text(other_note)
            expect(editor).to_have_value("单独保留的写作草稿")
            expect(inside).not_to_contain_text(note)
            expect(inside).not_to_contain_text(other_note)
            index.press("Enter")
            expect(compare).to_have_count(0)
            assert len(env.calls) == 2
        finally:
            browser.close()
    print("V4_STUDY_REFERENCE_OK")


if __name__ == "__main__":
    main()
