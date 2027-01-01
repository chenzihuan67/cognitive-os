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
        self.config = initialize(root / "core")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", "flow", "lab", "goal")
        self.pin = digest(b"driver")
        self.deadline = int(time.time()) + 1200

    def add(self, name, until=None, **kwargs):
        task = self.core.submit("owner", name, Request("flow", "cpu.digest.v1", "sample", digest(b"x"),
                                                       self.deadline, **kwargs))
        self.core.authorize("owner", task, "local", self.pin, until or self.deadline)
        return task

    def test_first_admission_follows_every_prerequisite_acceptance(self):
        from cognitive_os import instance_archive
        source = self.config.parent
        def validate():
            instance_archive.validate(source, instance_archive.inventory(source))
        root, other = self.add("root"), self.add("other")
        child = self.add("child", parent=root, dependencies=(other,))
        self.assertIsNone(self.core.claim(child, "local", self.pin))
        validate()
        for task in (root, other):
            ticket = self.core.claim(task, "local", self.pin)
            self.core.dispatch(ticket, "local", self.pin, b"x", "session")
            self.core.completed(ticket, "local", self.pin, "session", ticket.attempt, b"ok")
            self.core.review("owner", task, ticket.attempt, b"ok", criteria_ref="verified",
                             evidence_hash=digest(b"ok"), accept=True)
        self.assertIsNotNone(self.core.claim(child, "local", self.pin))
        validate()
        for task in (root, other):
            with self.subTest(task=task):
                with self.core._transaction() as db:
                    seq = db.execute("SELECT seq FROM events WHERE task=? AND kind='accepted'", (task,)).fetchone()[0]
                    db.execute("UPDATE events SET seq=100 WHERE seq=?", (seq,))
                try:
                    with self.assertRaises(ValueError):
                        validate()
                finally:
                    with self.core._transaction() as db:
                        db.execute("UPDATE events SET seq=? WHERE seq=100", (seq,))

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

    def test_workspace_prerequisites_match_dag_without_duplicate_parent_or_foreign_edges(self):
        import json
        from cognitive_os.task_core import inspection
        root = self.add("root")
        other = self.add("other")
        child = self.add("child", parent=root, dependencies=(root, other, root))
        rows = inspection.workspace_snapshot(self.core.path)["tasks"]
        self.assertEqual(rows[-1]["id"], child)
        self.assertEqual(rows[-1]["prerequisites"], [dict(task=root, parent=True), dict(task=other, parent=False)])
        self.assertNotIn("prerequisites", rows[0])
        self.assertNotIn("prerequisites", inspection.jobs(self.core.path, details=True)[-1])
        self.core.workflow("owner", "other", "lab", "goal")
        with self.core._transaction() as db:
            spec = json.loads(db.execute("SELECT spec FROM tasks WHERE id=?", (root,)).fetchone()[0])
            spec["workflow"] = "other"
            body = json.dumps(spec, sort_keys=True)
            db.execute("UPDATE tasks SET workflow=?,spec=?,fingerprint=? WHERE id=?",
                       ("other", body, digest(body.encode()), root))
        with self.assertRaisesRegex(ValueError, "unverified prerequisite"):
            inspection.workspace_snapshot(self.core.path)

    def test_timeline_cursor_scoped_stable_and_no_receipt_or_principal(self):
        from cognitive_os.task_core import control, event
        first, other = self.add("first"), self.add("second")
        with self.core._transaction() as db:
            for i in range(11):
                event(db, first, "host_budget_" + digest(b"fixture"), receipt="not-for-display")
            event(db, first, "unrecognized-text")
        def read(**kw):
            return control.command(self.core.path, dict(operation="timeline", task=first, **kw))
        latest = read()
        self.assertEqual(latest["total"], 14)
        self.assertEqual([e["kind"] for e in latest["events"]], ["other"] + 11*["host_budget"])
        for private in ("receipt", "not-for-display", "unrecognized-text", digest(b"fixture"), other):
            self.assertNotIn(private, str(latest))
        cursor = dict(anchor=latest["anchor"], before=latest["next_before"])
        older = read(**cursor)
        self.assertIsNone(older["next_before"])
        self.assertEqual([e["kind"] for e in older["events"]], ["authorized", "submitted"])
        foreign = self.core.events("owner", other)[0][0]
        for bad in ({"before":True}, {"before":str(foreign)}, {"before":"0"}, {"anchor":False}, {"limit":100}):
            with self.assertRaises(ValueError):
                read(**dict(cursor, **bad))
        self.core.authorize("owner", other, "local", self.pin, self.deadline)
        self.assertEqual(read(**cursor), older)
        self.core.authorize("owner", first, "local", self.pin, self.deadline)
        with self.assertRaises(ValueError):
            read(**cursor)
        with self.assertRaises(ValueError):
            read(anchor=latest["anchor"])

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

    def test_admission_pressure_promotes_old_ready_tasks_not_blocked_or_renewed(self):
        low = self.add("low")
        second = self.add("second")
        renewed = self.add("renewed")
        dependency = self.add("dependency")
        blocked = self.add("blocked", dependencies=(dependency,))
        expiry = self.deadline - 300
        expired = self.add("expires", until=expiry)
        for i in range(8):
            urgent = self.add("urgent" + str(i), priority=100)
            self.assertEqual(dag.runnable_queue(self.core.path, "flow")[0]["task"], urgent)
            self.core.cancel("owner", urgent)
        for i in range(8):
            urgent = self.add("rush" + str(i), priority=100)
            self.assertEqual(dag.runnable_queue(self.core.path, "flow")[0]["task"], urgent)
            ticket = self.core.claim(urgent, "local", self.pin)
            self.core.cancel("owner", urgent)
            self.assertTrue(ticket)
        self.core.authorize("owner", renewed, "local", self.pin, self.deadline)
        newest = self.add("latest", priority=100)
        reopened = Core(self.config, "owner")
        order = dag.runnable_queue(reopened.path, "flow", now=expiry)
        self.assertEqual([n["task"] for n in order], [low, second, dependency, newest, renewed])
        self.assertNotIn(expired, [n["task"] for n in order])
        self.assertNotIn(blocked, [n["task"] for n in order])
        ticket = self.core.claim(dependency, "local", self.pin)
        self.core.dispatch(ticket, "local", self.pin, b"x", "session")
        self.core.completed(ticket, "local", self.pin, "session", "answer", b"ok")
        self.core.review("owner", dependency, ticket.attempt, b"ok", criteria_ref="verified",
                         evidence_hash=digest(b"ok"), accept=True)
        order = dag.runnable_queue(reopened.path, "flow", now=expiry)
        self.assertEqual([n["task"] for n in order], [low, second, newest, renewed, blocked])

    def test_waiting_resource_is_eligible_and_other_workflow_does_not_age_queue(self):
        low = self.add("low")
        self.core.workflow("owner", "other", "lab", "other_goal")
        for i in range(8):
            peer = self.core.submit("owner", "peer" + str(i), Request(
                "other", "cpu.digest.v1", "sample", digest(b"x"), self.deadline))
            self.core.authorize("owner", peer, "local", self.pin, self.deadline)
            self.assertIsNotNone(self.core.claim(peer, "local", self.pin))
            self.assertIsNone(self.core.claim(low, "local", self.pin))
            self.core.cancel("owner", peer)
        high = self.add("new", priority=100)
        ready = dag.runnable_queue(self.core.path, "flow")
        self.assertEqual([r["task"] for r in ready], [high, low])
        self.assertEqual(ready[1]["state"], "waiting_resource")
        self.assertFalse(ready[1]["aged"])
        combined = dag.selected_queue(self.core.path, ("flow", "other"))
        self.assertEqual([r["task"] for r in combined], [low, high])
        self.assertTrue(combined[0]["aged"])
        with self.assertRaises(ValueError):
            dag.selected_queue(self.core.path, ())
        with self.assertRaises(ValueError):
            dag.runnable_queue(self.core.path, ("flow", "other"))
        with self.core._transaction() as db:
            db.execute("DELETE FROM events WHERE kind='authorized' AND task=?", (low,))
        with self.assertRaisesRegex(ValueError, "readiness event"):
            dag.runnable_queue(self.core.path, "flow")
