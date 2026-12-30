"""Linux only. Run standalone before loading threaded media libraries."""

import os
import time


def session():
    from concurrent.futures import ThreadPoolExecutor
    from playwright.sync_api import sync_playwright
    from cognitive_os.studio import Studio
    from cognitive_os.studio_launch import review_selected
    from cognitive_os.studio_server import _local_dispatch
    from .selected_page_check import offline_page
    from .project import head
    from .test_studio_review import HostLessons, SelectedReview

    cues, lessons = SelectedReview(), HostLessons()
    try:
        cues.setUp()
        lessons.setUp()
        lessons.key = lessons.refs[0][0]
        stamp = head(lessons.root)
        _, (other, project) = cues.app()
        app = Studio(cues.config, owner_reviews=True)
        assert app._owner_desk.reserve_slot(other) == 1
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path="/usr/bin/chromium")
            try:
                with ThreadPoolExecutor(1) as pool:
                    for case, grant, status in (
                        (cues, cues.g, "report_accepted"),
                        (
                            lessons,
                            dict(lessons.paired(), check_withheld_errors=True),
                            "declined",
                        ),
                    ):
                        page = browser.new_page(service_workers="block")
                        page.set_default_timeout(5000)
                        base, calls, errors = offline_page(
                            page, case, app, case is lessons
                        )
                        job = pool.submit(
                            review_selected, app, project, case.owner, grant
                        )
                        try:
                            for _ in range(150):
                                if _local_dispatch(app, "snapshot", {}).get(
                                    "local_review"
                                ):
                                    break
                                time.sleep(0.02)
                            page.goto(base + "/#offline")
                            page.locator("#projects button").filter(
                                has_text="复核 2"
                            ).click()
                            page.locator("#localReview").click()
                            for _ in range(500):
                                if job.done():
                                    break
                                page.wait_for_timeout(40)
                            assert job.result(timeout=1) == status
                            page.locator("#localReview").wait_for(state="hidden")
                            assert not errors and calls.count("reviewOpen") == 1
                            assert "result" not in calls
                        finally:
                            app.cancel_owner_review()
                            page.close()
            finally:
                browser.close()
        tasks = Studio(cues.config).snapshot()["tasks"]
        assert len(tasks) == 2 and all(t["project"] == project for t in tasks)
        assert sorted(t["state"] for t in tasks) == ["accepted", "cancelled"]
        assert head(lessons.root) == stamp
    finally:
        lessons.doCleanups()
        cues.doCleanups()


def main():
    import errno
    import pty
    import select
    import termios
    import threading

    assert threading.active_count() == 1
    pid, fd = pty.fork()
    if not pid:
        try:
            os.environ["TERM"] = "xterm"
            termios.tcsetwinsize(0, (30, 100))
            before = termios.tcgetattr(0)
            session()
            assert termios.tcgetattr(0) == before
        except BaseException as exc:
            print("check failed", type(exc).__name__, flush=True)
            os._exit(1)
        os._exit(0)

    prompts = [("S 开始", b"s"), ("A 确认", b"a"), ("S 开始", b"s"), ("A 确认", b"d")]
    output = b""
    offset = 0
    try:
        while select.select([fd], [], [], 35)[0]:
            try:
                chunk = os.read(fd, 8192)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            output += chunk
            if prompts and prompts[0][0].encode() in output[offset:]:
                offset = len(output)
                time.sleep(0.06)
                os.write(fd, prompts.pop(0)[1])
    finally:
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    assert status == 0 and not prompts, (status, len(prompts))
    assert output.count(b"\033[?1049l") == 2
    for term in ("本次工作室项目 2", "字幕", "双编码器试学", "出现这类错答的撤法"):
        assert term.encode() in output, term
    for term in (
        "local-fixture",
        "warm-label",
        "cold-label",
        "Same name",
        "逐一试撤样例",
    ):
        assert term.encode() not in output
    print(
        "Offline Studio and foreground PTY: subtitle accepted, lesson declined, modes restored"
    )


if __name__ == "__main__":
    main()
