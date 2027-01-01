"""Linux diagnostic for the isolated Studio host with an open Chromium tab.

Run as a standalone process. CPU includes the Python test harness, excludes
Chromium and the Playwright driver. RSS is sampled at window boundaries.
"""
from contextlib import ExitStack
import argparse
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, enumerate as threads
import time

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu
from init_instance import initialize


def counters():
    def read(file, name):
        lines = Path("/proc/self", file).read_text().splitlines()
        return int(next(line.split()[1] for line in lines if line.startswith(name + ":")))
    return read("status", "VmRSS"), read("io", "write_bytes")


def scheduled_ns(thread):
    """Linux sum_exec_runtime of one known thread in this disposable process."""
    assert thread.is_alive()
    path = Path("/proc/self/task", str(thread.native_id), "schedstat")
    try:
        value = int(path.read_text().split()[0])
    except (FileNotFoundError, PermissionError):
        return None
    assert thread.is_alive()
    # Some kernels expose a stub even when per-thread accounting is disabled.
    return value if value > 0 else None


def thread_delta(before, thread):
    after = scheduled_ns(thread)
    if before is None or after is None:
        return None
    assert after >= before
    return round((after - before) / 1e6, 6)


def browser_cpu(session):
    """Only this disposable Chromium instance. Never enumerate the host desktop."""
    info = session.send("SystemInfo.getProcessInfo")["processInfo"]
    result = {(p["type"], p["id"]): p["cpuTime"] for p in info}
    assert len(result) == len(info) and any(k[0] == "renderer" for k in result)
    assert all(math.isfinite(t) and t >= 0 for t in result.values())
    return result


def delta(before, after):
    if before.keys() != after.keys() or any(after[k] < t for k, t in before.items()):
        return None
    return round(1000 * sum(after[k]-t for k, t in before.items()), 3)


def wake(stack, core, panel_app=None):
    from cognitive_os.task_core import handoff
    from cognitive_os.task_core.nodes import Principal
    from cognitive_os.task_core.owner_session import OwnerSession

    revision = "3" * 40  # Synthetic version fixture, not a repository claim.
    owner = stack.enter_context(OwnerSession(core.path, revision=revision,
                                              principal=Principal("idle", "local", max_budget_units=2)))
    tasks = []
    until = int(time.time()) + 600
    for i in (1, 2):
        item = cpu.command(core.path, dict(operation="submit", request=str(i)*32, deadline=until,
                                           values=[i+1, 1]))
        cpu.command(core.path, dict(operation="authorize", task=item["task"], fingerprint=item["fingerprint"],
                                    pin=item["pin"], until=until, confirmed=True))
        tasks.append(item["task"])
    if panel_app is not None:
        panel_app.owner_session = owner

        def choose(page, index):
            panel = page.locator("#ownerSession")
            previous = owner.status().get("batch")
            panel.get_by_role("button", name="查看可续领计算").press("Enter")
            checks = panel.get_by_role("checkbox")
            expect(checks).to_have_count(2-index)
            assert all(not box.is_checked() for box in checks.all())
            panel.get_by_role("checkbox", name=tasks[index]).check()
            page.once("dialog", lambda d: d.accept())
            panel.get_by_role("button", name="续领所选计算").press("Enter")
            expect(panel.locator('input[type="checkbox"]')).to_have_count(0)
            batch = owner.status()["batch"]
            assert previous != batch and owner.selection(batch, None) == (tasks[index],)
            result = owner._current.result(timeout=10)
            assert result["review"] == [tasks[index]] and result["budget"]["used"] == index+1
            page.reload()
            expect(panel).to_contain_text("上批已派发")
            panel.get_by_role("button", name="核对最近一批状态").press("Enter")
            expect(panel).to_contain_text(tasks[index] + " · 待验收")
            expect(page.locator("[data-state=review]")).to_have_count(index+1)
            if not index:
                assert core.status("owner", tasks[1])["current_attempt"] is None
            return result["checkpoint"]["authority_digest"]

        return choose

    package = handoff.build_package(core.path, revision_ref=revision)
    result = owner.wake(package, tasks[:1], confirmed=True).result(timeout=10)
    assert result["review"] == tasks[:1]

    def resume():
        fresh = handoff.build_package(core.path, revision_ref=revision)
        assert fresh["authority_digest"] == result["checkpoint"]["authority_digest"]
        done = owner.wake(result["checkpoint"], tasks[1:], confirmed=True).result(timeout=10)
        assert done["review"] == tasks[1:] and done["budget"]["used"] == 2
    return resume


