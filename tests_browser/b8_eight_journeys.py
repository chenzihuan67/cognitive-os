"""B8 real Linux Chromium multi-viewport closure test across Model Center, AI Dialogue, CPU Task Center, and reconnect.

Explicitly Linux Chromium E2 evidence; does not replace real Windows/Mac/iPad E3 acceptance.
"""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time

from playwright.sync_api import sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu, dialogue, inspection, installation
from init_instance import initialize


def main():
    executable = os.environ.get("STUDIO_CHROMIUM_EXECUTABLE", "/usr/bin/google-chrome")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = initialize(root / "b8_fixture")
        core = Core(config, cpu.OWNER, slots=1)
        core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        core.workflow(installation.OWNER, installation.FLOW,
                      installation.PROJECT, installation.GOAL)
        core.workflow(dialogue.OWNER, dialogue.FLOW,
                      dialogue.PROJECT, dialogue.GOAL)
        until = int(time.time()) + 1200

        with ExitStack() as stack:
            http, url, _, _ = stack.enter_context(ship.workspaces(
                config.parent, root, remote_port=0, observe_performance=False))
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(http.shutdown)

            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=executable, headless=True)
                try:
                    # 1) Multi-viewport layout & empty/unpermitted guidance check (desktop, tablet, narrow).
                    for name, vp in (("desktop", {"width": 1280, "height": 800}),
                                     ("tablet", {"width": 820, "height": 1180}),
                                     ("narrow", {"width": 390, "height": 844})):
                        ctx = browser.new_context(viewport=vp)
                        page = ctx.new_page()
                        page.goto(url, wait_until="domcontentloaded")
                        page.wait_for_selector("#modelCenterPanel", timeout=10000)
                        page.wait_for_selector("#dialoguePanel", timeout=10000)
                        assert page.locator("text=当前无已许可模型").is_visible(), f"{name}: missing unpermitted hint"
                        assert page.get_by_role("button", name="外部代理与算力（未开放）").is_disabled()
                        assert page.get_by_role("button", name="视听与学习领域（未开放）").is_disabled()
                        sent = []
                        page.on("request", lambda request: sent.append(request.url))
                        details = page.get_by_text("查看未开放原因与预留能力", exact=True)
                        details.focus()
                        details.press("Enter")
                        page.get_by_text("资料与引用 · 未启用本机资料解析工作流", exact=True).wait_for()
                        for label in ("高级图像工作室", "生成式视频工作室", "音频工作室", "资料理解与检索",
                                      "经验与学习空间", "常驻管家", "算力协作中心"):
                            reserved = page.get_by_role("button", name=label + "（预留）", exact=True)
                            assert reserved.is_visible() and reserved.is_disabled()
                        assert not sent
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{name}: overflow"
                        ctx.close()

                    # 2) Stage & accept a synthetic model in backend, then grant permission via Model Center UI,
                    #    and send + authorize + cancel a dialogue turn via AI Dialogue UI!
                    model_id = "synthetic_qwen_tiny"
                    src = root / "src_qwen"
                    src.mkdir()
                    (src / "manifest.bin").write_bytes(f"synthetic-catalog-v1:{model_id}".encode("utf-8"))
                    sub = installation.submit_catalog(core, "b8" * 16, model_id, until)
                    installation.authorize(core, sub["task"], fingerprint=sub["fingerprint"],
                                           pin=sub["pin"], until=until, confirmed=True)
                    installation.execute(core, sub["task"], src)

                    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                    page = ctx.new_page()
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector(
                        f"#modelCenterPanel [data-model='{model_id}'][data-model-state='review']",
                        timeout=10000,
                    )
                    row = page.locator(f"#modelCenterPanel [data-model='{model_id}']")
                    row.get_by_role("button", name="确认验收").click()
                    page.wait_for_selector(
                        f"#modelCenterPanel [data-model='{model_id}'][data-model-state='accepted']",
                        timeout=10000,
                    )
                    row.get_by_role("button", name="授予许可").click()
                    page.wait_for_selector("#dialoguePromptInput", timeout=10000)

                    # Submit, authorize, and cancel a dialogue turn in real Chromium.
                    page.fill("#dialoguePromptInput", "检查统一内核对话流")
                    page.locator("#dialoguePanel").get_by_role("button", name="登记对话轮次").click()
                    page.wait_for_selector("#dialoguePanel [data-dialogue-state='waiting_authorization']", timeout=10000)
                    page.locator("#dialoguePanel").get_by_role("button", name="确认授权轮次").click()
                    page.wait_for_selector("#dialoguePanel [data-dialogue-state='queued']", timeout=10000)
                    page.locator("#dialoguePanel").get_by_role("button", name="撤销轮次").click()
                    page.wait_for_selector("#dialoguePanel [data-dialogue-state='cancelled']", timeout=10000)

                    # Session loss reconnect guidance.
                    page.evaluate("sessionStorage.session = 'expired'")
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("text=状态不可用，请刷新重连或从本机重新打开", timeout=10000)
                    ctx.close()

                    dbs = {f.name for f in core.path.parent.glob("*.sqlite3")}
                    assert "tasks.sqlite3" in dbs and dbs.isdisjoint(inspection.LEGACY)
                finally:
                    browser.close()
    print("B8_EIGHT_JOURNEYS_BROWSER_OK")


if __name__ == "__main__":
    main()
