"""Disposable host quotas only. No account, network, or monetary usage."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, Request, digest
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
        with self.core._transaction() as db:
            db.execute("DELETE FROM events WHERE kind GLOB 'host_budget_*'")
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