def main():
    cli = argparse.ArgumentParser()
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--panel", action="store_true", help="wake twice via the attached owner panel")
    mode.add_argument("--session", action="store_true", help="also measure an idle owner session and test Chromium")
    args = cli.parse_args()
    extended = args.session or args.panel
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "idle")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        http, url, control, _ = stack.enter_context(ship.workspaces(
            config.parent, root, remote_port=0, observe_performance=False))
        assert control is None
        resume = wake(stack, core, http.remote_access.app if args.panel else None) if extended else None
        accept = http.get_request
        requests = 0

        def count_connections():
            nonlocal requests
            result = accept()
            requests += 1
            return result

        http.get_request = count_connections
        polls = 0
        if args.panel:
            from tests.v4_lab import LAB_POLL_SECONDS
        if extended:
            original_actions = http.service_actions

            def count_poll():
                nonlocal polls
                polls += 1
                original_actions()

            http.service_actions = count_poll
        thread = Thread(target=http.serve_forever, args=(LAB_POLL_SECONDS,) if args.panel else ())
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page()
            session = browser.new_browser_cdp_session() if extended else None
            page_requests = 0

            def count_request(_):
                nonlocal page_requests
                page_requests += 1

            if extended:
                page.on("request", count_request)
            page.goto(url)
            expect(page.get_by_label("被减数")).to_be_visible()
            if args.panel:
                digest_before = resume(page, 0)
            page.wait_for_timeout(2000)
            assert requests > 0
            windows = []
            if extended:
                worker, = [t for t in threads() if t.name.startswith("owner-local_")]
            for _ in range(3):
                connections = requests
                initial_requests = page_requests
                initial_polls = polls
                rss, writes = counters()
                if extended:
                    before = browser_cpu(session)
                    worker_start = scheduled_ns(worker)
                    server_start = scheduled_ns(thread)
                start = time.monotonic_ns()
                cpu_start = time.process_time_ns()
                main_start = time.thread_time_ns()
                page.wait_for_timeout(10000)
                main_used = time.thread_time_ns() - main_start
                used = time.process_time_ns() - cpu_start
                elapsed = time.monotonic_ns() - start
                rss_end, writes_end = counters()
                assert thread.is_alive() and elapsed >= 9_900_000_000 and writes_end >= writes
                windows.append(dict(wall_ms=round(elapsed / 1e6, 2), cpu_ms=round(used / 1e6, 3),
                                    single_core_pct=round(100 * used / elapsed, 4),
                                    rss_kib=[rss, rss_end], write_bytes=writes_end - writes,
                                    connections=requests - connections))
                if extended:
                    assert page_requests == initial_requests
                    windows[-1].update(server_cycles=polls-initial_polls,
                                       owner_worker_ms=thread_delta(worker_start, worker),
                                       server_thread_ms=thread_delta(server_start, thread),
                                       page_requests=page_requests-initial_requests,
                                       main_thread_ms=round(main_used / 1e6, 3),
                                       other_threads_ms=round((used-main_used) / 1e6, 3))
                    browser_ms = delta(before, browser_cpu(session))
                    windows[-1].update(chromium_cpu_ms=browser_ms,
                                       chromium_single_core_pct=None if browser_ms is None else
                                       round(browser_ms * 1e8 / elapsed, 4))
                    assert requests == connections
            if args.panel:
                from cognitive_os.task_core import handoff, inspection
                with inspection.readonly(core.path) as db:
                    assert handoff.authority_digest(db) == digest_before
                assert resume(page, 1) != digest_before
            elif extended:
                resume()
            page.reload()
            expect(page.get_by_label("被减数")).to_be_visible()
            if extended:
                expect(page.locator("[data-state=review]")).to_have_count(2)
            assert not core.resources("owner")
        finally:
            browser.close()
    assert not thread.is_alive()
    print("V4_IDLE_PANEL_OK" if args.panel else "V4_IDLE_HOST_OK", json.dumps(windows))


if __name__ == "__main__":
    main()
