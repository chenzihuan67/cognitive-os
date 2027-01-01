"""Chromium touch emulation on loopback, with no physical device claims."""
import os

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import cpu, document_domain as docs
from tests.test_v4_dialogue import lab


def check_targets(page):
    issues = page.locator("#workspaceRows").evaluate("""root => {
      const issues = [];
      if (document.documentElement.scrollWidth > innerWidth) issues.push("page overflow");
      for (const node of root.querySelectorAll("button, summary, input, textarea, select")) {
        if (!node.checkVisibility() || node.disabled) continue;
        const target = node.type === "checkbox" ? node.closest("label") || node : node;
        const r = target.getBoundingClientRect();
        if (r.width < 44 || r.height < 44 || r.left < 0 || r.right > innerWidth)
          issues.push([node.tagName, target.innerText.slice(0, 15), r.width, r.height, r.left]);
      }
      return issues;
    }""")
    assert not issues, (page.viewport_size, len(issues), issues[:8])


def main():
    with lab() as env, sync_playwright() as pw:
        env.app.dialogue_engine = env.engine
        for domain in (cpu, docs):
            env.core.workflow("owner", domain.FLOW, domain.PROJECT, domain.GOAL)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 320, "height": 740}, is_mobile=True,
                                    has_touch=True, device_scale_factor=2)
            page.set_default_timeout(6000)
            page.goto(env.url)
            page.locator("#cpuPanel").wait_for()
            assert page.evaluate('matchMedia("(pointer: coarse)").matches')
            for width, height in [(320, 740), (390, 844), (820, 1180), (844, 390), (320, 740)]:
                page.set_viewport_size({"width": width, "height": height})
                check_targets(page)
            page.locator("#ownerGoals > summary").tap()
            check_targets(page)
            checkbox = page.locator('#ownerGoals input[type=checkbox]').first
            label = checkbox.locator("..")
            label.tap(position={"x": 10, "y": 12})
            expect(checkbox).to_be_checked()
            checkbox.tap()
            expect(checkbox).not_to_be_checked()

            def tap(name):
                page.get_by_role("button", name=name, exact=True).tap()

            left = page.get_by_label("被减数", exact=True)
            left.tap()
            left.fill("84")
            page.get_by_label("减数", exact=True).fill("37")
            tap("清空本次输入")
            expect(left).to_have_value("")
            left.fill("84")
            page.get_by_label("减数", exact=True).fill("37")
            tap("提交差值计算")
            for state, action in (("waiting_authorization", "确认授权一次"),
                                  ("queued", "执行已授权计算"), ("review", "确认验收")):
                page.locator(f'[data-state="{state}"]').wait_for()
                tap("核对计算")
                page.get_by_role("button", name=action, exact=True).wait_for()
                check_targets(page)
                if state == "review":
                    page.get_by_label("独立核算的预期值").fill("47")
                tap(action)
            page.locator('[data-state="accepted"]').wait_for()
            check_targets(page)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
