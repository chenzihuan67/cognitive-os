"""Disposable host quotas only. No account, network, or monetary usage."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, Request, digest, inspection
from cognitive_os.task_core.nodes import NodeRegistration, NodeRegistry, Principal, QuotaExhaustedError
from init_instance import initialize
from tests.test_v4_nodes import Echo

PIN = digest(b"offline")


def registry(core):
    reg = NodeRegistry(budget_core=core)
    reg.register_principal(Principal("shared", "local", max_budget_units=2, window_seconds=60))
    for node in ("a", "b"):
        reg.register_node(NodeRegistration(node, "shared", ("cpu.digest.v1",), "local", PIN))
    return reg


def compete(config, node, task, gate):
    core = Core(config, "owner", slots=2)
    driver = Echo(registry(core), node)
    gate.wait(timeout=15)
    try:
        return driver.execute_task(core, task, input_bytes=b"x", cost_units=2)[0]["state"]
    except QuotaExhaustedError:
        return core.status("owner", task)["state"]


class Budget(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "lab")
        self.core = Core(self.config, "owner", slots=2)
        self.core.workflow("owner", "flow", "p", "goal")

    def ready(self, node):
        until = int(time.time()) + 300
        task = self.core.submit("owner", node, Request("flow", "cpu.digest.v1", node, digest(b"x"), until))
        self.core.authorize("owner", task, node, PIN, until)
        return task

    def test_last_stop_check_cannot_outlive_grant_or_charge_clock(self):
        from cognitive_os.task_core.nodes import AdmissionStop
        task = self.ready("a")
        driver = Echo(registry(self.core), "a")
        for offset in (600, -60):
            stop = AdmissionStop()
            now = time.time_ns()
            checks = []

            def inspect_stop():
                checks.append(True)
                return False

            def clock():
                return now + (offset * 10**9 if len(checks) >= 2 else 0)

            with self.subTest(offset=offset), patch.object(stop, "is_set", side_effect=inspect_stop), \
                    patch.object(driver, "_invoke", wraps=driver._invoke) as sent, \
                    patch("time.time", side_effect=lambda: clock()/10**9), patch("time.time_ns", side_effect=clock):
                with self.assertRaises(PermissionError):
                    driver.execute_task(self.core, task, input_bytes=b"x", stop_event=stop)
                sent.assert_not_called()
                self.assertEqual(len(checks), 2)
            self.assertEqual(self.core.status("owner", task)["state"], "queued")
            self.assertFalse(self.core.resources("owner"))
            self.assertEqual(registry(self.core).quota_status("shared")["used"], 0)
        self.assertEqual(driver.execute_task(self.core, task, input_bytes=b"x")[0]["state"], "review")

    def test_transient_clock_steps_roll_back_new_admission(self):
        from cognitive_os import task_core
        from cognitive_os.task_core import nodes
        task = self.ready("a")
        driver = Echo(registry(self.core), "a")
        record = task_core.event
        future = time.time_ns() + 60 * 10**9
        for stage, stamp in (("admitted", future), ("running", 1), ("host_budget_", future)):
            def step(db, key, kind, *args, **kw):
                if kind.startswith(stage):
                    with patch("time.time_ns", return_value=stamp):
                        return record(db, key, kind, *args, **kw)
                return record(db, key, kind, *args, **kw)
            with self.subTest(stage=stage), patch.object(task_core, "event", step), patch.object(nodes, "event", step):
                with self.assertRaisesRegex(PermissionError, "budget clock"):
                    driver.execute_task(self.core, task, input_bytes=b"x")
                self.assertEqual(self.core.status("owner", task)["state"], "queued")
                self.assertFalse(self.core.resources("owner"))
                self.assertEqual(registry(self.core).quota_status("shared")["used"], 0)
        self.assertEqual(driver.execute_task(self.core, task, input_bytes=b"x")[0]["state"], "review")

    def test_process_race_restart_and_restore(self):
        tasks = [self.ready(node) for node in "ab"]
        ctx = multiprocessing.get_context("spawn")
        with ctx.Manager() as manager, ProcessPoolExecutor(2, mp_context=ctx) as pool:
            gate = manager.Barrier(2)
            runs = [pool.submit(compete, self.config, node, task, gate) for node, task in zip("ab", tasks)]
            self.assertCountEqual([r.result(timeout=30) for r in runs], ["queued", "review"])
        self.assertFalse(self.core.resources("owner"))
        saved = self.root / "backup"
        anchor = instance_archive.build(self.config.parent, saved)
        instance_archive.build(saved, self.root / "restored", anchor)
        other = Core(self.root / "restored/data/instance.toml", "owner", slots=2)
        status = registry(other).quota_status("shared")
        self.assertEqual((status["used"], status["remaining"], status["actual_cost"]), (2, 0, None))
        with patch("time.time_ns", return_value=time.time_ns() + 61*10**9):
            self.assertEqual(registry(other).quota_status("shared")["remaining"], 2)

    def test_fault_before_commit_unknown_after_send_and_damage(self):
        task = self.ready("a")
        driver = Echo(registry(self.core), "a")
        with patch("cognitive_os.task_core.nodes.event", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                driver.execute_task(self.core, task, input_bytes=b"x")
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.assertFalse(self.core.resources("owner"))
        self.assertEqual(driver.registry.quota_status("shared")["used"], 0)
        with patch.object(driver, "_invoke", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                driver.execute_task(self.core, task, input_bytes=b"x", cost_units=2)
        self.assertEqual(self.core.status("owner", task)["state"], "unknown")
        reg = registry(self.core)
        with self.assertRaises(QuotaExhaustedError):
            Echo(reg, "b").execute_task(self.core, self.ready("b"), input_bytes=b"x")
        self.assertEqual(len(self.core.resources("owner")), 1)
        metrics = inspection.workbench_summary(self.core.path)["metrics"]
        row, = metrics["host_budget"]["recent"]
        self.assertEqual((row["task"], row["units"]), (task, 2))
        self.assertEqual(metrics["cost"]["status"], "unknown")
        with self.core._transaction() as db:
            db.execute("DELETE FROM events WHERE kind GLOB 'host_budget_*'")
        snapshot = inspection.workbench_summary(self.core.path)["metrics"]["host_budget"]
        self.assertEqual(snapshot, {"status": "unavailable", "recent": [], "total": None})
        with self.assertRaises(ValueError):
            reg.quota_status("shared")
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")

    def test_rejected_and_replayed_work_does_not_charge(self):
        driver = Echo(registry(self.core), "a")
        self.assertIsNone(driver.execute_task(self.core, self.ready("a"), input_bytes=b"bad"))
        task = self.ready("b")
        second = Echo(driver.registry, "b")
        second.execute_task(self.core, task, input_bytes=b"x")
        self.assertIsNone(second.execute_task(self.core, task, input_bytes=b"x"))
        self.assertEqual(registry(self.core).quota_status("shared")["used"], 1)
        with patch("time.time_ns", return_value=1), self.assertRaises(PermissionError):
            driver.registry.quota_status("shared")

    def test_history_bounded_newest_first_no_principal_or_prompt(self):
        reg = NodeRegistry(budget_core=self.core)
        reg.register_principal(Principal("private_subject", "local", max_budget_units=100))
        reg.register_node(NodeRegistration("a", "private_subject", ("cpu.digest.v1",), "local", PIN))
        driver = Echo(reg, "a")
        tasks = []
        for i in range(11):
            key = "charge" + str(i)
            task = self.core.submit("owner", key, Request("flow", "cpu.digest.v1", key, digest(b"x"),
                                                         int(time.time()) + 300))
            self.core.authorize("owner", task, "a", PIN, int(time.time()) + 120)
            driver.execute_task(self.core, task, input_bytes=b"x", cost_units=i+1)
            tasks.append(task)
        report = inspection.workbench_summary(self.core.path)["metrics"]["host_budget"]
        self.assertEqual(report["total"], 11)
        self.assertEqual([r["task"] for r in report["recent"]], tasks[:0:-1])
        self.assertEqual([r["units"] for r in report["recent"]], list(range(11, 1, -1)))
        for entry in report["recent"]:
            self.assertEqual(set(entry), {"at_ns", "units", "task", "attempt"})
            self.assertTrue(entry["at_ns"].isdecimal())
        with patch("time.time_ns", return_value=1):
            self.assertEqual(inspection.workbench_summary(self.core.path)["metrics"]["host_budget"]["status"],
                             "unavailable")

    def test_estimate_waits_for_enough_expirations_after_limit_change(self):
        start = time.time_ns()
        reg = registry(self.core)
        for offset, node in enumerate("ab"):
            with patch("time.time_ns", return_value=start + offset*10**10):
                Echo(reg, node).execute_task(self.core, self.ready(node), input_bytes=b"x")
        lower = NodeRegistry(budget_core=Core(self.config, "owner", slots=2))
        lower.register_principal(Principal("shared", "local", max_budget_units=1, window_seconds=60))
        for offset, first, both in ((10, 50, 60), (59, 1, 11), (60, 0, 10), (69, 0, 1), (70, 0, 0)):
            with patch("time.time_ns", return_value=start + offset*10**9 + 1):
                self.assertEqual(reg.quota_status("shared")["next_unit_seconds"], first)
                status = lower.quota_status("shared")
                self.assertEqual(status["next_unit_seconds"], both)
                self.assertEqual(status["remaining"], int(not both))
                with inspection.readonly(self.core.path) as db:
                    for limit, expected in ((1, [both]), (2, [first, both]), (3, [0, first, both])):
                        host = Principal("shared", "local", max_budget_units=limit, window_seconds=60)
                        self.assertEqual(reg._persistent_status(db, host, forecast=64)["waits"], expected)
                    huge = Principal("other", "local", max_budget_units=10**9)
                    self.assertEqual(reg._persistent_status(db, huge, forecast=4)["waits"], [0]*4)
                    with self.assertRaises(ValueError):
                        reg._persistent_status(db, huge, forecast=65)

    def test_backdated_charge_cannot_free_an_extra_unit(self):
        reg = registry(self.core)
        Echo(reg, "a").execute_task(self.core, self.ready("a"), input_bytes=b"x", cost_units=2)
        with self.core._transaction() as db:
            db.execute("UPDATE events SET at=at-? WHERE kind GLOB 'host_budget_*'", (120*10**9,))
        with self.assertRaises(ValueError):
            reg.quota_status("shared")
        task = self.ready("b")
        with self.assertRaises(ValueError):
            Echo(reg, "b").execute_task(self.core, task, input_bytes=b"x")
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.assertEqual(inspection.workbench_summary(self.core.path)["metrics"]["host_budget"]["status"],
                         "unavailable")
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "backdated")
