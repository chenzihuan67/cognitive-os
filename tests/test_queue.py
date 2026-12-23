import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cognitive_os.queue import JobQueue


CONFIG = '''schema_version = 1
[projects.lab]
runtime = "external"
workspace = "projects/lab"
'''


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root / "instance.toml"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.queue = JobQueue(self.config)

    def enqueue(self, code="pass"):
        return self.queue.enqueue("lab", [sys.executable, "-c", code])

    def test_persistence_and_success(self):
        identifier = self.enqueue("from pathlib import Path; Path('result.txt').write_text('ok')")
        reopened = JobQueue(self.config)
        self.assertEqual(reopened.jobs()[0]["state"], "pending")
        job = reopened.work_once()
        self.assertEqual(job["id"], identifier)
        self.assertEqual(job["state"], "succeeded")
        self.assertEqual((self.root / "projects/lab/result.txt").read_text(), "ok")
        self.assertIsNone(reopened.work_once())

    def test_failure_and_cancellation(self):
        first = self.enqueue("raise SystemExit(9)")
        second = self.enqueue()
        self.queue.cancel(second)
        job = self.queue.work_once()
        self.assertEqual((job["id"], job["state"], job["exit_code"]), (first, "failed", 9))
        self.assertEqual(self.queue.jobs()[1]["state"], "cancelled")
        self.assertIsNone(self.queue.work_once())

    def test_single_claim_and_explicit_recovery(self):
        first, second = self.enqueue(), self.enqueue()
        self.assertEqual(self.queue.claim()["id"], first)
        reopened = JobQueue(self.config)
        self.assertIsNone(reopened.claim())
        reopened.finish(first, "interrupted")
        self.assertEqual(reopened.claim()["id"], second)

    def test_restart_hold_requires_local_stopped_receipt_without_replay(self):
        from cognitive_os.cli import main
        from cognitive_os.ship_update import update_hold
        first, second = self.enqueue(), self.enqueue()
        with self.assertRaises(ValueError):
            self.queue.confirm_stopped(first)
        self.queue.claim(first)
        self.queue.finish(first, "interrupted")
        review = self.queue.review(first, dict(outcome="failed", evidence="operator review",
                                               constraints=[], expected_revision=0))
        self.assertEqual(update_hold(self.config), "unresolved_tasks")
        confirm = ["mark-interrupted", str(self.config), first, "--confirm-worker-stopped"]
        self.assertEqual(main(confirm), 0)
        self.assertEqual(main(confirm), 0)
        reopened = JobQueue(self.config)
        self.assertIsNone(update_hold(self.config))
        self.assertEqual(reopened.review(first), [review])
        self.assertEqual(reopened.claim()["id"], second)
        self.assertEqual(update_hold(self.config), "unresolved_tasks")
        reopened.confirm_stopped(second)
        self.assertIsNone(update_hold(self.config))
        self.assertEqual([x["state"] for x in reopened.jobs()], ["interrupted"]*2)
        self.assertIsNone(reopened.claim())
        from contextlib import closing
        with closing(reopened.connect()) as db, db:
            db.execute("UPDATE stopped_workers SET started='stale' WHERE job=?", (first,))
        self.assertEqual(update_hold(self.config), "unresolved_tasks")
        with self.assertRaises(ValueError):
            reopened.confirm_stopped(first)

    def test_reject_unknown_and_checkout(self):
        with self.assertRaisesRegex(ValueError, "unknown project"):
            self.queue.enqueue("missing", [sys.executable, "-c", "pass"])
        demo = Path(__file__).resolve().parents[1] / "examples/demo/instance.toml"
        with self.assertRaisesRegex(ValueError, "outside the checkout"):
            JobQueue(demo)

    def test_registry_change_before_execution(self):
        identifier = self.enqueue()
        self.config.write_text("schema_version = 1\n", encoding="utf-8")
        job = self.queue.work_once()
        self.assertEqual((job["id"], job["state"]), (identifier, "failed"))
        self.assertIn("unknown project", job["error"])
        self.assertFalse((self.root / "projects").exists())
