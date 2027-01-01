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
from threading import Thread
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


def wake(stack, core):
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
    cli.add_argument("--session", action="store_true", help="also measure an idle owner session and test Chromium")
    extended = cli.parse_args().session
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "idle")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        http, url, control, _ = stack.enter_context(ship.workspaces(
            config.parent, root, remote_port=0, observe_performance=False))
        assert control is None
        resume = wake(stack, core) if extended else None
        accept = http.get_request
        requests = 0

        def count_connections():
            nonlocal requests
            result = accept()
            requests += 1
            return result

        http.get_request = count_connections
        thread = Thread(target=http.serve_forever)
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page()
            session = browser.new_browser_cdp_session() if extended else None
            page.goto(url)
            expect(page.get_by_label("被减数")).to_be_visible()
            page.wait_for_timeout(2000)
            assert requests > 0
            windows = []
            for _ in range(3):
                connections = requests
                rss, writes = counters()
                if extended:
                    before = browser_cpu(session)
                start = time.monotonic_ns()
                cpu_start = time.process_time_ns()
                page.wait_for_timeout(10000)
                used = time.process_time_ns() - cpu_start
                elapsed = time.monotonic_ns() - start
                rss_end, writes_end = counters()
                assert thread.is_alive() and elapsed >= 9_900_000_000 and writes_end >= writes
                windows.append(dict(wall_ms=round(elapsed / 1e6, 2), cpu_ms=round(used / 1e6, 3),
                                    single_core_pct=round(100 * used / elapsed, 4),
                                    rss_kib=[rss, rss_end], write_bytes=writes_end - writes,
                                    connections=requests - connections))
                if extended:
                    browser_ms = delta(before, browser_cpu(session))
                    windows[-1].update(chromium_cpu_ms=browser_ms,
                                       chromium_single_core_pct=None if browser_ms is None else
                                       round(browser_ms * 1e8 / elapsed, 4))
                    assert requests == connections
            if extended:
                resume()
            page.reload()
            expect(page.get_by_label("被减数")).to_be_visible()
            if extended:
                expect(page.locator("[data-state=review]")).to_have_count(2)
            assert not core.resources("owner")
        finally:
            browser.close()
    assert not thread.is_alive()
    print("V4_IDLE_HOST_OK", json.dumps(windows))


if __name__ == "__main__":
    main()
