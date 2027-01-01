"""Five local catalog items through the owner's real UI, no direct execution shortcuts."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

from cognitive_os import ship
from cognitive_os.task_core import Core, Request, digest, inspection, installation as install
from init_instance import initialize


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "queue")
        core = Core(config, "owner")
        core.workflow("owner", install.FLOW, install.PROJECT, install.GOAL)
        now = int(time.time())
        with patch("time.time", return_value=now - 60):
            old = install.submit_catalog(core, "a"*32, install.SYNTHETIC_CATALOG[-1][0], now - 5)
            install.authorize(core, old["task"], fingerprint=old["fingerprint"], pin=old["pin"],
                              until=now - 5, confirmed=True)
        http, url, _, _ = stack.enter_context(ship.workspaces(config.parent, root, remote_port=0,
                                                              observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.goto(url)
            panel = page.locator("#modelCenterPanel")
            models = [m for m, _ in reversed(install.SYNTHETIC_CATALOG)]

            def row(model):
                return panel.locator(f"[data-model='{model}']")

            def click(model, label, state):
                row(model).get_by_role("button", name=label, exact=True).click()
                expect(row(model)).to_have_attribute("data-model-state", state)

            expect(row(models[0])).to_contain_text("登记已过期")
            expect(panel.get_by_role("button", name="执行已授权队列", exact=False)).to_have_count(0)
            click(models[0], "撤销排队", "cancelled")
            assert core.status("owner", old["task"])["current_attempt"] is None
            for model in models:
                click(model, "登记排队", "waiting_authorization")
            initial = install.catalog_status(core.path)[0]
            info = install.inspect(core.path, initial["task"])
            card = row(initial["model"])
            card.get_by_text("核对合成安装清单").click()
            expect(card).to_contain_text(info["manifest_hash"])
            expect(card).to_contain_text(info["pin"])
            expect(card).to_contain_text(info["manifest"]["files"][0]["digest"])
            expect(card).to_contain_text("不会立即执行")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for model in models[::-1]:
                click(model, "确认授权", "queued")
            middle = next(r for r in install.catalog_status(core.path) if r["model"] == models[2])
            info = install.inspect(core.path, middle["task"])
            with patch("time.time", return_value=now - 60):
                core.authorize("owner", middle["task"], install.NODE, info["pin"], now-5)
            page.reload()
            renew = row(models[2]).get_by_role("button", name="重新授权原排队项")
            page.once("dialog", lambda d: d.dismiss())
            renew.click()
            expect(panel.get_by_role("button", name="执行已授权队列（4）")).to_be_visible()
            page.once("dialog", lambda d: d.accept())
            renew.click()
            expect(renew).to_have_count(0)
            updated = install.inspect(core.path, middle["task"])
            assert updated["revision"] == 3 and not updated["attempt"]
            assert not install.permissions(core.path)
            page.reload()
            panel.get_by_role("button", name="执行已授权队列（5）").click()
            expect(panel.locator("[data-model-state=review]")).to_have_count(5)
            page.reload()
            retry = models[0]
            previous = next(i for i in install.catalog_status(core.path) if i["model"] == retry)
            folder = install.staged_dir(core.path, previous["attempt"])
            row(retry).get_by_text("核对清单与安装回执").click()
            expect(row(retry)).to_contain_text(previous["attempt"])
            expect(row(retry)).to_contain_text(previous["receipt_digest"])
            expect(row(retry)).to_contain_text("使用许可需另行授予")
            click(retry, "拒绝验收", "failed")
            click(retry, "登记排队", "waiting_authorization")
            click(retry, "确认授权", "queued")
            panel.get_by_role("button", name="执行已授权队列（1）").click()
            expect(row(retry)).to_have_attribute("data-model-state", "review")
            expect(row(retry)).not_to_contain_text(previous["receipt_digest"])
            for model in models:
                size = len(f"synthetic-catalog-v1:{model}".encode())
                expect(row(model)).to_contain_text(f"文件校验 · {size} / {size} 字节")
                expect(row(model)).to_contain_text("未许可")
                click(model, "确认验收", "accepted")
                expect(row(model)).to_contain_text("未许可")
                row(model).get_by_role("button", name="授予许可").click()
                expect(row(model)).to_contain_text("已许可")
            page.reload()
            expect(panel.locator("[data-model-state=accepted]")).to_have_count(5)
            assert len(install.permissions(core.path)) == 5
            cleanup = row(retry).get_by_role("button", name="清理残留")
            dialogs = []
            def answer(dialog):
                dialogs.append(dialog.message)
                dialog.dismiss() if len(dialogs) == 1 else dialog.accept()
            page.on("dialog", answer)
            cleanup.click()
            assert previous["task"] in dialogs[0] and previous["attempt"] in dialogs[0]
            assert (folder / "manifest.bin").is_file()
            cleanup.click()
            expect(page.get_by_text("移除 1 个合成暂存文件", exact=False)).to_be_visible()
            expect(cleanup).to_have_count(0)
            assert not folder.exists() and dialogs == [dialogs[0]] * 2
            page.reload()
            expect(row(retry)).to_contain_text("已许可")
            expect(cleanup).to_have_count(0)
            assert not core.resources("owner")
            with inspection.readonly(core.path) as db:
                assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 6
                assert db.execute("SELECT count(*) FROM reviews").fetchone()[0] == 6
                assert [x[0] for x in db.execute("SELECT task FROM attempts WHERE task != ? ORDER BY rowid",
                    (previous["task"],))] == [
                    x[0] for x in db.execute("SELECT id FROM tasks WHERE state='accepted' ORDER BY rowid")]
            assert {f.name for f in core.path.parent.glob("*.sqlite3")}.isdisjoint(inspection.LEGACY)
            row(models[0]).get_by_role("button", name="撤销许可").click()
            expect(row(models[0])).to_contain_text("未许可")
            assert not install.permissions(core.path)[models[0]]["allowed"]

            # Page still shows an earlier refusal. A grant and later withdrawal in another
            # owner session must not be overwritten, even though the final flag matches.
            model = models[0]
            old_item = next(i for i in install.catalog_status(core.path) if i["model"] == model)
            accepted = install.inspect(core.path, old_item["task"])
            for allowed in (True, False):
                latest = install.set_permission(core, accepted["task"], model=model,
                    receipt_digest=accepted["receipt_digest"], allowed=allowed, confirmed=True)
            row(model).get_by_role("button", name="授予许可").click()
            expect(page.locator("#connection")).to_contain_text("操作未确认")
            assert install.permissions(core.path)[model] == latest
            row(model).get_by_role("button", name="授予许可").click()
            expect(row(model)).to_contain_text("已许可")
            row(model).get_by_role("button", name="撤销许可").click()
            expect(row(model)).to_contain_text("未许可")

            # The decision was committed, but the file still represents the old refusal.
            page.remove_listener("dialog", answer)
            with patch.object(install, "_write_plain_replace", side_effect=OSError("full")):
                try:
                    install.set_permission(core, accepted["task"], model=model,
                        receipt_digest=accepted["receipt_digest"], allowed=True, confirmed=True)
                except OSError:
                    pass
                else:
                    raise AssertionError("write interruption not reached")
            page.reload()
            expect(row(model)).to_contain_text("许可待核对")
            expect(row(model).get_by_role("button", name="授予许可")).to_have_count(0)
            repair = row(model).get_by_role("button", name="核对并登记禁用")
            page.once("dialog", lambda d: d.dismiss())
            repair.click()
            expect(repair).to_be_visible()
            page.once("dialog", lambda d: d.accept())
            repair.click()
            expect(row(model)).to_contain_text("未许可")
            assert not install.permissions(core.path)[model]["allowed"]

            # A separate host workflow shares the task ledger, never the synthetic catalog grants.
            core.workflow("owner", "host_pull", "recovery", "pull")
            until = int(time.time()) + 120
            task = core.submit("owner", "partial", Request("host_pull", install.CAPABILITY,
                               "test", digest(b"test"), until))
            pin = digest(b"fixture")
            core.authorize("owner", task, "observer", pin, until)
            ticket = core.claim(task, "observer", pin)
            assert core.dispatch(ticket, "observer", pin, b"test", "fixture")
            report = install.reporter(core, ticket)
            report("downloading", 110, 200)
            report("engine_verifying")
            core.lost(ticket)
            page.set_viewport_size({"width": 320, "height": 820})
            page.reload()
            unknown = page.locator("article").filter(has_text=task).filter(has_text="recovery · 结果待核实")
            expect(unknown).to_contain_text("上次阶段 · 引擎核验中")
            expect(unknown).to_contain_text("最近下载记录 · 110 / 200 字节")
            expect(unknown).to_contain_text("记录不代表可续传或已经安装")
            unknown.get_by_text("核对任务事件", exact=True).press("Enter")
            unknown.get_by_role("button", name="读取最近事件").press("Enter")
            trail = unknown.locator("div:focus")
            expect(trail).to_contain_text("当时阶段 · 引擎核验中")
            expect(trail).to_contain_text("当时阶段 · 下载中 · 110 / 200 字节")
            stages = trail.inner_text()
            assert stages.index("引擎核验中") < stages.index("110 / 200 字节")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert core.resources("owner")
        finally:
            browser.close()
    print("V4_CATALOG_BROWSER_OK")


if __name__ == "__main__":
    main()
