from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from cognitive_os.task_core import Core, Request, digest, workflow_dag as dag


class Workflow(unittest.TestCase):
    def setUp(self):
        from init_instance import initialize
        root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Core(initialize(root / "core"), "owner")
        self.core.workflow("owner", "flow", "lab", "goal")
        self.pin = digest(b"driver")
        self.deadline = int(time.time()) + 1200

    def add(self, name, until=None, **kwargs):
        task = self.core.submit("owner", name, Request("flow", "cpu.digest.v1", "sample", digest(b"x"),
                                                       self.deadline, **kwargs))
        self.core.authorize("owner", task, "local", self.pin, until or self.deadline)
        return task

    def test_parent_only_dependency_failed_then_explicit_retry(self):
        root = self.add("root", max_attempts=2)
        child = self.add("child", parent=root)
        self.assertIsNone(self.core.claim(child, "local", self.pin))
        ticket = self.core.claim(root, "local", self.pin)
        self.assertFalse(self.core.dispatch(ticket, "local", self.pin, b"wrong", "not_sent"))
        self.assertIsNone(self.core.claim(child, "local", self.pin))
        self.assertEqual(dag.dag_snapshot(self.core.path, "flow")["nodes"][1]["blocking_outcomes"], {root:"failed"})
        self.core.authorize("owner", root, "local", self.pin, self.deadline)
        ticket = self.core.claim(root, "local", self.pin)
        self.core.dispatch(ticket, "local", self.pin, b"x", "session")
        self.core.completed(ticket, "local", self.pin, "session", "answer", b"ok")
        self.core.review("owner", root, ticket.attempt, b"ok", criteria_ref="verified",
                         evidence_hash=digest(b"ok"), accept=True)
        self.assertEqual([n["task"] for n in dag.runnable_queue(self.core.path, "flow")], [child])
        self.assertIsNotNone(self.core.claim(child, "local", self.pin))

    def test_expired_grant_excluded_before_task_deadline(self):
        expiry = self.deadline - 500
        self.add("expiring", until=expiry, priority=100)
        ready = self.add("valid")
        self.assertEqual([n["task"] for n in dag.runnable_queue(self.core.path, "flow", now=expiry)], [ready])

    def test_rollback_halfway_through_diamond_and_reject_post_cancel_child(self):
        root = self.add("root")
        a = self.add("left", parent=root)
        b = self.add("right", dependencies=(root,))
        leaf = self.add("leaf", dependencies=(a,b))
        original = self.core._cancel

        def fail(db, task):
            if task == b:
                raise OSError("fixture")
            original(db, task)

        with patch.object(self.core, "_cancel", fail), self.assertRaises(OSError):
            dag.cancel_cascade(self.core, "owner", root)
        self.assertTrue(all(n["state"] == "queued" for n in dag.dag_snapshot(self.core.path, "flow")["nodes"]))
        with self.assertRaises(PermissionError):
            dag.cancel_cascade(self.core, "worker", root)
        result = dag.cancel_cascade(self.core, "owner", root)
        self.assertEqual(result["cancelled"], [root, a, b, leaf])
        with self.assertRaises(ValueError):
            self.add("late", parent=root)
