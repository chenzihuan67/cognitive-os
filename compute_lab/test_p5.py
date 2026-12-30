"""No live credentials, model endpoint or real household mailbox."""

import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from compute_lab import direct_echo, p5, personal_gate
from compute_lab.test_direct_echo import OAUTH_LOGIN, native_report
from compute_lab.test_personal import fake_turn


def sample(exe, env, work, arm):
    sid, row = fake_turn(exe, env, work, arm)
    return sid, dict(row, observed_local_calls=int(arm == "B"))


class FakeBox:
    def __init__(self):
        self.doc = p5.EMPTY
        self.sha = p5.FIRST
        self.puts = 0
        self.lose = None

    def owner(self):
        pass

    def api(self, path, payload=None):
        if payload is None:
            assert path == p5.ENDPOINT + "?ref=" + p5.relay.BRANCH
            data = p5.relay.encode(self.doc)
            return {
                "type": "file",
                "encoding": "base64",
                "content": base64.b64encode(data),
                "size": len(data),
                "sha": self.sha,
            }
        assert (
            path == p5.ENDPOINT
            and payload["sha"] == self.sha
            and payload["branch"] == p5.relay.BRANCH
        )
        self.puts += 1
        self.sha = str(self.puts) * 40
        self.doc = json.loads(base64.b64decode(payload["content"]))
        if self.lose == self.puts:
            raise TimeoutError
        return {"content": {"sha": self.sha}}


