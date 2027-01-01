"""Owner-requested local recall beside two synthetic writing drafts after clearance."""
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
        env.app.dialogue_engine = None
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
        finally:
            browser.close()
    print("V4_STUDY_REFERENCE_OK")


if __name__ == "__main__":
    main()
