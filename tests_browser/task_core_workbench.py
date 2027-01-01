"""Real Linux Chromium multi-viewport verification for isolated task_core workbench (A7).

Verifies desktop (1280x800), tablet (820x1180), and narrow (390x844) layouts,
empty state, full interactive submit -> authorize -> execute -> review -> accepted flow,
disabled future capability rooms, and session-loss reconnect guidance.
Explicitly Linux Chromium E2 evidence; does not claim real Windows/Mac/iPad E3 acceptance.
"""
from contextlib import ExitStack
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import sync_playwright

from cognitive_os import performance, ship
from cognitive_os.task_core import Core, cpu, cpu_batch
from cognitive_os.task_core.nodes import Principal
from init_instance import initialize


def main():
    executable = os.environ.get("STUDIO_CHROMIUM_EXECUTABLE", "/usr/bin/google-chrome")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = initialize(root / "a7_fixture")
        core = Core(config, cpu.OWNER, slots=1)
        core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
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
                    # 1) Verify empty state & disabled future rooms across desktop, tablet, and narrow viewports.
                    for name, vp in (("desktop", {"width": 1280, "height": 800}),
                                     ("tablet", {"width": 820, "height": 1180}),
                                     ("narrow", {"width": 390, "height": 844})):
                        ctx = browser.new_context(viewport=vp)
                        page = ctx.new_page()
                        page.goto(url, wait_until="networkidle")
                        page.wait_for_selector("text=统一工作台 · 节点、成果与指标", timeout=10000)
                        assert page.locator("text=当前无任务").is_visible(), f"{name}: missing empty state"
                        assert page.locator("text=GPU 指标：未知 · 成本指标：未知").is_visible()
                        assert page.get_by_role("button", name="外部代理与算力（未开放）").is_disabled()
                        assert page.get_by_role("button", name="对话入口（未开放）").is_disabled()
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{name}: horizontal overflow"
                        ctx.close()

                    # 2) Interactive E2 flow on desktop: submit -> authorize -> execute -> review -> accepted.
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                    page = ctx.new_page()
                    page.goto(url, wait_until="networkidle")
                    # Real collector file, synthetic probe. Zero differs from a failed reading.
                    sample = dict(status="ok", devices=[dict(index=0, name="fixture", utilization_percent=0,
                                                             power_w=13.5)])
                    stamp = int(time.time()) - 3
                    meter = performance.Performance(core.path.with_name("performance-v1.sqlite3"),
                                                    probe=lambda: sample, clock=lambda: stamp)
                    meter.collect_once()
                    page.locator("#overviewRefresh").click()
                    page.get_by_text("设备功耗：13.5 W", exact=False).wait_for(timeout=5000)
                    assert page.get_by_text("GPU 指标：0%", exact=False).is_visible()
                    sample["devices"].append(dict(index=1, name="<em>second</em>", memory_total_mib=2048,
                                                  memory_free_mib=512, temperature_c=45))
                    stamp += 1
                    meter.collect_once()
                    page.locator("#overviewRefresh").click()
                    details = page.locator("#deviceHistory")
                    details.locator("strong").filter(has_text="gpu:1:<em>second</em>").wait_for(state="attached", timeout=5000)
                    summary = details.locator("summary").first
                    summary.focus()
                    summary.press("Enter")
                    assert details.get_by_text("利用率 0% · 功耗 13.5 W", exact=False).is_visible()
                    assert details.get_by_text("利用率 未知 · 功耗 未知 · 温度 45 °C · 显存已用 1536 MiB",
                                               exact=False).is_visible()
                    assert not details.locator("em").count()
                    assert page.get_by_text("设备功耗：未知", exact=False).is_visible()
                    page.set_viewport_size({"width":320, "height":820})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    stamp += 1
                    sample["status"] = "probe_failed"
                    meter.collect_once()
                    page.locator("#overviewRefresh").click()
                    page.get_by_text("设备功耗：未知", exact=False).wait_for(timeout=5000)
                    assert page.get_by_text("GPU 指标：未知", exact=False).is_visible()

                    details.get_by_text("GPU 分设备采样 · 采样失败").click(timeout=5000)
                    assert not details.locator("strong").count()
                    details.get_by_text("历史有效读数 · 8 条").click(timeout=5000)
                    assert details.get_by_text("gpu:1:<em>second</em> · 温度 45 °C", exact=False).is_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    sample["status"] = "ok"
                    stamp -= 120
                    for i in range(13):
                        sample["devices"][0]["power_w"] = i
                        meter.collect_once()
                        stamp += 1
                    details.get_by_text("按设备查单项历史", exact=True).click()
                    resource = details.get_by_label("历史采样设备")
                    metric = details.get_by_label("历史采样指标")
                    resource.select_option("gpu:0:fixture")
                    metric.select_option("gpu.power")
                    read = details.get_by_role("button", name="查询最近采样")
                    read.click()
                    details.get_by_text("功耗 · 有读数 11/12 次采样", exact=False).wait_for()
                    details.get_by_role("button", name="更早采样").press("Enter")
                    details.get_by_text("功耗 · 有读数 4/4 次采样 · 本页最低 0 W，最高 3 W").wait_for()
                    assert details.locator("div:focus").count() == 1
                    # A new top reading must not shift the return page. Corrections must appear.
                    stamp = int(time.time())
                    sample["devices"][0]["power_w"] = 99
                    meter.collect_once()
                    back = details.get_by_role("button", name="返回较新采样")
                    back.press("Enter")
                    details.get_by_text("功耗 · 有读数 11/12 次采样 · 本页最低 4 W，最高 13.5 W").wait_for()
                    assert not back.count()
                    read.click()
                    details.get_by_text("功耗 · 有读数 11/12 次采样 · 本页最低 5 W，最高 99 W").wait_for()
                    details.get_by_role("button", name="更早采样").press("Enter")
                    back.wait_for()
                    sample["devices"][0]["power_w"] = 77
                    meter.collect_once()
                    back.press("Enter")
                    details.get_by_text("功耗 · 有读数 11/12 次采样 · 本页最低 5 W，最高 77 W").wait_for()
                    details.get_by_role("button", name="更早采样").press("Enter")
                    back.wait_for()
                    resource.select_option("gpu:1:<em>second</em>")
                    assert not back.count()
                    assert not details.get_by_text("5/5 次采样", exact=False).count()
                    read.click()
                    details.get_by_text("功耗 · 有读数 0/12 次采样", exact=False).wait_for()
                    assert not details.locator("em").count()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    stamp -= 3600
                    sample["devices"] = [dict(index=2, name="earlier", power_w=7.5)]
                    meter.collect_once()
                    assert resource.locator("option").count() == 2
                    details.get_by_role("button", name="读取七天设备目录").press("Enter")
                    resource.locator("option").nth(2).wait_for(state="attached")
                    assert resource.evaluate("node => node === document.activeElement")
                    resource.select_option("gpu:2:earlier")
                    details.get_by_role("button", name="从该设备最后记录往前查").press("Enter")
                    details.get_by_text("功耗 · 有读数 1/1 次采样 · 本页最低 7.5 W，最高 7.5 W").wait_for()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.set_viewport_size({"width":1280, "height":800})
                    page.wait_for_selector("text=提交差值计算", timeout=10000)
                    inputs = page.locator("#workspaceRows input")
                    inputs.nth(0).fill("84")
                    inputs.nth(1).fill("37")
                    page.get_by_role("button", name="提交差值计算").click()
                    page.wait_for_selector("[data-state='waiting_authorization']", timeout=10000)

                    page.get_by_role("button", name="核对计算").click()
                    page.get_by_role("button", name="确认授权一次").click()
                    page.wait_for_selector("[data-state='queued']", timeout=10000)

                    page.get_by_role("button", name="核对计算").click()
                    page.get_by_role("button", name="执行已授权计算").click()
                    page.wait_for_selector("[data-state='review']", timeout=10000)

                    page.get_by_role("button", name="核对计算").click()
                    page.get_by_role("button", name="确认验收").wait_for(state="visible", timeout=10000)
                    page.locator("#workspaceRows input").last.fill("47")
                    page.get_by_role("button", name="确认验收").click()
                    page.wait_for_selector("[data-state='accepted']", timeout=10000)
                    assert page.locator("text=成果库：已验收 1 项 · 待验收 0 项").is_visible()

                    assert page.get_by_text("暂无持久宿主预算记录", exact=False).is_visible()
                    until = int(time.time()) + 600
                    t = cpu.command(core.path, dict(operation="submit", request="c"*32, values=[9, 2], deadline=until))
                    auth = cpu.command(core.path, dict(operation="authorize", task=t["task"], pin=t["pin"],
                                                        fingerprint=t["fingerprint"], until=until, confirmed=True))
                    selected = [{k: auth[k] for k in ("task", "fingerprint", "revision")}]
                    cpu_batch.run(core.path, selected, principal=Principal("fixture", "local"),
                                  confirmed=True, stop=lambda: False)
                    page.set_viewport_size({"width": 320, "height": 840})
                    page.reload()
                    prior = page.locator("[data-state=accepted]")
                    prior.get_by_role("button", name="查看本任务耗时").press("Enter")
                    prior.get_by_text("本任务共 1 次尝试", exact=False).wait_for()
                    prior.get_by_text("领取至进入运行", exact=False).wait_for()
                    assert "实际计算时间未知" in prior.inner_text()
                    assert "毫秒" in prior.inner_text() and t["task"] not in prior.inner_text()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    prior.get_by_role("button", name="收起本任务耗时").click()
                    page.get_by_role("button", name="查看验收历史").click()
                    page.get_by_text("授权第 1 版 · 验收通过").wait_for()
                    assert page.get_by_text("核对标准 difference_v1", exact=False).is_visible()
                    assert page.get_by_text("验收证据摘要", exact=False).is_visible()
                    page.get_by_text("宿主预算记录 · 最近 1 / 1 次派发", exact=True).click()
                    assert page.get_by_text("1 个宿主预算单位", exact=False).is_visible()
                    assert page.get_by_text("实际费用和可用额度未知", exact=False).is_visible()
                    assert page.get_by_text("任务 " + t["task"] + " · 尝试", exact=False).is_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

                    # 3) Verify reconnect guidance when session is cleared.
                    page.evaluate("sessionStorage.session = 'bad-session'")
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector("text=状态不可用，请刷新重连或从本机重新打开", timeout=10000)
                    ctx.close()
                finally:
                    browser.close()
    print("TASK_CORE_WORKBENCH_BROWSER_OK")


if __name__ == "__main__":
    main()
