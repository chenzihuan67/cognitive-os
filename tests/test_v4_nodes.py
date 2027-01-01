from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import time
import unittest

from cognitive_os.task_core import Core, Request, digest
from cognitive_os.task_core.nodes import (
    ACPStdioDriver, NodeDriver, NodeRegistration, NodeRegistry, Principal, QuotaExhaustedError,
)
from init_instance import initialize


class Echo(NodeDriver):
    def _invoke(self, ticket, session, input_bytes):
        return input_bytes


class NodeAdmissionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(root / "instance")
        self.core = Core(self.config, "owner", slots=3)
        self.core.workflow("owner", "flow", "p", "goal")
        self.pin = digest(b"offline")
        self.until = int(time.time()) + 120
        self.reg = self.registry()
        self.driver = Echo(self.reg, "a")

    def registry(self, limit=4):
        reg = NodeRegistry()
        reg.register_principal(Principal("p", "local", max_budget_units=limit))
        for name in ("a", "b"):
            reg.register_node(NodeRegistration(name, "p", ("cpu.digest.v1",), "local", self.pin))
        return reg

    def ready(self, key, node="a", capability="cpu.digest.v1"):
        task = self.core.submit("owner", key, Request(
            "flow", capability, key, digest(b"x"), self.until))
        self.core.authorize("owner", task, node, self.pin, self.until)
        return task

    def test_recheck_after_commit_before_generic_driver_receives_input(self):
        from unittest.mock import patch
        for durable in (False, True):
            with self.subTest(durable=durable):
                reg = NodeRegistry(budget_core=self.core if durable else None)
                reg.register_principal(Principal("offline", "local"))
                reg.register_node(NodeRegistration("a", "offline", ("cpu.digest.v1",), "local", self.pin))
                driver = Echo(reg, "a")
                task = self.ready("committed" if durable else "transient")
                operation = "_start_persistent" if durable else "_consume"
                start = getattr(reg, operation)

                def withdraw(*args, **kwargs):
                    result = start(*args, **kwargs)
                    self.assertEqual(self.core.status("owner", task)["state"], "running")
                    self.core.cancel("owner", task)
                    return result

                with patch.object(reg, operation, withdraw), patch.object(driver, "_invoke", wraps=driver._invoke) as sent:
                    with self.assertRaises(PermissionError):
                        driver.execute_task(self.core, task, input_bytes=b"x")
                    sent.assert_not_called()
                self.assertEqual(reg.quota_status("offline")["used"], 1)
                self.assertTrue(self.core.resources("owner"))
                current = self.core.status("owner", task)
                self.assertEqual(current["state"], "cancel_requested")
                with self.core._transaction(False) as db:
                    session, = db.execute("SELECT session_ref FROM attempts WHERE id=?",
                                          (current["current_attempt"],)).fetchone()
                self.core.confirm_stopped("owner", task, current["current_attempt"], session=session,
                                          evidence_hash=digest(b"offline echo never invoked"), verified_stopped=True)
                self.assertFalse(self.core.resources("owner"))

    def test_process_exit_before_driver_io_rolls_back_claim_and_session(self):
        import subprocess
        import sys
        worker = """
import os, sys
from pathlib import Path
from tests.test_v4_nodes import Core, Echo, NodeRegistration, NodeRegistry, Principal
config, task, pin, phase = sys.argv[1:]
core = Core(Path(config), "owner", slots=3)
registry = NodeRegistry()
registry.register_principal(Principal("p", "local"))
registry.register_node(NodeRegistration("a", "p", ("cpu.digest.v1",), "local", pin))
dispatch = core._dispatch
def interrupt(*args):
    if phase == "after":
        assert dispatch(*args)
    os._exit(41)
core._dispatch = interrupt
Echo(registry, "a").execute_task(core, task, input_bytes=b"x")
"""
        for phase in ("before", "after"):
            task = self.ready(phase)
            before = self.core.events("owner", task)
            result = subprocess.run([sys.executable, "-B", "-c", worker, str(self.config), task,
                                     self.pin, phase], timeout=15)
            self.assertEqual(result.returncode, 41)
            reopened = Core(self.config, "owner", slots=3)
            self.assertEqual(reopened.status("owner", task)["state"], "queued")
            self.assertEqual(reopened.events("owner", task), before)
            self.assertFalse(reopened.resources("owner"))
            self.assertEqual(self.driver.execute_task(reopened, task, input_bytes=b"x")[0]["state"], "review")

    def test_implicit_capability_no_budget_on_rejection_or_replay(self):
        bad = self.ready("image", capability="gpu.image.v1")
        with self.assertRaises(PermissionError):
            self.driver.execute_task(self.core, bad, input_bytes=b"x")
        self.assertEqual(self.core.status("owner", bad)["state"], "queued")
        self.assertFalse(self.core.resources("owner"))
        self.assertIsNone(self.driver.execute_task(self.core, self.ready("wrong"), input_bytes=b"z"))
        self.assertEqual(self.reg.quota_status("p")["used"], 0)
        task = self.ready("good")
        self.driver.execute_task(self.core, task, input_bytes=b"x")
        self.assertIsNone(self.driver.execute_task(self.core, task, input_bytes=b"x"))
        self.assertEqual(self.reg.quota_status("p")["used"], 1)
        self.assertIsNone(self.reg.quota_status("p")["actual_cost"])

    def test_unknown_holds_node_capacity_even_across_registries(self):
        first = self.ready("one")
        ticket = self.core.claim(first, "a", self.pin)
        self.assertTrue(self.core.dispatch(ticket, "a", self.pin, b"x", "session"))
        self.core.lost(ticket)
        other = self.ready("two")
        reopened = Core(self.config, "owner", slots=3)
        self.assertIsNone(Echo(self.registry(), "a").execute_task(reopened, other, input_bytes=b"x"))
        self.assertEqual(self.core.status("owner", other)["state"], "queued")
        self.assertEqual(len(self.core.resources("owner")), 1)
        self.core.confirm_stopped("owner", first, ticket.attempt, session="session",
                                  evidence_hash=digest(b"stopped"), verified_stopped=True)
        self.assertEqual(self.driver.execute_task(reopened, other, input_bytes=b"x")[0]["state"], "review")

    def test_two_nodes_one_principal_last_unit_race(self):
        reg = self.registry(limit=1)
        gate = Barrier(2, timeout=5)

        def run(node):
            task = self.ready(node, node)
            gate.wait()
            try:
                return Echo(reg, node).execute_task(self.core, task, input_bytes=b"x")[0]["state"]
            except QuotaExhaustedError:
                return self.core.status("owner", task)["state"]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(run, ["a", "b"]), ["queued", "review"])
        self.assertEqual(reg.quota_status("p")["remaining"], 0)

    def test_registration_is_serialized_with_admission(self):
        other = Principal("other", "local")
        entered = Event()

        def register():
            entered.set()
            self.reg.register_principal(other)
            self.reg.register_node(NodeRegistration("c", "other", ("cpu.digest.v1",), "local", self.pin))

        with ThreadPoolExecutor(1) as pool:
            with self.reg._lock:
                worker = pool.submit(register)
                self.assertTrue(entered.wait(3))
                self.assertFalse(worker.done())
                self.assertEqual(self.reg.nodes_for("cpu.digest.v1", principal_id="other"), [])
            worker.result(timeout=3)
        self.assertEqual(self.reg.principal_of("c"), other)
        self.reg.check_and_consume("c", 2)
        with self.assertRaises(ValueError):
            self.reg.register_principal(other)
        self.assertEqual(self.reg.quota_status("other")["used"], 2)

    def test_local_budget_window_starts_at_dispatch_after_wait(self):
        from unittest.mock import patch
        stamp = [100]
        reg = NodeRegistry(clock=lambda: stamp[0])
        reg.register_principal(Principal("p", "local", max_budget_units=1, window_seconds=60))
        reg.register_node(NodeRegistration("a", "p", ("cpu.digest.v1",), "local", self.pin))
        driver = Echo(reg, "a")
        task = self.ready("wait")
        dispatch = self.core._dispatch

        def delayed(*args):
            result = dispatch(*args)
            stamp[0] = 190
            return result

        with patch.object(self.core, "_dispatch", delayed):
            driver.execute_task(self.core, task, input_bytes=b"x")
        stamp[0] = 249
        self.assertEqual(reg.quota_status("p")["used"], 1)
        with self.assertRaises(QuotaExhaustedError):
            reg.check_and_consume("a")
        stamp[0] = 250
        self.assertEqual(reg.quota_status("p")["used"], 0)

    def test_local_clock_failure_inside_claim_rolls_back_before_send(self):
        from unittest.mock import patch
        for last in (99, float("nan")):
            with self.subTest(last=last):
                task = self.ready("invalid" if last == 99 else "nan")
                stamps = iter((100, last, 100))
                reg = NodeRegistry(clock=lambda: next(stamps))
                reg.register_principal(Principal("p", "local"))
                reg.register_node(NodeRegistration("a", "p", ("cpu.digest.v1",), "local", self.pin))
                driver = Echo(reg, "a")
                before = self.core.events("owner", task)
                with patch.object(driver, "_invoke", wraps=driver._invoke) as sent:
                    with self.assertRaises(PermissionError):
                        driver.execute_task(self.core, task, input_bytes=b"x")
                    sent.assert_not_called()
                self.assertEqual(self.core.events("owner", task), before)
                self.assertFalse(self.core.resources("owner"))
                self.assertEqual(reg.quota_status("p")["used"], 0)

    def test_invalid_local_clock_cannot_erase_usage_or_dispatch(self):
        stamp = [100]
        reg = NodeRegistry(clock=lambda: stamp[0])
        reg.register_principal(Principal("p", "local", max_budget_units=2, window_seconds=60))
        reg.register_node(NodeRegistration("a", "p", ("cpu.digest.v1",), "local", self.pin))
        self.assertEqual(reg.check_and_consume("a")["remaining"], 1)
        task = self.ready("clock")
        for invalid in (float("nan"), float("inf"), 99, True):
            stamp[0] = invalid
            with self.assertRaises(PermissionError):
                Echo(reg, "a").execute_task(self.core, task, input_bytes=b"x")
            self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        stamp[0] = 159
        self.assertEqual(reg.quota_status("p")["used"], 1)
        stamp[0] = 160
        self.assertEqual(reg.quota_status("p")["used"], 0)
        stamp[0] = 159
        with self.assertRaises(PermissionError):
            reg.check_and_consume("a")

    def test_codex_registration_does_not_speak_acp(self):
        self.reg.register_node(NodeRegistration("c", "p", ("cpu.digest.v1",), "codex_stdio", self.pin))
        with self.assertRaises(ValueError):
            ACPStdioDriver(self.reg, "c", ["unused"])
