"""Fictitious timestamps and percentages. No actual accounts or status writes."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from compute_lab import model_check, personal_trials, usage
from compute_lab import personal_gate as gate
from compute_lab.providers import Antigravity
from compute_lab.test_personal import LOGIN, meter, stream

TABLE = """Quota:
Gemini Models          Weekly Limit Remaining     63%   2032-08-09 01:42 JST
Gemini Models          Five Hour Limit Remaining  100%  2032-08-07 22:15 JST
Claude and GPT models  Weekly Limit Remaining     33%   2032-08-09 08:12 JST
Claude and GPT models  Five Hour Limit Remaining  100%"""


class Usage(unittest.TestCase):
    def test_jst_table(self):
        out = usage.decode_meter(
            "\ufeff\x1b[32m" + TABLE.replace("\n", "\r\n") + "\x1b[0m"
        )
        self.assertEqual(
            out,
            {
                "weekly": 63,
                "5h": 100,
                "weekly_reset": datetime(
                    2032, 8, 8, 16, 42, tzinfo=UTC
                ).timestamp(),
                "5h_reset": datetime(
                    2032, 8, 7, 13, 15, tzinfo=UTC
                ).timestamp(),
            },
        )

    def test_empty_date_only_when_full(self):
        table = TABLE.replace("2032-08-07 22:15 JST", "")
        self.assertEqual(usage.decode_meter(table)["5h_reset"], 0)
        with self.assertRaises(ValueError):
            usage.decode_meter(table.replace("100%", "91%"))

    def test_reject_wrong_or_duplicate_windows(self):
        for text in (
            TABLE.replace("Gemini Models", "Claude and GPT models"),
            TABLE.replace("JST", "CST"),
            TABLE.replace("63%", "134%"),
            TABLE.replace("63%", "63"),
            TABLE.replace("Weekly", "Five Hour"),
            TABLE + "\n" + TABLE,
            TABLE.replace("Five Hour", "Daily"),
            TABLE.replace("JST", ""),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                usage.decode_meter(text)

    def test_both_json_shapes_without_model_advertisement(self):
        wrapped = meter()
        data = wrapped["command"]["data"]
        data["groups"][0]["description"] = "Gemini models"
        for item in (wrapped, data):
            self.assertEqual(usage.decode_meter(json.dumps(item))["weekly"], 65)
            self.assertEqual(gate.quota(item, LOGIN)[1]["5h"], 65)

    def test_reject_bad_command_and_duplicates(self):
        for value in (
            '{"groups":[],"groups":[]}',
            '{"status":"ERROR","groups":[]}',
            '{"command":{"name":"other"}}',
        ):
            with self.assertRaises(usage.InvalidReport):
                usage.decode_meter(value)

    def test_text_is_no_identity_or_billing_grant(self):
        for label in (
            "",
            "Google AI Pro",
            "test@gmail.com",
            LOGIN + " Enterprise",
            LOGIN + " useG1Credits: true",
            LOGIN + " overages enabled",
            LOGIN + " API key",
        ):
            with self.assertRaises(gate.Hold):
                gate.identity(label, TABLE)

    def test_backup_table_never_overrides_bad_data(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(gate, "profile"),
            patch.object(gate, "check_binary"),
        ):
            a = gate.Account("agy", Path(tmp), Path(tmp))
            for fault in (
                {"disabled": True},
                {"remaining_fraction": -0.01},
                {"window": "weekly"},
            ):
                data = meter()
                data["command"]["data"]["groups"][0]["buckets"][0].update(fault)
                a.query = Mock(side_effect=[LOGIN, json.dumps(data), TABLE])
                with self.assertRaises(gate.Hold) as error:
                    a.snapshot()
                self.assertEqual(error.exception.code, "usage_conflict")
                self.assertEqual(a.query.call_count, 2)

    def test_live_fallback_no_prompt(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(gate, "profile"),
            patch.object(gate, "check_binary"),
        ):
            for result in (
                ("ok", "{}", ""),
                ("failed", "", ""),
                ("ok", "", "unrecognized"),
            ):
                a = gate.Account("agy", Path(tmp), Path(tmp))
                with patch.object(
                    gate,
                    "invoke",
                    side_effect=[("ok", LOGIN, ""), result, ("ok", "", TABLE)],
                ) as native:
                    self.assertEqual(a.snapshot()["weekly"], 63)
                    self.assertEqual(
                        [c.args[0][1:] for c in native.call_args_list],
                        [["login", "--status"], ["usage", "--json"], ["usage"]],
                    )

    def test_profile_parse_is_not_a_meter_error(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
        ):
            f = Path(tmp).resolve() / ".gemini/antigravity-cli/settings.json"
            f.parent.mkdir(parents=True)
            f.write_text("{", encoding="utf8")
            with self.assertRaises(gate.Hold) as failure:
                gate.Account("agy", Path(tmp).resolve(), Path(tmp)).snapshot()
            self.assertEqual(failure.exception.code, "profile")

    def test_low_rounded_quota_and_reset(self):
        out = usage.decode_meter(TABLE.replace("63%", "19%"))
        with self.assertRaises(gate.Hold) as failure:
            gate.available(out, now=1)
        self.assertEqual(failure.exception.code, "reserve")
        with self.assertRaises(gate.Hold) as failure:
            gate.available(usage.decode_meter(TABLE), now=out["5h_reset"] - 10)
        self.assertEqual(failure.exception.code, "reset")


class Direct(unittest.TestCase):
    def test_direct_no_data_or_tools(self):
        args = personal_trials.command("agy", "echo")
        self.assertEqual(args[-1], "Without tools, reply with exactly COS_READY")
        for argv in [args, Antigravity.args("check")[0]]:
            policy = json.loads(argv[argv.index("--settings") + 1])
            self.assertIs(policy["useG1Credits"], False)
            self.assertEqual(policy["permissions"]["allow"], [])
            for op in ("mcp(*)", "command(*)", "read_file(*)", "write_file(*)"):
                self.assertIn(op, policy["permissions"]["deny"])

    def test_echo_does_not_accept_tool_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            for arm in ("A", "B"):
                messages = stream(arm)
                messages[-1]["result"]["response"] = "COS_READY"
                raw = "\n".join(map(json.dumps, messages))
                with patch.object(
                    personal_trials, "invoke", return_value=("ok", raw, "")
                ):
                    folder = Path(tmp) / arm
                    if arm == "B":
                        with self.assertRaises(gate.Hold):
                            personal_trials.echo("agy", {}, folder)
                    else:
                        self.assertTrue(personal_trials.echo("agy", {}, folder))
                    self.assertFalse((folder / ".agents").exists())

    def test_no_retry_no_pairs_no_gpu(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(sqlite3.connect(":memory:")) as db,
            patch.object(model_check, "echo", return_value={"total_tokens": 7}) as echo,
            patch.object(personal_trials, "run", side_effect=AssertionError),
        ):
            account = Mock(temp=Path(tmp))
            account.snapshot.return_value = usage.decode_meter(TABLE)
            self.assertEqual(model_check.once(account, db), "pass")
            self.assertEqual(model_check.once(account, db), "recorded")
            self.assertEqual(echo.call_count, 1)

    def test_blocked_then_unknown(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(sqlite3.connect(":memory:")) as db,
            patch.object(model_check, "echo", side_effect=TimeoutError) as echo,
        ):
            account = Mock(temp=Path(tmp))
            account.snapshot.side_effect = [
                gate.Hold("identity"),
                usage.decode_meter(TABLE),
            ]
            with self.assertRaises(gate.Hold):
                model_check.once(account, db)
            echo.assert_not_called()
            with self.assertRaises(TimeoutError):
                model_check.once(account, db)
            with self.assertRaises(gate.Hold) as reason:
                model_check.once(account, db)
            self.assertEqual(reason.exception.code, "interrupted")
            echo.assert_called_once()
