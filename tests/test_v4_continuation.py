from unittest.mock import patch

from cognitive_os.task_core import cpu, cpu_batch, local
from cognitive_os.task_core.nodes import Principal
from tests.test_task_writes import OwnerFixture


class Continuation(OwnerFixture):
    def ready_batch(self):
        result = []
        for i in range(4):
            item = self.web(dict(self.submit, request=str(i)*32, values=[84+i, 37]))
            auth = self.web(dict(operation="authorize", task=item["task"], fingerprint=item["fingerprint"],
                                 pin=item["pin"], until=self.until, confirmed=True))
            result.append({k: auth[k] for k in ("task", "revision", "fingerprint")})
        return result

    def batch(self, items, stop=lambda: False):
        return cpu_batch.run(self.core.path, items, principal=Principal("host", "local", max_budget_units=2),
                             stop=stop, confirmed=True)

    def test_budget_order_restart_and_independent_review(self):
        items = self.ready_batch()
        result = self.batch(items[2::-1])
        self.assertEqual(result["reason"], "budget")
        self.assertEqual(result["review"], [x["task"] for x in items[:2]])
        self.assertEqual(self.batch(items[2:])["reason"], "budget")
        for entry in items[2:]:
            self.assertIsNone(self.core.status("owner", entry["task"])["current_attempt"])
        first = self.cli(dict(operation="inspect", task=items[0]["task"]))
        self.assertEqual((first["state"], first["result"]), ("review", 47))
        review = dict(operation="review", task=first["task"], attempt=first["attempt"],
                      artifact_digest=first["artifact_digest"], confirmed=True, accept=True)
        self.web(dict(review, expected=48), expected=400)
        self.assertEqual(self.web(dict(review, expected=47))["state"], "accepted")
        self.assertFalse(self.core.resources("owner"))

    def test_stop_and_revocation_leave_later_tasks_unclaimed(self):
        items = self.ready_batch()
        with self.assertRaises(PermissionError):
            self.batch(items[:1]*2)
        calls = iter([False, True])
        self.assertEqual(self.batch(items[:2], lambda: next(calls))["reason"], "stopped")

        def revoke():
            self.core.cancel("owner", items[1]["task"])
            return False

        self.assertEqual(self.batch(items[1:], revoke)["reason"], "changed")
        self.assertEqual(self.batch(items[3:])["review"], [items[3]["task"]])
        self.assertIsNone(self.core.status("owner", items[2]["task"])["current_attempt"])

    def test_changed_revision_at_claim_and_unknown_hard_stop(self):
        items = self.ready_batch()
        original = cpu_batch.NodeDriver.execute_task

        def reauthorize(driver, *args, **kwargs):
            self.core.authorize("owner", items[0]["task"], local.NODE, local.pin(), self.until)
            return original(driver, *args, **kwargs)

        with patch.object(cpu_batch.NodeDriver, "execute_task", reauthorize), self.assertRaisesRegex(PermissionError, "stale grant revision"):
            self.batch(items)
        self.assertFalse(self.core.resources("owner"))
        with patch.object(cpu, "store_object", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.batch(items[1:])
        self.assertEqual(self.core.status("owner", items[1]["task"])["state"], "unknown")
        self.assertEqual(self.batch(items[2:])["reason"], "not_claimed")
        self.assertEqual(len(self.core.resources("owner")), 1)
