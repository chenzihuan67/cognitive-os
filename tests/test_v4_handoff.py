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
