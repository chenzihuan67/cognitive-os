"""Use fresh synthetic instances and local processes only."""
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mini_center import host, jobs, resume, workspace


class Handoff(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"TMPDIR": temp, "TEMP": temp, "TMP": temp}))
        self.enterContext(patch("tempfile.tempdir", temp))
        self.handle = workspace.create(())
        with workspace.reopen(self.handle) as (desk, slots):
            self.keys = [jobs.register(desk, p, desk.preview(p, 0, "booking3", "blue")) for p in slots]

    def query(self, action="status", index=0):
        return jobs.request(json.dumps(dict(workspace=self.handle, job=self.keys[index],
                                              slot=str(index+1), action=action)))

    def test_skip_superseded_before_worker(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.save(slots[0], 0, "catalog", "blue")
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.keys[0])["state"], "stale")
            worker.assert_not_called()
            self.assertEqual(self.query(index=1)["state"], "queued")

    def test_skip_replaced_module_before_worker(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.packs.change("install", "wechat")
            desk.packs.change("uninstall", "wechat")
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "2", self.keys[1])["state"], "stale")
            worker.assert_not_called()

    def test_skip_cancelled_and_saved(self):
        self.query("cancel")
        self.query("run", 1)
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.keys[0])["state"], "cancelled")
            self.assertEqual(host.handoff(self.handle, "2", self.keys[1])["state"], "saved")
        worker.assert_not_called()

    def test_exit_before_commit_no_resend(self):
        with patch.object(host, "_worker", side_effect=subprocess.TimeoutExpired("worker", 30)) as worker:
            logs = []
            host.finish(self.handle, [("1", self.keys[0]), ("2", self.keys[1])], logs.append)
            worker.assert_called_once()
        self.assertIn("queued", logs[0])
        self.assertEqual(self.query(index=1)["state"], "queued")

    def test_lost_return_read_durable_result(self):
        def lose(packet):
            jobs.request(packet)
            raise OSError("lost")
        with patch.object(host, "_worker", side_effect=lose) as worker:
            receipt = host.handoff(self.handle, "1", self.keys[0])
            worker.assert_called_once()
        self.assertEqual(receipt["state"], "saved")
        self.assertEqual(receipt, self.query())

    def test_busy_and_unknown(self):
        with workspace.reopen(self.handle), patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.keys[0])["state"], "unknown")
            worker.assert_not_called()
        with patch.object(jobs, "request", side_effect=[{"state": "queued"}, OSError()]), \
                patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.keys[0])["state"], "unknown")
            worker.assert_called_once()

    def test_real_worker_after_exit_no_queue_sweep(self):
        inputs = iter(["OPEN", self.handle, "2", "J", "2", "1", "AUTO", "", ""])
        log = []
        resume.console(lambda _: next(inputs), log.append)
        self.assertEqual(self.query()["state"], "queued")
        self.assertEqual(self.query(index=1)["state"], "stale")
        with workspace.reopen(self.handle) as (desk, slots):
            # No sweep or implicit cancellation of the superseded plan.
            with desk.packs.transaction() as db:
                self.assertEqual(db.execute("SELECT state FROM recipe_jobs WHERE id=?",
                                            (self.keys[1],)).fetchone()[0], "queued")
            self.assertEqual(desk.version(slots[1]), (1, "catalog", "jade"))
            self.assertEqual(log[-1], "回退码 " + resume.checkpoint(desk, slots))
        self.assertNotIn(self.handle, next(s for s in log if "宿主回执" in s))

    def test_optional_advice_missing_does_not_break_handoff(self):
        import sys
        inputs = iter(["OPEN", self.handle, "1", "B", "J", "2", "1", "AUTO", "", ""])
        lines = []
        with patch.dict(sys.modules, {"mini_center.advice": None}):
            resume.console(lambda _: next(inputs), lines.append)
        self.assertTrue(any("缺少兼容" in line for line in lines))
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(slots[0]), (1, "catalog", "jade"))

    def test_old_core_does_not_prompt_for_web_handle(self):
        from cognitive_os import studio_server
        lines = []
        with patch.object(studio_server, "_local_dispatch", None), patch.object(workspace, "reopen") as reopen:
            prompts = []
            def choose(prompt):
                prompts.append(prompt)
                return "WEB" if len(prompts) == 1 else ""
            resume.console(choose, lines.append)
            self.assertNotIn("WEB", prompts[0])
            self.assertTrue(any("OPEN" in line for line in lines))
            reopen.assert_not_called()

    def test_incompatible_hook_stops_before_server(self):
        from cognitive_os import studio_server
        with workspace.reopen(self.handle) as (desk, slots), patch.object(
                studio_server, "_local_dispatch", return_value={}), patch.object(studio_server, "server") as server:
            with self.assertRaises(ValueError), resume.local_page(desk.app):
                self.fail()
            server.assert_not_called()

    def test_interrupted_session(self):
        inputs = iter(["OPEN", self.handle, "1", "J", "3", "1", "AUTO"])
        with patch.object(host, "_worker") as worker, self.assertRaises(StopIteration):
            resume.console(lambda _: next(inputs), lambda _: None)
        worker.assert_not_called()


class Diagnostics(unittest.TestCase):
    def test_failure_is_bounded_and_disposable(self):
        from mini_center import owner
        original = tempfile.tempdir
        with patch.object(host, "handoff", side_effect=OSError("do not echo")):
            self.assertEqual(owner.check(), dict(ok=False, stage="handoff"))
        self.assertEqual(tempfile.tempdir, original)

    def test_callable_without_mini_snapshot_is_console_only(self):
        from mini_center import owner
        from cognitive_os import studio_server
        with patch.object(studio_server, "_local_dispatch", return_value={"mini_demo": True}):
            self.assertEqual(owner.check(), dict(ok=True, stage="complete", web_hook=False))

    def test_report_has_no_handles(self):
        from mini_center import owner
        self.assertEqual(owner.check(), dict(ok=True, stage="complete", web_hook=True))
