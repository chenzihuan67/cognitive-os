"""Linux PTY to Chromium and back. Only a disposable local CPU difference workflow."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright

from cognitive_os.task_core import Core, cpu, inspection
from init_instance import initialize


COMMAND = [sys.executable, "-B", "-m", "cognitive_os.cli"]


@contextmanager
def dashboard(browser, config):
    import pty
    master, slave = pty.openpty()
    with os.fdopen(master, "rb") as terminal, os.fdopen(slave, "wb") as console, subprocess.Popen(
            [*COMMAND, "dashboard", "--unified", str(config)], stdin=subprocess.DEVNULL,
            stdout=console, stderr=subprocess.PIPE) as child:
        try:
            console.close()
            assert select.select([terminal], [], [], 20)[0], "local dashboard startup timed out"
            url = terminal.readline().decode().strip().split()[-1]
            assert url.startswith("http://127.0.0.1:") and "/#" in url
            page = browser.new_page(viewport={"width":320, "height":840})
            page.set_default_timeout(10000)
            try:
                page.goto(url)
                expect(page.get_by_label("被减数")).to_be_visible()
                assert "#" not in page.url
                yield page
            finally:
                page.close()
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
            try:
                child.communicate(timeout=12)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
        assert child.returncode == 0


def main():
    with TemporaryDirectory() as root, sync_playwright() as pw:
        config = initialize(Path(root) / "隔离 核对")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)

        def invoke(action, payload=None, *extra):
            command = [*COMMAND, action]
            if payload is not None:
                command.append("--unified")
            result = subprocess.run([*command, str(config), *extra], capture_output=True, check=True, timeout=15,
                                    input=json.dumps(payload) if payload is not None else "", text=True)
            return json.loads(result.stdout)

        data = dict(values=[84, 37], request="3"*32, deadline=int(time.time())+300)
        submitted = invoke("enqueue", data, cpu.PROJECT)
        task = submitted["task"]
        assert submitted == invoke("enqueue", data, cpu.PROJECT)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            with dashboard(browser, config) as page:
                row = page.locator('[data-calculation="' + task + '"]')
                expect(row).to_have_attribute("data-state", "waiting_authorization")
                row.get_by_role("button", name="核对计算").click()
                row.get_by_role("button", name="确认授权一次").click()
                expect(row).to_have_attribute("data-state", "queued")
                approved, = invoke("jobs")
                assert approved["id"] == task and approved["state"] == "queued"
                command = dict(task=task, revision=approved["revision"], fingerprint=submitted["fingerprint"])
                result = invoke("work-once", command)
                assert result["executed"] and result["result"] == 47
                assert not invoke("work-once", command)["executed"]
                page.locator("#overviewRefresh").click()
                expect(row).to_have_attribute("data-state", "review")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            with dashboard(browser, config) as page:
                row = page.locator('[data-calculation="' + task + '"]')
                expect(row).to_have_attribute("data-state", "review")
                row.get_by_role("button", name="核对计算").click()
                row.locator("input").last.fill("47")
                row.get_by_role("button", name="确认验收").click()
                expect(row).to_have_attribute("data-state", "accepted")
            final, = invoke("jobs")
            assert final["id"] == task and final["state"] == "accepted"
            assert final["current_attempt"] == result["attempt"]
            review = invoke("task-review", None, task, "--unified")
            assert review["task"] == task and review["state"] == "accepted"
            assert len(review["decisions"]) == 1
            with inspection.readonly(core.path) as db:
                assert db.execute("SELECT count(*) FROM attempts WHERE task=?", (task,)).fetchone()[0] == 1
            assert not any(core.path.with_name(n).exists() for n in inspection.LEGACY)
        finally:
            browser.close()
    print("V4_UNIFIED_DASHBOARD_OK processes=2 attempts=1")


if __name__ == "__main__":
    main()
