"""Explicit project scope, artifact certification and transactional closure."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import instance_archive, studio_server
from cognitive_os.task_core import Core, cpu, handoff, local, projects
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class Projects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "fixture")
        self.core = Core(self.config, cpu.OWNER)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.deadline = int(time.time()) + 1200
        self.project = "1"*32
        self.empty = self.post("create_project", confirmed=True)
        self.submit = dict(request="a"*32, values=[66,19], deadline=self.deadline)

    def post(self, operation, **args):
        return self.app.local_request("cpuTask", dict(operation=operation, project=self.project, **args))

    def summary(self):
        return projects.listing(self.core.path)[0]

    def close(self):
        return self.post("close_project", seal=self.summary()["seal"], confirmed=True)

    def ready(self):
        item = self.post("submit", **self.submit)
        self.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                  until=self.deadline, confirmed=True)
        return item

    def test_lookup_after_expiry_does_not_move_tasks_or_renew_deadlines(self):
        from unittest.mock import patch
        args = dict(self.submit, operation="lookup_request")
        self.assertIsNone(cpu.command(self.core.path, args)["task"])
        task = self.post("submit", **self.submit)["task"]
        before = self.core.path.read_bytes()
        with patch("cognitive_os.task_core.cpu.time.time", return_value=self.deadline+1):
            self.assertIsNone(cpu.command(self.core.path, args)["task"])
            reply = self.post("lookup_request", **self.submit)
            self.assertEqual((reply["project"], reply["task"], reply["state"]),
                             (self.project, task, "waiting_authorization"))
            for bad in (dict(deadline=self.deadline+1), dict(values=[67, 20]), dict(confirmed=True)):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post("lookup_request", **dict(self.submit, **bad))
        self.assertEqual(before, self.core.path.read_bytes())

    def test_closed_request_is_exact_scoped_and_read_only(self):
        with self.assertRaises(PermissionError):
            self.post("check_closed_request", seal=self.empty["seal"], **self.submit)
        task = self.post("submit", **self.submit)["task"]
        self.post("cancel", task=task, confirmed=True)
        closed = self.close()
        ref = dict(self.submit, seal=closed["seal"])
        before = self.core.path.read_bytes()
        found = self.post("check_closed_request", **ref)
        self.assertEqual(found, dict(project=self.project, request=self.submit["request"],
                                     seal=closed["seal"], read_only=True, task=task, state="cancelled"))
        missing = self.post("check_closed_request", **dict(ref, request="b"*32))
        self.assertIsNone(missing["task"])
        for bad in (dict(values=[65,18]), dict(deadline=self.deadline+1), dict(seal=self.empty["seal"]),
                    dict(request=True), dict(confirmed=True)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post("check_closed_request", **dict(ref, **bad))
        self.assertEqual(before, self.core.path.read_bytes())

    def test_explicit_joint_queue_prioritizes_waiter_under_one_budget(self):
        from cognitive_os.task_core import cpu_batch
        from cognitive_os.task_core.nodes import Principal

        def ready(num, deadline):
            item = self.post("submit", request=f"{num:032x}", values=[num, 1], deadline=deadline)
            auth = self.post("authorize", task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                             until=deadline, confirmed=True)
            return {**{k:auth[k] for k in ("task", "revision", "fingerprint")}, "project":self.project}

        oldest = ready(1, self.deadline)
        self.project = "2"*32
        self.post("create_project", confirmed=True)
        for i in range(8):
            peer = ready(10+i, self.deadline)
            self.post("execute", **{k:v for k, v in peer.items() if k != "project"})
        urgent = ready(2, self.deadline - 100)
        outside = ready(3, self.deadline - 200)
        policy = dict(principal=Principal("host", "local", max_budget_units=1),
                      confirmed=True, stop=lambda: False)
        path = self.core.path
        with self.assertRaises(PermissionError):
            cpu_batch.run_projects(path, [urgent, dict(oldest, project=self.project)], **policy)
        with self.assertRaises(ValueError):
            cpu_batch.run_projects(path, [urgent, dict(oldest, project=None)], **policy)
        self.assertIsNone(self.core.status("owner", urgent["task"])["current_attempt"])
        result = cpu_batch.run_projects(path, [urgent, oldest], **policy)
        self.assertEqual(result["review"], [oldest["task"]])
        self.assertEqual(result["reason"], "budget")
        self.assertEqual(cpu_batch.run_projects(path, [urgent], **policy)["reason"], "budget")
        for entry in (urgent, outside):
            self.assertIsNone(self.core.status("owner", entry["task"])["current_attempt"])

    def test_project_scope_and_stale_snapshot(self):
        item = self.ready()
        task = item["task"]
        self.app.local_request("cpuTask", dict(operation="create_project", project="2"*32, confirmed=True))
        for extra in ({}, {"project":"2"*32}):
            with self.assertRaises(PermissionError):
                self.app.local_request("cpuTask", dict(operation="inspect", task=task, **extra))
        with self.assertRaises(ValueError):
            studio_server.dispatch(self.app, "cpuTask", dict(operation="projects"), request_role="test")
        with self.assertRaises(PermissionError):
            self.close()
        done = self.post("execute", task=task, revision=1, fingerprint=item["fingerprint"])
        with self.assertRaises(PermissionError):
            self.close()
        self.post("review", task=task, attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                  expected=47, accept=True, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("close_project", seal=self.empty["seal"], confirmed=True)
        original = cpu.object_path(self.core.path, done["attempt"])
        original.write_bytes(b"48")
        with self.assertRaises(ValueError):
            self.close()
        original.write_bytes(b"47")
        self.assertEqual(self.close()["state"], "closed")
        with self.assertRaises(PermissionError):
            self.post("submit", **{**self.submit, "request":"b"*32})
        self.assertEqual(self.post("inspect", task=task)["result"], 47)
        anchor = instance_archive.build(self.config.parent, self.root / "backup")
        instance_archive.build(self.root / "backup", self.root / "restore", anchor)

    def test_closed_result_pages_omit_cancelled_and_survive_cold_restore(self):
        import json
        from unittest.mock import patch
        from tests.probe_v4_continuity import restore
        from cognitive_os.task_core import digest
        accepted = []
        for i in range(2):
            self.submit.update(request=str(i)*32, values=[i, 10**15])
            item = self.ready()
            done = self.post("execute", task=item["task"], revision=1, fingerprint=item["fingerprint"])
            self.post("review", task=item["task"], attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                      expected=i-10**15, accept=True, confirmed=True)
            accepted.append(done)
        other = self.post("submit", request="d"*32, values=[101, 48], deadline=self.deadline)
        self.post("cancel", task=other["task"], confirmed=True)
        args = dict(seal=self.summary()["seal"], page=1, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("export_project", **args)
        self.close()
        for bad in (dict(seal=self.empty["seal"]), dict(confirmed=1), dict(page=0), dict(page=True), dict(page=2)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post("export_project", **{**args, **bad})
        before = self.core.path.read_bytes()
        with patch.object(cpu, "owner_core", side_effect=AssertionError("writer")):
            bundle = self.post("export_project", **args)
        self.assertEqual(before, self.core.path.read_bytes())
        self.assertEqual(digest(bundle["payload"].encode()), bundle["digest"])
        self.assertNotIn(other["task"], bundle["payload"])
        rows = json.loads(bundle["payload"])["results"]
        self.assertEqual([row["task"] for row in rows], [d["task"] for d in accepted])
        self.assertEqual([row["result"] for row in rows], [-10**15, 1-10**15])
        with patch.object(projects, "RESULTS_PER_PAGE", 1):
            last = self.post("export_project", **dict(args, page=2))
            self.assertEqual(json.loads(last["payload"])["results"], rows[1:])
        archive = self.root / "cold"
        anchor = instance_archive.build(self.config.parent, archive)
        self.app = CoreWorkspace(restore(self.root, archive, anchor, "copy").path)
        self.assertEqual(bundle, self.post("export_project", **args))
        cpu.object_path(self.app.path, accepted[1]["attempt"]).write_bytes(b"bad")
        with patch.object(projects, "RESULTS_PER_PAGE", 1), self.assertRaises(ValueError):
            self.post("export_project", **args)

    def test_incomplete_closure_cannot_be_packaged_or_claimed(self):
        item = self.ready()
        task = item["task"]
        with self.core._transaction() as db:
            db.execute("UPDATE workflows SET state='closed' WHERE id=?", (projects.flow(self.project),))
        before = self.core.path.read_bytes()
        with self.subTest("package"), self.assertRaises(ValueError):
            handoff.build_package(self.core.path, revision_ref="a"*40)
        with self.subTest("claim"), self.assertRaises(PermissionError):
            self.core.claim(task, local.NODE, local.pin())
        self.assertEqual(self.core.path.read_bytes(), before)

    def test_open_project_with_closure_event_cannot_be_handed_off(self):
        from cognitive_os.task_core import event
        item = self.ready()
        with self.core._transaction() as db:
            event(db, item["task"], "project_closed", receipt=self.empty["seal"])
        with self.assertRaisesRegex(ValueError, "project closure"):
            handoff.build_package(self.core.path, revision_ref="a"*40)
        with self.assertRaisesRegex(ValueError, "project closure"):
            instance_archive.build(self.config.parent, self.root / "open-seal")
        with self.assertRaises(PermissionError):
            self.core.claim(item["task"], local.NODE, local.pin())
        self.assertFalse(self.core.resources(cpu.OWNER))

    def test_first_project_seal_must_follow_every_terminal_decision(self):
        first = self.ready()
        other = self.post("submit", request="b"*32, values=[52, 41], deadline=self.deadline)
        done = self.post("execute", task=first["task"], revision=1, fingerprint=first["fingerprint"])
        self.post("review", task=first["task"], attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                  expected=47, accept=True, confirmed=True)
        self.post("cancel", task=other["task"], confirmed=True)
        seal = self.close()["seal"]
        self.assertEqual(self.post("check_project", seal=seal)["state"], "closed")
        for task, kind in ((first["task"], "accepted"), (other["task"], "cancelled")):
            # Put the other task's closure before this decision, preserving
            # the local order of each task's own events.
            with self.core._transaction() as db:
                for event in (kind, "project_closed"):
                    db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind=?",
                               (task, event))
            with self.subTest(kind=kind, op="check"), self.assertRaises(ValueError):
                self.post("check_project", seal=seal)
            with self.subTest(kind=kind, op="export"), self.assertRaises(ValueError):
                self.post("export_project", seal=seal, page=1, confirmed=True)
            with self.subTest(kind=kind, op="handoff"), self.assertRaises(ValueError):
                handoff.build_package(self.core.path, revision_ref="a"*40)
            with self.subTest(kind=kind, op="archive"), self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, self.root / kind)
            with self.core._transaction() as db:
                db.execute("UPDATE events SET seq=seq+(SELECT max(seq)+1 FROM events) WHERE kind='project_closed'")
            self.assertEqual(self.post("check_project", seal=seal)["state"], "closed")

    def test_check_and_repeated_closure_require_valid_receipts_without_new_events(self):
        from unittest.mock import patch
        item = self.ready()
        task = item["task"]
        done = self.post("execute", task=task, revision=1, fingerprint=item["fingerprint"])
        self.post("review", task=task, attempt=done["attempt"], artifact_digest=done["artifact_digest"],
                  expected=47, accept=True, confirmed=True)
        seal = self.summary()["seal"]
        def check():
            return self.post("check_project", seal=seal)
        with patch.object(cpu, "owner_core", side_effect=AssertionError("read must not open a writer")):
            self.assertEqual(check()["state"], "open")
            with self.assertRaises(PermissionError):
                self.post("check_project", seal=self.empty["seal"])
        with self.core._transaction() as db:
            from cognitive_os.task_core import event
            event(db, task, "project_closed", receipt=seal)
        for call in (check, self.close):
            with self.assertRaisesRegex(ValueError, "project closure"):
                call()
        with self.core._transaction() as db:
            db.execute("DELETE FROM events WHERE kind='project_closed'")
        self.assertEqual(self.close(), check())
        self.assertEqual(self.close(), check())
        output = cpu.object_path(self.core.path, done["attempt"])
        output.write_bytes(b"48")
        for call in (check, self.close):
            with self.assertRaises(ValueError):
                call()
        output.write_bytes(b"47")
        with self.core._transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind='project_closed'").fetchone()[0], 1)
            db.execute("UPDATE events SET receipt_ref=? WHERE kind='project_closed'", ("0"*64,))
        for call in (check, self.close, lambda: instance_archive.build(self.config.parent, self.root / "broken")):
            with self.assertRaisesRegex(ValueError, "project closure"):
                call()

    def test_wrong_review_cannot_close_or_supply_a_result(self):
        done = self.ready()
        task = done["task"]
        item = self.post("execute", task=task, revision=1, fingerprint=done["fingerprint"])
        self.post("review", task=task, attempt=item["attempt"], artifact_digest=item["artifact_digest"],
                  expected=47, accept=True, confirmed=True)
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", ("1"*64, item["attempt"]))
        def history():
            return self.app.local_request("taskControl", dict(operation="review_history", task=task))
        for check in (self.close, history, lambda: self.post("inspect", task=task),
                      lambda: instance_archive.build(self.config.parent, self.root / "broken")):
            with self.assertRaisesRegex(ValueError, "calculation acceptance mismatch"):
                check()
        self.assertEqual(self.summary()["state"], "open")

    def test_cancel_after_rejection_preserves_receipt_for_closure(self):
        done = self.ready()
        task = done["task"]
        item = self.post("execute", task=task, revision=1, fingerprint=done["fingerprint"])
        self.post("review", task=task, attempt=item["attempt"], artifact_digest=item["artifact_digest"],
                  expected=0, accept=False, confirmed=True)
        self.post("cancel", task=task, confirmed=True)
        receipt = cpu.object_path(self.core.path, item["attempt"])
        receipt.write_bytes(b"48")
        with self.assertRaises(ValueError):
            self.close()
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "incomplete")
        receipt.write_bytes(b"47")
        self.assertEqual(self.close()["state"], "closed")
        self.assertTrue(instance_archive.build(self.config.parent, self.root / "closed"))

    def test_unknown_and_cancel_requested_hold(self):
        info = self.ready()
        task = info["task"]
        ticket = self.core.claim(task, "local-difference", info["pin"])
        self.core.dispatch(ticket, "local-difference", info["pin"], b"[66,19]", "running")
        self.core.lost(ticket)
        with self.assertRaises(PermissionError):
            self.close()
        self.post("cancel", task=task, confirmed=True)
        with self.assertRaises(PermissionError):
            self.close()
        self.assertTrue(self.core.resources("owner"))

    def test_close_submit_race(self):
        def race(op):
            try:
                if op:
                    return self.post("submit", **self.submit)["state"]
                return self.post("close_project", seal=self.empty["seal"], confirmed=True)["state"]
            except (ValueError, PermissionError):
                return "refused"

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(race, (False, True)))
        self.assertEqual(results.count("refused"), 1)
        current = self.summary()
        self.assertIn((current["state"], current["tasks"]), [("open",1), ("closed",0)])

    def test_workspace_reads_tasks_rooms_metrics_and_projects_in_one_transaction(self):
        from unittest.mock import patch
        import sqlite3
        ready = self.ready()
        connections = []
        connect = sqlite3.connect

        def observe(target, *args, **kwargs):
            if str(target).startswith(self.core.path.as_uri()):
                connections.append(str(target))
            return connect(target, *args, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=observe):
            snapshot = self.app.snapshot()
        self.assertEqual(connections, [self.core.path.as_uri() + "?mode=ro"])
        self.assertEqual(snapshot["projects"][0]["blocked"], [ready["task"]])
        self.assertEqual(snapshot["workbench"]["handoff"]["by_state"], {"queued": 1})
        self.assertEqual(snapshot["tasks"][0]["state"], "queued")
        self.assertTrue(snapshot["cpu_difference"])
        self.assertFalse(snapshot["read_only"])

    def test_concurrent_commit_visible_only_in_following_snapshot(self):
        from contextlib import closing
        import sqlite3
        from unittest.mock import patch
        from cognitive_os.task_core import inspection

        item = self.ready()
        # Only this disposable fixture uses WAL so the second connection can
        # finish committing while the first snapshot is still being assembled.
        with closing(sqlite3.connect(self.core.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        # Commit between the task listing and the summary, regardless of
        # whether the listing is streamed or materialized.
        summary = inspection._summary

        def cancel_before_summary(*args, **kwargs):
            self.core.cancel(cpu.OWNER, item["task"])
            self.assertEqual(self.core.status(cpu.OWNER, item["task"])["state"], "cancelled")
            return summary(*args, **kwargs)

        with patch.object(inspection, "_summary", side_effect=cancel_before_summary) as hook:
            first = self.app.snapshot()
            hook.assert_called_once()
        for snapshot, state, blocked in ((first, "queued", [item["task"]]),
                                         (self.app.snapshot(), "cancelled", [])):
            self.assertEqual(snapshot["tasks"][0]["state"], state)
            self.assertEqual(snapshot["workbench"]["handoff"]["by_state"], {state: 1})
            self.assertEqual(snapshot["projects"][0]["blocked"], blocked)

    def test_renew_after_early_expiry_only_before_deadline(self):
        from unittest.mock import patch
        item = self.post("submit", **self.submit)
        grant = dict(task=item["task"], fingerprint=item["fingerprint"], pin=item["pin"], confirmed=True)
        self.post("authorize", **grant, until=self.deadline-300)
        request = dict(grant, revision=1, previous_pin=item["pin"], until=self.deadline)
        with self.assertRaises(PermissionError):
            self.post("renew", **request)
        with patch("time.time", return_value=self.deadline):
            with self.assertRaises(PermissionError):
                self.post("renew", **request)
        with patch("time.time", return_value=self.deadline-200):
            for bad in (dict(confirmed=1), dict(pin="0"*64), dict(previous_pin="0"*64),
                        dict(fingerprint="0"*64), dict(revision=2)):
                with self.assertRaises(PermissionError):
                    self.post("renew", **dict(request, **bad))
            renewed = self.post("renew", **request)
        self.assertEqual(renewed["revision"], 2)
        self.assertIsNone(renewed["attempt"])
        with self.assertRaises(PermissionError):
            self.post("execute", task=item["task"], fingerprint=item["fingerprint"], revision=1)
        self.assertTrue(self.post("execute", task=item["task"], fingerprint=item["fingerprint"],
                                  revision=2)["executed"])
        with self.assertRaises(PermissionError):
            self.post("renew", **dict(request, revision=2))

    def test_competing_replacements_do_not_issue_two_grants(self):
        from threading import Barrier
        from unittest.mock import patch
        with patch("cognitive_os.task_core.local.pin", return_value="f"*64):
            item = self.ready()
        current = self.post("inspect", task=item["task"])
        barrier = Barrier(2)
        original = Core.authorize

        def race(*args, **kwargs):
            barrier.wait(timeout=10)
            return original(*args, **kwargs)

        def renew(_):
            try:
                return self.post("renew", task=item["task"], fingerprint=item["fingerprint"], revision=1,
                                 previous_pin=item["pin"], pin=current["pin"], confirmed=True,
                                 until=self.deadline)["revision"]
            except PermissionError:
                return 0

        with patch.object(Core, "authorize", race), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(renew, range(2))), [0, 2])
        self.assertIsNone(self.post("inspect", task=item["task"])["attempt"])
