from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, Request, digest, handoff
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Core(initialize(root / "isolated"), "owner", slots=2)
        self.core.workflow("owner", "flow", "p", "goal")
        self.workspace = CoreWorkspace(self.core.path)
        self.until = int(time.time()) + 120
        self.task = self.submit("first")

    def submit(self, key):
        return self.core.submit("owner", key, Request(
            "flow", "cpu.digest.v1", key, digest(b"source"), self.until))

    def call(self, op, **args):
        return self.workspace.local_request("handoffAction", dict(operation=op, **args))

    def test_rebuilt_digest_cannot_hide_or_duplicate_work_or_lease(self):
        pin = digest(b"node")
        self.core.authorize("owner", self.task, "worker", pin, self.until)
        ticket = self.core.claim(self.task, "worker", pin)
        self.assertIsNotNone(ticket)
        package = self.call("build", revision_ref="r1")
        self.assertTrue(package["active_leases"])
        for change in (dict(pending_pool=[]), dict(active_leases=[]), dict(unresolved=False),
                       dict(pending_pool=package["pending_pool"] * 2), dict(slots=True),
                       dict(extra="untrusted"), dict(schema="cognitive-os-handoff:1")):
            fake = deepcopy(package)
            fake.update(change)
            del fake["package_digest"]
            fake["package_digest"] = digest(handoff._canonical(fake))
            with self.assertRaises(ValueError):
                self.call("verify", package=fake)
        self.assertEqual(self.call("verify", package=package)["needs_stop_verification"], [self.task])

    def test_revision_pin_and_changed_authority(self):
        pkg = self.call("build", revision_ref="r1")
        self.assertFalse(self.call("verify", package=pkg)["revision_verified"])
        self.assertTrue(self.call("verify", package=pkg, expected_revision="r1")["revision_verified"])
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg, expected_revision="r2")
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg, approve=True)
        self.core.authorize("owner", self.task, "worker", digest(b"node"), self.until)
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg)
        fresh = self.call("build", revision_ref="r1")
        self.submit("second")
        with self.assertRaises(ValueError):
            self.call("verify", package=fresh)

    def test_attempt_or_event_change_without_appending_invalidates_checkpoint(self):
        pin = digest(b"node")
        self.core.authorize("owner", self.task, "worker", pin, self.until)
        ticket = self.core.claim(self.task, "worker", pin)
        self.core.dispatch(ticket, "worker", pin, b"source", "private_session")
        pkg = self.call("build", revision_ref="r1")
        self.assertNotIn("private_session", str(pkg))
        self.assertNotIn(ticket.secret, str(pkg))
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET session_ref='changed' WHERE id=?", (ticket.attempt,))
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg)
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET session_ref='private_session' WHERE id=?", (ticket.attempt,))
            db.execute("UPDATE events SET at=at+1 WHERE attempt=?", (ticket.attempt,))
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg)

    def test_cannot_seal_missing_grant_or_dispatch_even_with_new_package_digest(self):
        pin = digest(b"worker")
        self.core.authorize("owner", self.task, "worker", pin, self.until)
        for kind in ("authorized", "running"):
            with self.subTest(kind=kind):
                if kind == "running":
                    ticket = self.core.claim(self.task, "worker", pin)
                    self.core.dispatch(ticket, "worker", pin, b"source", "session")
                    self.core.lost(ticket)
                valid = self.call("build", revision_ref="current")
                with self.core._transaction() as db:
                    event = db.execute("SELECT * FROM events WHERE kind=?", (kind,)).fetchone()
                    db.execute("DELETE FROM events WHERE kind=?", (kind,))
                try:
                    with self.assertRaises(ValueError):
                        self.call("build", revision_ref="current")
                    with self.assertRaises(ValueError):
                        self.call("verify", package=valid)
                finally:
                    with self.core._transaction() as db:
                        db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", tuple(event))
                self.assertTrue(self.call("verify", package=valid)["verified"])

    def test_invalid_budget_record_cannot_be_sealed_or_verified(self):
        from .test_v4_budget import registry
        from .test_v4_nodes import Echo
        reg = registry(self.core)
        self.core.authorize("owner", self.task, "a", reg.node("a").pin, self.until)
        Echo(reg, "a").execute_task(self.core, self.task, input_bytes=b"source")
        pkg = self.call("build", revision_ref="r1")
        self.assertTrue(self.call("verify", package=pkg)["verified"])
        with self.core._transaction() as db:
            db.execute("UPDATE events SET receipt_ref='{}' WHERE kind GLOB 'host_budget_*'")
        with self.assertRaises(ValueError):
            self.call("verify", package=pkg)
        with self.assertRaises(ValueError):
            self.call("build", revision_ref="r1")

    def test_local_evidence_counts_generic_receipts_and_rechecks_changed_snapshot(self):
        from unittest.mock import patch
        pin = digest(b"node")
        self.core.authorize("owner", self.task, "worker", pin, self.until)
        ticket = self.core.claim(self.task, "worker", pin)
        self.core.dispatch(ticket, "worker", pin, b"source", "session")
        self.core.completed(ticket, "worker", pin, "session", ticket.attempt, b"result")
        token = self.call("build", revision_ref="a"*40)["package_digest"]
        args = dict(revision_ref="a"*40, package_digest=token, page=1, confirmed=True)
        report = handoff.check_evidence(self.core.path, **args)
        self.assertEqual((report["ledger_only"], report["domain"]), (1, 0))
        self.assertNotIn(self.task, str(report))
        check = handoff._checked_snapshot

        def changed(*pos):
            data = check(*pos)
            self.submit("concurrent")
            return data

        with patch.object(handoff, "_checked_snapshot", changed), self.assertRaisesRegex(ValueError, "authority changed"):
            handoff.check_evidence(self.core.path, **args)

    def test_closed_review_distinguishes_last_attempt_without_claiming_completion(self):
        revision = "d"*40
        def audit(page=1, **overrides):
            token = self.call("build", revision_ref=revision)["package_digest"]
            args = dict(revision_ref=revision, package_digest=token, page=page, confirmed=True, closed=True)
            return handoff.check_evidence(self.core.path, **dict(args, **overrides))
        empty = audit()
        self.assertEqual((empty["total"], empty["pages"], empty["checked"]), (0, 0, 0))
        pin = digest(b"node")
        self.core.cancel("owner", self.task)
        for index in range(3):
            task = self.submit("closed"+str(index))
            self.core.authorize("owner", task, "worker", pin, self.until)
            ticket = self.core.claim(task, "worker", pin)
            if index:
                self.core.dispatch(ticket, "worker", pin, b"source", "session")
            if index == 1:
                self.core.lost(ticket)
                self.core.confirm_stopped("owner", task, ticket.attempt, session="session",
                                          evidence_hash=digest(b"stopped"), verified_stopped=True)
            else:
                if index == 2:
                    self.core.completed(ticket, "worker", pin, "session", ticket.attempt, b"result")
                self.core.cancel("owner", task)
        for i in range(5):
            self.core.cancel("owner", self.submit("cancel"+str(i)))
        before = self.core.path.read_bytes()
        first, last = audit(), audit(2)
        self.assertEqual((first["total"], first["pages"], last["checked"]), (9, 2, 1))
        self.assertEqual(first["outcomes"], dict(failed=1, cancelled=7))
        self.assertEqual(first["latest_stop"], dict(no_attempt=5, not_sent=1, owner_verified_stop=1,
                                                    parser_rejected=0, driver_completed=1))
        self.assertEqual(last["latest_stop"]["no_attempt"], 1)
        self.assertNotIn(self.task, str(first))
        for bad in (dict(confirmed=1), dict(closed=1), dict(page=3), dict(package_digest=empty["package_digest"])):
            with self.assertRaises((ValueError, PermissionError)):
                audit(**bad)
        self.assertEqual(before, self.core.path.read_bytes())
        with self.core._transaction() as db:
            db.execute("UPDATE stops SET evidence_hash=? WHERE source='not_sent'", (digest(b"wrong"),))
        with self.assertRaises(ValueError):
            audit()

    def test_document_candidate_rechecks_parser_and_input_without_rewriting_package(self):
        from unittest.mock import patch
        from cognitive_os.task_core import document_domain as docs
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        item = docs.submit(self.core, "a"*32, kind="csv", content_bytes=b"private-field,1", deadline=self.until)
        task = item["task"]
        docs.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                       until=self.until, confirmed=True)
        path = self.core.path
        package = handoff.build_package(path, revision_ref="a"*40)
        self.assertNotIn("private-field", str(package))
        self.assertEqual(handoff.verify_package(path, package)["resumable_tasks"], [task])
        with patch.object(docs, "parser_pin", return_value="f"*64):
            result = handoff.check_local_package(path, revision_ref="a"*40, package_digest=package["package_digest"])
            self.assertEqual(result["resumable_tasks"], [])
            self.assertEqual(result["needs_authorization"], [self.task, task])
            self.assertEqual(handoff.build_package(path, revision_ref="a"*40), package)
        self.assertEqual(handoff.verify_package(path, package)["resumable_tasks"], [task])
        docs._obj_path(path, "inputs", item["input_hash"]).write_bytes(b"changed")
        with self.assertRaises((ValueError, PermissionError)):
            handoff.verify_package(path, package)

    def test_resume_projection_is_read_only_and_expiry_is_live(self):
        from unittest.mock import patch
        pin = digest(b"node")
        ready = self.submit("ready")
        review = self.submit("review")
        short = self.submit("short")
        blocked = self.core.submit("owner", "child", Request(
            "flow", "cpu.digest.v1", "child", digest(b"source"), self.until, parent=review))
        for task in (ready, review, short, blocked):
            self.core.authorize("owner", task, "worker", pin, self.until - 60 if task == short else self.until)
        ticket = self.core.claim(review, "worker", pin)
        self.core.dispatch(ticket, "worker", pin, b"source", "session")
        self.core.completed(ticket, "worker", pin, "session", ticket.attempt, b"result")
        package = self.call("build", revision_ref="current")
        with patch("time.time", return_value=self.until - 60):
            result = self.call("verify", package=package)
        self.assertEqual(result["needs_review"], [review])
        self.assertEqual(result["needs_authorization"], [self.task, short])
        self.assertEqual(result["blocked_dependencies"], [blocked])
        self.assertEqual(result["resumable_tasks"], [ready])
        with patch("time.time", return_value=self.until):
            later = self.call("verify", package=package)
        self.assertEqual(later["resumable_tasks"], [])
        self.assertCountEqual(later["expired_tasks"], [self.task, ready, short, blocked])
        self.assertEqual(later["needs_review"], [review])
        self.assertEqual(self.call("build", revision_ref="current"), package)
