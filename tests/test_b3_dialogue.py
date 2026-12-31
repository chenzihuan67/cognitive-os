"""B3 verification: unified AI Dialogue over task_core.Core (manual/auto selection, thread chain, cancel)."""
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from cognitive_os import ship
from cognitive_os.task_core import Core, dialogue, digest, inspection, installation
from init_instance import initialize


class B3UnifiedDialogueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "b3_instance")
        self.core = Core(self.config, dialogue.OWNER, slots=1)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.core.workflow(dialogue.OWNER, dialogue.FLOW,
                           dialogue.PROJECT, dialogue.GOAL)
        self.until = int(time.time()) + 1200

    def _install_and_permit(self, req_id, model_id):
        src = self.root / ("src_" + model_id)
        src.mkdir(exist_ok=True)
        payload = f"synthetic-catalog-v1:{model_id}".encode("utf-8")
        (src / "manifest.bin").write_bytes(payload)
        sub = installation.submit_catalog(self.core, req_id, model_id, self.until)
        installation.authorize(self.core, sub["task"], fingerprint=sub["fingerprint"],
                               pin=sub["pin"], until=self.until, confirmed=True)
        done = installation.execute(self.core, sub["task"], src)
        acc = installation.review(self.core, sub["task"], attempt=done["attempt"],
                                  receipt_digest=done["receipt_digest"], accept=True, confirmed=True)
        installation.set_permission(self.core, sub["task"], model=model_id,
                                    receipt_digest=acc["receipt_digest"], allowed=True, confirmed=True)
        return acc

    def test_manual_auto_model_selection_permission_guard_thread_chain_and_cancel(self):
        # Without any permitted model, submission is refused.
        with self.assertRaises(PermissionError):
            dialogue.submit_turn(
                self.core, request_id="10" * 16, thread_id="t1", prompt="hello", mode="auto", deadline=self.until)

        # Install & permit two synthetic models.
        self._install_and_permit("01" * 16, "synthetic_qwen_tiny")
        self._install_and_permit("02" * 16, "synthetic_gemma_tiny")

        # Manual unpermitted model refused; auto picks deterministically sorted first permitted model.
        with self.assertRaises(PermissionError):
            dialogue.submit_turn(
                self.core, request_id="11" * 16, thread_id="t1", prompt="hi",
                mode="manual", model="synthetic_phi_tiny", deadline=self.until,
            )

        t1 = dialogue.submit_turn(
            self.core, request_id="12" * 16, thread_id="t1", prompt="first question",
            mode="auto", deadline=self.until,
        )
        self.assertEqual(t1["model"], "synthetic_gemma_tiny")
        self.assertEqual(t1["state"], "waiting_authorization")

        # Authorize, execute with deterministic test runner, and accept turn 1.
        dialogue.authorize_turn(self.core, t1["task"], fingerprint=t1["fingerprint"],
                                pin=t1["pin"], until=self.until, confirmed=True)
        t1_rev = dialogue.execute_turn(self.core, t1["task"], runner=lambda info: "reply:" + info["prompt"])
        self.assertEqual(t1_rev["state"], "review")
        self.assertEqual(t1_rev["reply"], "reply:first question")
        t1_acc = dialogue.review_turn(
            self.core, t1["task"], attempt=t1_rev["attempt"],
            artifact_digest=t1_rev["artifact_digest"], accept=True, confirmed=True,
        )
        self.assertEqual(t1_acc["state"], "accepted")

        # Turn 2 chains to accepted turn 1 using manual model selection via Studio loopback HTTP.
        with ExitStack() as stack:
            http, url, _, _ = stack.enter_context(ship.workspaces(
                self.config.parent, self.root, remote_port=0, observe_performance=False))
            origin, token = url.split("/#")
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(http.shutdown)

            def post(action, args):
                with closing(HTTPConnection(*http.server_address, timeout=10)) as conn:
                    conn.request("POST", "/api", json.dumps({"action": action, "args": args}),
                                 {"Content-Type": "application/json", "X-Session": token, "Origin": origin})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read())

            t2 = post("dialogueTask", {
                "operation": "submit", "request": "13" * 16, "thread_id": "t1",
                "prompt": "follow up", "mode": "manual", "model": "synthetic_qwen_tiny",
                "parent_task": t1_acc["task"], "deadline": self.until,
            })
            self.assertEqual((t2["model"], t2["parent_task"]), ("synthetic_qwen_tiny", t1_acc["task"]))
            cancelled = post("dialogueTask", {"operation": "cancel", "task": t2["task"], "confirmed": True})
            self.assertEqual(cancelled["state"], "cancelled")
            hist = post("dialogueTask", {"operation": "history", "thread_id": "t1"})["turns"]
            self.assertEqual([(h["task"], h["state"]) for h in hist],
                             [(t1_acc["task"], "accepted"), (t2["task"], "cancelled")])

        dbs = {p.name for p in self.core.path.parent.glob("*.sqlite3")}
        self.assertIn("tasks.sqlite3", dbs)
        self.assertTrue(dbs.isdisjoint(inspection.LEGACY))


if __name__ == "__main__":
    unittest.main()
