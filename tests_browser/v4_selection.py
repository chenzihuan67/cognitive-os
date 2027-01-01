"""Batch suggestions must follow the same selection as a single original."""
import os

from playwright.sync_api import expect, sync_playwright

from tests.test_task_writes import OwnerFixture
from tests.test_v4_retrieval import Retrieval


def main():
    env = Retrieval()
    try:
        env.setUp()
        rule = env.post(**env.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("cat longalpha", "cat longbeta", "dog longalphas", "dog longbetas")):
            env.accept(f"train{i}", "IR " + text)
        sample = env.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="cat" in h["text"]) for h in sample["additional"]]
        saved = env.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                         reason="选择方法", confirmed=True, **ref)
        env.accept("later", "IR cat longalphass dogma")
        env.accept("repeat", "IR cat longalpha X")
        OwnerFixture.start(env)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
            try:
                page = browser.new_page(viewport={"width": 320, "height": 820})
                page.goto(env.origin + "#" + env.key)
                panel = page.locator("#documentPanel")
                panel.get_by_role("button", name="用已存标注核对当前资料").press("Enter")
                expect(panel).to_contain_text("已存标注选出完整词串。逐份留出 4 份")
                expect(panel).to_contain_text("双字 · 可能误中，完整词串 · 可能相关")
                expect(panel.locator("small").filter(has_text="later ·").filter(
                    has_text="未标注 · 预测 · 可能相关")).to_have_count(1)
                expect(panel).to_contain_text("双字 · 特征重复，不判断，完整词串 · 可能相关")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert env.post(operation="list")["notes"][0]["entry_digest"] == saved["entry_digest"]
            finally:
                browser.close()
    finally:
        env.doCleanups()
    print("V4_SELECTION_BROWSER_OK")


if __name__ == "__main__":
    main()
