from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from cognitive_os.task_core import Core, Request, digest

OWNER = "local"
NODE = "worker"
PIN = digest(b"fixture")
CPU = "cpu.digest.v1"
TEXT = "gpu.text.v1"
INSTALL = "model.install.v1"


class Fixture(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.instance = Path(root.name) / "instance.toml"
        self.instance.write_text('schema_version = 1\n[projects.lab]\nruntime = "external"\n'
                                 'workspace = "projects/lab"\n', encoding="utf-8")
        self.core = self.reopen()
        self.core.workflow(OWNER, "flow", "lab", "goal")
        self.until = int(time.time()) + 3600
        self.spec = Request("flow", CPU, "sample", digest(b"sample"), self.until)

    def reopen(self):
        return Core(self.instance, OWNER, slots=2)

    def add(self, key="request", capability=CPU, **kwargs):
        task = self.core.submit(OWNER, key, replace(self.spec, capability=capability, **kwargs))
        self.core.authorize(OWNER, task, NODE, PIN, self.until)
        return task

    def race(self, values, call):
        gate = Barrier(len(values), timeout=15)

        def run(value):
            core = self.reopen()
            gate.wait()
            return call(core, value)

        with ThreadPoolExecutor(max_workers=len(values)) as pool:
            return list(pool.map(run, values))


class Admission(Fixture):
    def test_concurrent_idempotence_across_connections(self):
        ids = self.race(range(8), lambda c, _: c.submit(OWNER, "same", self.spec))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(self.reopen().events(OWNER, ids[0])), 1)
        with self.assertRaises(ValueError):
            self.core.submit(OWNER, "same", replace(self.spec, priority=5))

    def test_single_attempt(self):
        task = self.add()
        tickets = self.race([task] * 6, lambda c, t: c.claim(t, NODE, PIN))
        self.assertEqual(sum(map(bool, tickets)), 1)
        self.assertEqual(self.reopen().status(OWNER, task)["state"], "admitted")

    def test_cross_domain_all_or_nothing(self):
        tasks = [self.add(str(i), kind) for i, kind in enumerate([TEXT, INSTALL, "gpu.image.v1"])]
        results = self.race(tasks, lambda c, t: c.claim(t, NODE, PIN))
        winner, = [ticket for ticket in results if ticket]
        leases = self.reopen().resources(OWNER)
        self.assertEqual({r[2] for r in leases}, {winner.attempt})
        self.assertEqual(len(leases), 3 if winner.task == tasks[1] else 2)
        self.assertEqual(sum(bool(self.core.claim(self.add("cpu" + str(i)), NODE, PIN))
                             for i in range(3)), 2)

    def test_rollback_in_middle_of_claim(self):
        task = self.add(capability=INSTALL)
        with patch("cognitive_os.task_core.event", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                self.core.claim(task, NODE, PIN)
        self.assertEqual(self.reopen().resources(OWNER), [])
        self.assertTrue(self.core.claim(task, NODE, PIN))

    def test_fail_closed_inputs_and_scope(self):
        for change in (dict(input_ref="/tmp/private"), dict(capability="shell"), dict(max_attempts=True),
                       dict(budget_unit="USD"), dict(input_hash="x"), dict(parent="missing")):
            with self.assertRaises(ValueError):
                self.core.submit(OWNER, "bad", replace(self.spec, **change))
        with self.assertRaises(PermissionError):
            self.core.submit(NODE, "other", self.spec)
        with self.assertRaises(PermissionError):
            Core(self.instance, NODE, slots=2)
        with self.assertRaises(PermissionError):
            Core(self.instance, OWNER, slots=3)
        with self.assertRaises(ValueError):
            self.core.events(OWNER, "id", limit=101)
        self.core.path.with_name("jobs.sqlite3").touch()
        with self.assertRaises(ValueError):
            self.reopen()

    def test_policy_dependency_and_pin(self):
        task = self.core.submit(OWNER, "first", self.spec)
        self.assertIsNone(self.core.claim(task, NODE, PIN))
        with self.assertRaises(PermissionError):
            self.core.authorize(NODE, task, NODE, PIN, self.until)
        self.core.authorize(OWNER, task, NODE, PIN, self.until)
        for node, pin in (("wrong", PIN), (NODE, digest(b"wrong"))):
            with self.assertRaises(PermissionError):
                self.core.claim(task, node, pin)
        child = self.add("child", dependencies=(task,))
        self.assertIsNone(self.core.claim(child, NODE, PIN))
        with self.assertRaises(PermissionError):
            self.core.status("test", task)
        with patch("time.time", return_value=self.until):
            with self.assertRaises(PermissionError):
                self.core.claim(task, NODE, PIN)
        self.assertFalse(self.core.resources(OWNER))
