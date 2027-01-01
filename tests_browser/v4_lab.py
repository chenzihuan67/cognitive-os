"""Cold reopen the manual research launcher, with a new browser profile and server process."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from subprocess import PIPE, Popen
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import digest


@contextmanager
def opened(browser, lab, mode, *args):
    with Popen([sys.executable, "-B", "-m", "tests.v4_lab", mode, str(lab), *args],
               stdin=PIPE, stdout=PIPE, text=True) as child:
        try:
            assert "仅限获准合成资料" in child.stdout.readline()
            url = child.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:") and "/#" in url
            page = browser.new_page(viewport={"width": 320, "height": 840})
            page.set_default_timeout(10000)
            page.goto(url)
            expect(page.get_by_label("被减数")).to_be_visible()
            yield page
            page.close()
        finally:
            try:
                child.communicate("\n", timeout=15)
            except Exception:
                child.kill()
                child.wait()
                raise
        assert child.returncode == 0


def main():
    with TemporaryDirectory() as root, sync_playwright() as pw:
        lab = Path(root) / "空白 实验"
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            with opened(browser, lab, "--new", "--butler") as page:
                expect(page.locator("#ownerSession")).to_be_visible()
                expect(page.locator("#dialoguePanel")).to_contain_text("当前无已许可模型")
                expect(page.locator("#modelCenterPanel")).to_be_visible()
                goals = page.locator("#ownerGoals")
                menu = page.locator("#workbenchMenu")
                page.get_by_label("被减数").fill("73")
                before = page.url
                commands = []
                page.on("request", lambda r: commands.append(r.method))
                for label, target in (("计算项目管理", "#projectPicker"), ("本机计算管家", "#ownerSession"),
                                      ("长期目标管理", "#ownerGoals")):
                    jump = menu.get_by_role("button", name=label, exact=True)
                    jump.press("Enter")
                    section = page.locator(target)
                    expect(section).to_be_focused()
                    section.get_by_role("button", name="返回工作台目录", exact=True).first.press("Enter")
                    expect(jump).to_be_focused()
                assert page.url == before and not commands
                expect(page.get_by_label("被减数")).to_have_value("73")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                menu.get_by_role("button", name="长期目标管理").press("Enter")
                goals.get_by_label("新目标").fill("复核样本")
                goals.get_by_label("退出条件", exact=True).fill("完成计算")
                goals.get_by_label("登记理由").fill("独立复核")
                goals.get_by_label("确认本人登记目标").check()
                goals.get_by_role("button", name="登记目标").click()
                expect(goals).to_contain_text("当前目标 · 复核样本")
                page.get_by_label("被减数").fill("84")
                page.get_by_label("减数", exact=True).fill("37")
                page.get_by_role("button", name="提交差值计算").click()
                for action in ("确认授权一次", "执行已授权计算"):
                    page.get_by_role("button", name="核对计算", exact=True).click()
                    page.get_by_role("button", name=action, exact=True).click()
                pending = page.locator("[data-state=review]")
                expect(pending).to_have_count(1)
                task = pending.get_attribute("data-calculation")
                assert task
                panel = page.locator("#ownerSession")
                page.once("dialog", lambda d: d.accept())
                panel.get_by_role("button", name="停止本次管家会话").click()
                expect(panel).to_contain_text("会话已停止")
                panel.get_by_text("核对本机接力包", exact=True).click()
                panel.get_by_role("button", name="查看当前摘要").click()
                with page.expect_download() as downloaded:
                    panel.get_by_role("button", name="下载接力摘要").click()
                token = downloaded.value.path().read_text()
                assert len(token) == 64 and task not in token
            with opened(browser, lab, "--reopen", "--butler") as page:
                panel = page.locator("#ownerSession")
                panel.get_by_text("核对本机接力包", exact=True).click()
                panel.get_by_label("默认接力包摘要").fill(token)
                panel.get_by_role("button", name="核对已有摘要").click()
                expect(panel).to_contain_text("本次核对一致")
                expect(panel).to_contain_text("待验收 1")
                audit = panel.get_by_role("button", name="复核首页证据")
                page.once("dialog", lambda d: d.dismiss())
                audit.click()
                expect(panel).not_to_contain_text("本次仅核对")
                page.once("dialog", lambda d: d.accept())
                audit.press("Enter")
                expect(panel).to_contain_text("本次仅核对第 1/1 页 · 账本及本机凭据 1 项 · 仅账本 0 项")
                expect(panel).not_to_contain_text(task)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                expect(page.locator("[data-state=review]")).to_have_attribute("data-calculation", task)
            with opened(browser, lab, "--reopen") as page:
                expect(page.locator("#ownerSession")).to_have_count(0)
                expect(page.locator("#workbenchMenu").get_by_role("button", name="本机计算管家")).to_have_count(0)
                goals = page.locator("#ownerGoals")
                goals.locator("summary").first.click()
                expect(goals).to_contain_text("当前目标 · 复核样本")
                expect(page.locator("[data-state=review]")).to_have_attribute("data-calculation", task)
                page.get_by_role("button", name="核对计算", exact=True).click()
                page.get_by_label("独立核算的预期值").fill("47")
                page.get_by_role("button", name="确认验收", exact=True).click()
                expect(page.locator("[data-state=accepted]")).to_have_attribute("data-calculation", task)
                page.get_by_role("button", name="查看验收历史").click()
                expect(page.get_by_text("授权第 1 版 · 验收通过")).to_be_visible()
                picker = page.locator("#projectPicker")
                picker.get_by_role("button", name="新建计算项目").click()
                expect(picker).to_have_attribute("data-project-state", "open")
                picker.locator("#projectResults summary").click()
                picker.get_by_label("按项目或任务编号查找").fill(task)
                expect(picker).to_contain_text("未归入项目")
                expect(picker.get_by_role("button", name="下载已验收结果")).to_have_count(0)
                picker.get_by_role("button", name="定位到原单").click()
                page.locator("[data-calculation]:focus").wait_for()
                page.get_by_role("button", name="核对计算", exact=True).click()
                with page.expect_download() as download:
                    page.get_by_role("button", name="下载已验收结果").click()
                data = json.loads(download.value.path().read_bytes())
                assert data["project"] is None and data["task"] == task and data["values"] == [84, 37]
                assert data["result"] == 47 and data["result_sha256"] == digest(b"47")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            browser.close()
    print("V4_LAB_REOPEN_OK")


if __name__ == "__main__":
    main()
