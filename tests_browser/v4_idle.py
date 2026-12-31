"""Linux diagnostic for the isolated Studio host with an open Chromium tab.

Run as a standalone process. CPU includes the Python test harness, excludes
Chromium and the Playwright driver. RSS is sampled at window boundaries.
"""
from contextlib import ExitStack
import json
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


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "idle")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        http, url, control, _ = stack.enter_context(ship.workspaces(
            config.parent, root, remote_port=0, observe_performance=False))
        assert control is None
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
            page.goto(url)
            expect(page.get_by_label("被减数")).to_be_visible()
            page.wait_for_timeout(2000)
            assert requests > 0
            windows = []
            for _ in range(3):
                connections = requests
                rss, writes = counters()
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
            page.reload()
            expect(page.get_by_label("被减数")).to_be_visible()
            assert not core.resources("owner")
        finally:
            browser.close()
    assert not thread.is_alive()
    print("V4_IDLE_HOST_OK", json.dumps(windows))


if __name__ == "__main__":
    main()
