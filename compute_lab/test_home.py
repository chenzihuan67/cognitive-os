import base64
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from compute_lab import agy_loopback, home, home_setup, relay


class Box:
    def __init__(self):
        self.doc = dict(home.SLOT4, state="pending")
        self.sha = "6a80020b18747ac4dee907f976a927ffed08437d"
        self.side = {
            "catalog": home.SCHEMA,
            "seq": 0,
            "state": "awaiting_windows",
            "checks": {},
        }
        self.events = []

    def owner(self):
        pass

    def api(self, path, payload=None):
        if payload is None:
            assert path == home.SIDE + "?ref=" + relay.BRANCH
            return {
                "type": "file",
                "encoding": "base64",
                "sha": "f" * 40,
                "size": 116,
                "content": base64.b64encode(relay.encode(self.side)),
            }
        assert (
            path == home.SIDE
            and payload["sha"] == "f" * 40
            and payload["branch"] == relay.BRANCH
        )
        self.side = json.loads(base64.b64decode(payload["content"]))
        self.events.append(self.side)

    def read(self):
        return self.doc.copy(), self.sha

    def replace(self, sha, doc):
        assert sha == self.sha
        self.sha = "b" * 40
        self.doc = doc
        return self.sha


class Windows(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.db = sqlite3.connect(self.base / "journal.sqlite")
        self.addCleanup(self.db.close)
        clock = patch.object(
            relay.time, "time", return_value=home.SLOT4["expires"] - 3600
        )
        clock.start()
        self.addCleanup(clock.stop)

    def cycle(self):
        return home.cycle(self.box, self.db, self.base)

    def test_claim_receipt_reopen_and_next(self):
        with (
            patch.object(relay, "check", return_value=True),
            patch.object(
                home, "local_checks", return_value={"acp": "pass", "agy_mcp": "pass"}
            ) as verify,
        ):
            self.assertEqual(self.cycle(), "verified")
            self.assertEqual(self.cycle(), "idle")
            self.assertEqual(
                [v["state"] for v in self.box.events], ["checking", "verified"]
            )
            self.box.doc.update(seq=5, state="pending", job="mcp")
            del self.box.doc["results"]
            self.assertEqual(self.cycle(), "verified")
            self.assertEqual([c.args[-1] for c in verify.call_args_list], [True, False])

    def test_report_recovery(self):
        with (
            patch.object(relay, "check", return_value=True),
            patch.object(
                home, "local_checks", return_value={"acp": "pass", "agy_mcp": "pass"}
            ) as verify,
        ):
            with patch.object(home, "publish", side_effect=TimeoutError):
                self.assertEqual(self.cycle(), "receipt_pending")
            self.assertEqual(self.cycle(), "verified")
            verify.assert_called_once()

    def test_other_computer_not_promoted(self):
        self.box.doc.update(
            state="done", results=dict.fromkeys(relay.CHECKS["accept"], "pass")
        )
        self.assertEqual(self.cycle(), "foreign")
        self.assertFalse(self.box.events)

    def test_ambiguous_hardware_never_repeated(self):
        with (
            patch.object(relay, "check", return_value=True),
            patch.object(home, "local_checks", side_effect=KeyboardInterrupt) as check,
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.cycle()
            self.assertEqual(self.cycle(), "interrupted")
            check.assert_called_once()

    def test_limit_recovery_once_same_claim(self):
        with patch.object(self.box, "replace", side_effect=TimeoutError) as put:
            for _ in range(4):
                with self.assertRaises(TimeoutError):
                    self.cycle()
            self.assertEqual(self.cycle(), "claim retry limit")
            self.assertEqual(len({c.args[1]["claim"] for c in put.call_args_list}), 1)
            self.assertEqual(put.call_count, 4)
            self.assertEqual(self.box.side["state"], "journal_guard")

    def test_legacy_reservation_without_fence_stays_unknown(self):
        self.db.execute(
            "CREATE TABLE jobs(seq INTEGER PRIMARY KEY,claim TEXT,report TEXT)"
        )
        self.db.execute("INSERT INTO jobs VALUES(4,'unknown',NULL)")
        self.db.commit()
        self.assertEqual(self.cycle(), "replay refused")
        self.assertEqual(self.box.doc["state"], "pending")

    def test_stale_and_malicious_rejected(self):
        self.box.doc["job"] = "regression"
        with self.assertRaises(ValueError):
            self.cycle()
        for report in [
            {"agy_mcp": "personal text"},
            {"user": "pass"},
            {"commercial": "pass"},
        ]:
            with self.assertRaises(ValueError):
                home.report(4, "blocked", report)
        with self.assertRaises(ValueError):
            home.report(4, "verified", {"agy_mcp": "pass"})

    def test_gpu_busy_skips(self):
        with (
            patch.object(
                home, "gpu_probe", return_value="NVIDIA GeForce RTX 3090, 24576 MiB"
            ),
            patch.object(home, "auto_model", return_value="test"),
            patch.object(home.api, "status", return_value={"installed": []}),
            patch.object(home.api, "request_json", return_value={"models": [{}]}),
            patch.object(home, "infer") as call,
        ):
            self.assertEqual(home.hardware()["inference"], "unavailable")
            call.assert_not_called()

    def test_startup_ownership(self):
        f = self.base / home_setup.START
        f.write_bytes(home_setup.ENTRY)
        home_setup.startup_entry(self.base, True)
        self.assertEqual(f.read_bytes(), home_setup.LAUNCH)
        home_setup.startup_entry(self.base, False)
        f.write_bytes(b"other")
        with self.assertRaises(ValueError):
            home_setup.startup_entry(self.base, True)
        self.assertEqual(f.read_bytes(), b"other")

    def test_agent_rejects_fake_success(self):
        s = agy_loopback.Exchange({"status": "empty"})
        s.answer([{}])
        with self.assertRaises(ValueError):
            s.answer(
                [
                    {
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": "call_mcp_tool",
                                    "response": {"output": "{}"},
                                }
                            }
                        ]
                    }
                ]
            )
        self.assertEqual(s.step, 1)

    def test_startup_waits_for_network(self):
        with (
            patch.object(home_setup, "login", side_effect=[TimeoutError, None]),
            patch.object(home_setup.time, "sleep") as wait,
        ):
            self.assertEqual(
                home_setup.connect(self.box, False, self.base / "stop"), self.box.doc
            )
            wait.assert_called_once_with(15)
            (self.base / "stop").touch()
            self.assertIsNone(home_setup.connect(self.box, False, self.base / "stop"))

    def test_startup_relative_folder_alias(self):
        sibling = self.base / "child"
        sibling.mkdir()
        home_setup.startup_entry(sibling / "..", True)
        self.assertEqual((self.base / home_setup.START).read_bytes(), home_setup.LAUNCH)
        home_setup.startup_entry(sibling / "..", False)

    def test_inactive_login_never_prompts_on_startup(self):
        with patch.object(
            home_setup.subprocess, "run", return_value=Mock(returncode=1)
        ) as proc:
            with self.assertRaises(PermissionError):
                home_setup.login(Mock(), False)
            proc.assert_called_once()


def offline():
    # Actual CLI, actual fixed regression and SDK. The remote slot is in memory.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        db = sqlite3.connect(base / "journal.sqlite")
        try:
            with (
                patch.dict(home.SLOT4, {"expires": int(time.time()) + 1200}),
                patch.object(home, "hardware", return_value={}),
            ):
                box = Box()
                state = home.cycle(box, db, base)
                assert state == "verified" and box.side["checks"]["agy_mcp"] == "pass"
                assert home.cycle(box, db, base) == "idle"
                print(
                    "Local mailbox simulation: CLI called both tools, including readback of the real test journal. No paid turns."
                )
        finally:
            db.close()


if __name__ == "__main__":
    offline()