class P5(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.box = FakeBox()
        self.db = sqlite3.connect(self.root / "p5.db")
        self.addCleanup(self.db.close)
        self.acct = p5.Personal("stub", self.root, self.root)
        self.first = dict(
            weekly=71, weekly_reset=2100000000, **{"5h": 80, "5h_reset": 2100000000}
        )
        self.acct.first = self.first
        self.acct.snapshot = Mock(return_value=self.first)
        self.sdk = patch.object(p5, "sdk_ready", return_value=True).start()
        self.addCleanup(patch.stopall)

    def drive(self, fn=sample):
        return p5.qualify(self.db, self.acct, wait=lambda _: None, submit=fn)

    def transaction(self, fn):
        return p5.session(self.box, self.db, fn, self.root, lambda _: None)

    def test_paired_success_repeated_entry_and_privacy(self):
        fn = Mock(side_effect=self.drive)
        for _ in range(2):
            self.assertEqual(self.transaction(fn)["state"], "measured")
        self.assertEqual(self.box.puts, 2)
        fn.assert_called_once()
        self.assertEqual(set(self.box.doc["checks"].values()), {"pass"})
        self.assertNotIn("tokens", str(self.box.doc))
        self.assertNotIn("80", str(self.box.doc))
        report = p5.read(self.root / "P5-report.json")
        self.assertEqual(report["summary"]["per_arm"]["B"]["total_tokens"], 50)
        self.assertEqual(report["summary"]["order"], "ABBA")
        self.assertIsNone(report["summary"]["subscription_savings"])

    def test_missing_proof_is_not_a_roundtrip(self):
        with (
            patch.object(p5.trials, "invoke_arm", return_value=("s", {})),
            self.assertRaises(p5.Hold),
        ):
            p5.arm("stub", {}, self.root / "b", "B")

    def test_remote_cannot_submit_or_modify_instructions(self):
        fn = Mock()
        for doc in (
            p5.STARTED,
            p5.EMPTY | {"args": []},
            p5.EMPTY | {"catalog": "fake"},
        ):
            self.box.doc = doc
            with self.assertRaises(ValueError):
                self.transaction(fn)
        fn.assert_not_called()
        self.assertEqual(self.box.puts, 0)

    def test_completion_response_lost_does_not_duplicate_turns(self):
        self.box.lose = 2
        fn = Mock(side_effect=self.drive)
        self.assertEqual(self.transaction(fn)["state"], "measured")
        self.assertEqual(self.box.puts, 2)
        fn.assert_called_once()

    def test_start_response_lost_never_grants_submission(self):
        self.box.lose = 1
        fn = Mock()
        with self.assertRaises(TimeoutError):
            self.transaction(fn)
        with self.assertRaises(ValueError):
            self.transaction(fn)
        fn.assert_not_called()
        self.assertEqual(self.box.puts, 1)

    def test_interrupted_reservation_is_not_retried(self):
        fn = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.transaction(fn)
        self.assertEqual(self.transaction(fn)["reason"], "interrupted")
        fn.assert_called_once()

    def test_quota_stops_before_next_submission(self):
        self.acct.snapshot.side_effect = [
            self.first,
            self.first,
            self.first | {"5h": 76},
        ]
        calls = Mock(side_effect=sample)
        out = self.drive(calls)
        self.assertEqual(out["outcome"]["reason"], "reserve")
        self.assertEqual(calls.call_count, 1)

    def test_expiring_window_never_submits(self):
        self.acct.snapshot.return_value = self.first | {"5h_reset": 1}
        turn = Mock()
        self.assertEqual(self.drive(turn)["outcome"]["reason"], "reset")
        turn.assert_not_called()

    def test_same_login_required(self):
        profile = p5.Personal("stub", self.root, self.root)
        with patch.object(
            personal_gate.Account,
            "query",
            side_effect=[OAUTH_LOGIN, OAUTH_LOGIN.replace("example", "other")],
        ):
            profile.query("login", "--status")
            with self.assertRaises(p5.Hold):
                profile.query("login", "--status")

    def test_native_previous_format(self):
        profile = p5.Personal("stub", self.root, self.root)
        with (
            patch.object(direct_echo, "check_binary"),
            patch.object(direct_echo, "profile"),
            patch.object(
                personal_gate.Account,
                "query",
                side_effect=[OAUTH_LOGIN, json.dumps(native_report())],
            ),
        ):
            self.assertEqual(profile.snapshot()["weekly"], 62.5)

    def test_wrong_answer_is_measured_not_retried(self):
        def wrong(*args):
            sid, row = sample(*args)
            row["correct"] = row["arm"] == "B"
            return sid, row

        result = self.drive(wrong)
        self.assertEqual(len(result["sessions"]), 4)
        self.assertEqual(
            result["outcome"]["checks"],
            {"roundtrip": "pass", "paired": "pass", "correct": "fail", "meter": "pass"},
        )

    def test_duplicate_session_never_scores(self):
        result = self.drive(lambda *a: ("same", sample(*a)[1]))
        self.assertEqual(result["outcome"]["state"], "partial")
        self.assertEqual(len(result["sessions"]), 1)

    def test_late_reset_no_negative_meter_delta(self):
        self.acct.snapshot.side_effect = [self.first] * 8 + [
            self.first | {"5h_reset": 2200000000, "5h": 100, "weekly": 70}
        ]
        result = self.drive()
        self.assertIsNone(result["summary"]["5h"]["after_last_pp"])
        self.assertEqual(result["summary"]["weekly"]["after_last_pp"], 1)
        self.assertFalse(result["summary"]["quota_attributable"])

    def test_no_replay_of_unknown_fourth_submission(self):
        calls = Mock(
            side_effect=[sample("x", {}, Path(str(i)), g) for i, g in enumerate("ABB")]
            + [TimeoutError()]
        )
        result = self.drive(calls)
        self.assertEqual(result["outcome"]["checks"]["roundtrip"], "pass")
        self.assertEqual(result["outcome"]["checks"]["paired"], "unavailable")
        self.drive(calls)
        self.assertEqual(calls.call_count, 4)

    def test_invalid_final_never_published(self):
        base = p5.report([], "sdk")["outcome"]
        for bad in (
            base | {"raw": "x"},
            base | {"state": "measured"},
            base | {"checks": base["checks"] | {"meter": "pass"}},
        ):
            with self.assertRaises(ValueError):
                p5.validate(bad)
