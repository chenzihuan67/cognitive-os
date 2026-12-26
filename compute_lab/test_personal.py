import base64
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from compute_lab import personal as app
from compute_lab import personal_gate as gate
from compute_lab import personal_gpu as gpu
from compute_lab import personal_trials as trials
from compute_lab.local import compute
from compute_lab.pair import expected


def meter():
    group = {
        "name": "Gemini Models",
        "buckets": [
            {
                "id": "gemini-" + k,
                "window": k,
                "remaining_fraction": 0.65,
                "reset_time": "2032-10-01T10:00:00Z",
            }
            for k in ("5h", "weekly")
        ],
    }
    return {
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": [group]}},
    }


LOGIN = "Google AI Pro sample@gmail.com"


class Costs(unittest.TestCase):
    def test_two_buckets(self):
        _, result = gate.quota(meter(), LOGIN)
        self.assertEqual(result["5h"], 65)
        gate.available(result, now=1)
        for k, v in (("weekly", 19), ("5h", 0), ("5h_reset", 100), ("weekly_reset", 0)):
            with self.assertRaises(gate.Hold):
                gate.available(dict(result, **{k: v}), now=1)

    def test_known_consumer_only(self):
        for text in (
            "",
            "Google AI Pro",
            "Google AI Pro x@firm.test",
            LOGIN + " Workspace",
            LOGIN + " AI credit overages: on",
            LOGIN + " other@gmail.com",
            "Google Cloud Billing user@gmail.com",
            LOGIN + " Enterprise",
            LOGIN + " API key",
        ):
            with self.subTest(text=text), self.assertRaises(gate.Hold):
                gate.quota(meter(), text)

    def test_no_ambiguous_buckets(self):
        for bad in (False, -0.1, 1.01, "1.00", None, float("nan")):
            response = meter()
            response["command"]["data"]["groups"][0]["buckets"][0][
                "remaining_fraction"
            ] = bad
            with self.assertRaises(gate.Hold):
                gate.quota(response, LOGIN)
        for count in (0, 2):
            response = meter()
            response["command"]["data"]["groups"] *= count
            with self.assertRaises(gate.Hold):
                gate.quota(response, LOGIN)

    def test_profile_blockers(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
        ):
            root = Path(tmp).resolve()
            gate.profile(root)
            settings = root / ".gemini/antigravity-cli/settings.json"
            settings.parent.mkdir(parents=True)
            for item in (
                {"useG1Credits": True},
                {"useG1Credits": 1},
                {"modelProvider": "gemini"},
                {"permissions": {"allow": ["command(*)"]}},
                {"endpoint": "example.invalid"},
            ):
                settings.write_text(json.dumps(item))
                with self.assertRaises(gate.Hold):
                    gate.profile(root)
            settings.write_text('{"useG1Credits":false}')
            gate.profile(root)
            (root / ".gemini/GEMINI.md").write_text("private")
            with self.assertRaises(gate.Hold):
                gate.profile(root)

    def test_no_api_credentials(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"OPENAI_API_KEY": "dummy"}),
        ):
            with self.assertRaises(gate.Hold):
                gate.profile(Path(tmp))
            self.assertNotIn("OPENAI_API_KEY", gate.personal_env(Path(tmp), Path(tmp)))

    def test_cli_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "agy.exe"
            f.write_bytes(b"unverified")
            with self.assertRaises(gate.Hold):
                gate.check_binary(f)
        for arm in "AB":
            cmd = trials.command("agy", arm)
            settings = json.loads(cmd[cmd.index("--settings") + 1])
            self.assertIs(settings["useG1Credits"], False)
            self.assertIn("command(*)", settings["permissions"]["deny"])
            self.assertIn("read_file(*)", settings["permissions"]["deny"])
            self.assertEqual(
                settings["permissions"]["allow"],
                ["mcp(cos_cpu/cpu)"] if arm == "B" else [],
            )
            self.assertNotIn("--dangerously-skip-permissions", cmd)
            self.assertNotIn("--json-schema", cmd)

    def test_account_change(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(gate, "profile"),
            patch.object(gate, "check_binary"),
        ):
            account = gate.Account("agy", Path(tmp), Path(tmp))
            account.query = Mock(
                side_effect=[
                    LOGIN,
                    json.dumps(meter()),
                    LOGIN.replace("sample", "second"),
                    json.dumps(meter()),
                ]
            )
            account.snapshot()
            with self.assertRaises(gate.Hold):
                account.snapshot()


def stream(arm):
    sid = "local-test"
    events = [
        {
            "event": "init",
            "conversation_id": sid,
            "init": {"permission_mode": "request-review", "model": gate.MODEL},
        },
        {
            "event": "step_update",
            "step_update": {"conversation_id": sid, "step_type": "user_input"},
        },
    ]
    if arm == "B":
        info = {
            "name": "call_mcp_tool",
            "parameters": trials.PARAMS,
            "output": json.dumps(
                {"result": compute("layout_report", trials.ARGS["data"])}
            ),
        }
        events.append(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": sid,
                    "step_type": "tool",
                    "tool_name": "call_mcp_tool",
                    "tool_info": info,
                    "state": "DONE",
                    "step_index": 2,
                },
            }
        )
    events.append(
        {
            "event": "result",
            "result": {
                "conversation_id": sid,
                "status": "SUCCESS",
                "response": json.dumps(expected(110)),
                "duration_seconds": 2,
                "num_turns": 1,
                "usage": {"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
            },
        }
    )
    return events


def parse(events, arm):
    return trials.parse("\n".join(map(json.dumps, events)), arm)


def fake_turn(exe, env, work, arm):
    _, row = parse(stream(arm), arm)
    return work.name, dict(row, wall_seconds=3)


class Trials(unittest.TestCase):
    def test_slow_native_mcp_output(self):
        for prefix in ("Duration: 29s\n", "Duration: 10s\r\n"):
            events = stream("B")
            info = events[-2]["step_update"]["tool_info"]
            info["output"] = prefix + info["output"]
            self.assertTrue(parse(events, "B")[1]["correct"])

    def test_duration_never_authorizes_other_text_or_data(self):
        from compute_lab.agy_output import tool_output

        for raw in (
            'ignored\n{"n":1}',
            'Duration: 29s\nDuration: 1s\n{"n":1}',
            'Duration: -1s\n{"n":1}',
            'Duration: 29s\n{"n":0,"n":1}',
            'Duration: 29s\n{"n":1}\nextra',
            '{"n":true}',
            '{"n":1.0}',
            '{"n":NaN}',
            "[]",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                tool_output(raw, expected={"n": 1})

    def test_correct_stream(self):
        for arm in ("A", "B"):
            _, item = parse(stream(arm), arm)
            self.assertTrue(item["correct"])
            self.assertEqual(item["tool_calls"], int(arm == "B"))

    def test_checkpoint_and_routing(self):
        events = stream("A")
        events.insert(
            -1,
            {
                "event": "step_update",
                "step_update": {
                    "step_type": "checkpoint",
                    "conversation_id": "local-test",
                },
            },
        )
        parse(events, "A")
        events[0]["init"]["model"] = "fallback"
        with self.assertRaises(ValueError):
            parse(events, "A")

    def test_tool_and_trace_mandatory(self):
        for left, right in ("AB", "BA"):
            with self.assertRaises(ValueError):
                parse(stream(left), right)
        events = stream("B")
        with self.assertRaises(ValueError):
            parse([*events[:-1], *events[-2:]], "B")
        events[-2]["step_update"]["tool_info"]["output"] = "{}"
        with self.assertRaises(ValueError):
            parse(events, "B")

    def test_redacted_and_strict(self):
        for key, value in (
            ("conversation_id", "other"),
            ("denied_actions", ["shell"]),
            ("model_id", "auto"),
            ("num_turns", 2),
        ):
            events = stream("A")
            events[-1]["result"][key] = value
            with self.assertRaises(ValueError):
                parse(events, "A")
        events = stream("B")
        events[-1]["result"]["response"] = "{}"
        self.assertFalse(parse(events, "B")[1]["correct"])

    def test_fixed_series_and_drift(self):
        account = Mock()
        account.snapshot.side_effect = [
            dict(gate.quota(meter(), LOGIN)[1], **{"5h": 90 - i}) for i in range(8)
        ]
        with closing(sqlite3.connect(":memory:")) as db:
            rows = trials.run(db, account, Path(), fake_turn, lambda _: None)
            report = trials.summary(rows)
            self.assertEqual(report["order"], "ABBA")
            self.assertEqual(report["correct"], {"A": 2, "B": 2})
            self.assertIsNone(report["subscription_savings"])
            self.assertEqual(report["inter_session_drift_pp"], [1, 1, 1])
            self.assertNotIn("gmail", json.dumps(rows))
            self.assertEqual(
                trials.run(db, account, Path(), Mock(side_effect=AssertionError)), rows
            )

    def test_inflight_not_repeated(self):
        account = Mock()
        account.snapshot.return_value = gate.quota(meter(), LOGIN)[1]
        turn = Mock(side_effect=TimeoutError)
        with closing(sqlite3.connect(":memory:")) as db:
            with self.assertRaises(TimeoutError):
                trials.run(db, account, Path(), turn)
            with self.assertRaises(gate.Hold):
                trials.run(db, account, Path(), turn)
            self.assertEqual(turn.call_count, 1)

    def test_duplicate_session(self):
        account = Mock()
        account.snapshot.return_value = gate.quota(meter(), LOGIN)[1]

        def repeated(*args):
            _, row = fake_turn(*args)
            return "same", row

        with (
            closing(sqlite3.connect(":memory:")) as db,
            self.assertRaises(sqlite3.IntegrityError),
        ):
            trials.run(db, account, Path(), repeated, lambda _: None)

    def test_no_spend_on_low_reserve(self):
        account = Mock()
        account.snapshot.return_value = {"5h": 0}
        turn = Mock()
        with closing(sqlite3.connect(":memory:")) as db, self.assertRaises(gate.Hold):
            trials.run(db, account, Path(), turn)
        turn.assert_not_called()


class Evidence(unittest.TestCase):
    def test_resident_digest(self):
        model = gpu.MODEL_NAME
        dev = "NVIDIA GeForce RTX 3090, 24576 MiB"
        digest = "a" * 64
        tags = {"installed": [{"name": model, "bytes": 2000000, "digest": digest}]}
        answer = {
            "model": model,
            "done": True,
            "done_reason": "stop",
            "eval_count": 4,
            "response": "COS_READY",
        }
        for gpu_text, d, vram, passed in (
            (dev, digest, 200, True),
            (dev, digest, 0, False),
            (dev, "b" * 64, 200, False),
            (dev + "\n" + dev, digest, 200, False),
        ):
            live = {"models": [{"name": model, "size_vram": vram, "digest": d}]}
            with (
                patch.object(gpu, "gpu_probe", return_value=gpu_text),
                patch.object(gpu.api, "model_details", return_value=["completion"]),
                patch.object(gpu.api, "status", return_value=tags),
                patch.object(
                    gpu.api, "request_json", side_effect=[{"models": []}, answer, live]
                ) as request,
            ):
                self.assertEqual(gpu.observe()["vram"] == "pass", passed)
                self.assertEqual(request.call_args_list[1].args[1]["keep_alive"], "12s")

    def test_busy_never_generates(self):
        with (
            patch.object(gpu, "gpu_probe", return_value=""),
            patch.object(gpu, "auto_model", return_value="x"),
            patch.object(gpu.api, "status", return_value={"installed": []}),
            patch.object(gpu.api, "request_json", return_value={"models": [{}]}) as req,
        ):
            self.assertEqual(gpu.observe()["inference"], "unavailable")
            req.assert_called_once_with("/api/ps")

    def test_fixed_public_only(self):
        ok = dict.fromkeys(app.FIELDS, "pass")
        doc = app.envelope(ok, "complete")
        with self.assertRaises(ValueError):
            app.publish(Mock(), dict(doc, account="private"))
        with self.assertRaises(ValueError):
            app.envelope(dict(ok, commercial="unavailable"), "complete")
        with self.assertRaises(ValueError):
            app.envelope(dict(ok, inference="fail"), "complete")

    def test_publish_cas_no_overwrite(self):
        box = Mock()
        status = app.envelope(dict.fromkeys(app.FIELDS, "pass"), "complete")
        with patch.object(
            app,
            "read_remote",
            side_effect=[(app.WAITING, "a" * 40), (status, "b" * 40)],
        ):
            app.publish(box, status)
        path, data = box.api.call_args.args
        self.assertEqual(path, app.ENDPOINT)
        self.assertEqual(data["sha"], "a" * 40)
        self.assertEqual(json.loads(base64.b64decode(data["content"])), status)
        with (
            patch.object(
                app, "read_remote", return_value=({"command": "anything"}, "b" * 40)
            ),
            self.assertRaises(ValueError),
        ):
            app.publish(box, status)
        self.assertEqual(box.api.call_count, 1)

    def test_independent_gpu_and_idempotence(self):
        fake = {
            "rtx3090": "pass",
            "inference": "pass",
            "vram": "pass",
            "vram_bytes": 22,
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            closing(sqlite3.connect(":memory:")) as db,
            redirect_stdout(io.StringIO()),
            patch.object(app, "sdk_ready", return_value=True),
            patch.object(gpu, "observe", return_value=fake) as observe,
            patch.object(trials, "run", side_effect=gate.Hold("credits")) as run,
        ):
            result = app.qualify(Path(tmp), db, Mock())
            self.assertEqual(app.qualify(Path(tmp), db, Mock()), result)
            self.assertEqual(result["checks"]["vram"], "pass")
            self.assertEqual(result["reason"], "credits")
            self.assertNotIn("vram_bytes", json.dumps(result))
            self.assertEqual(run.call_count, observe.call_count)
            self.assertEqual(run.call_count, 1)


class Outbox:
    def __init__(self, initial=app.WAITING):
        self.doc = initial
        self.puts = 0
        self.sha = "a" * 40
        self.error = None
        self.read_failure = False

    def owner(self):
        pass

    def api(self, path, payload=None):
        if payload is None:
            assert path == app.ENDPOINT + "?ref=" + app.relay.BRANCH
            if self.read_failure:
                self.read_failure = False
                raise TimeoutError
            data = app.relay.encode(self.doc)
            return {
                "encoding": "base64",
                "type": "file",
                "content": base64.b64encode(data),
                "size": len(data),
                "sha": self.sha,
            }
        assert path == app.ENDPOINT
        assert self.sha == payload["sha"]
        assert payload["branch"] == app.relay.BRANCH
        self.puts += 1
        error, self.error = self.error, None
        if error == "before":
            raise TimeoutError
        self.doc = json.loads(base64.b64decode(payload["content"]))
        self.sha = f"{self.puts:040x}"
        if error == "after":
            raise TimeoutError
        if error == "read":
            self.read_failure = True
        return {"content": {"sha": self.sha}}


class Recovery(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.box = Outbox()
        self.result = app.envelope(dict.fromkeys(app.FIELDS, "pass"), "complete")
        self.delay = Mock()

    def test_stages(self):
        self.assertIsNone(app.open_session(self.box, self.db, self.delay))
        self.assertEqual(self.box.doc, app.STARTED)
        app.confirm_gpu(
            self.box, dict(self.result["checks"], vram_bytes=1234), self.delay
        )
        self.assertEqual(set(self.box.doc["checks"]), set(app.GPU))
        self.assertTrue(app.deliver(self.box, self.result, self.delay))
        self.assertEqual(self.box.doc, self.result)
        self.assertEqual(app.open_session(self.box, self.db, self.delay), self.result)
        self.assertEqual(self.box.puts, 3)

    def test_recover_v1_without_repeating_work(self):
        self.db.execute("CREATE TABLE final(result TEXT)")
        self.db.execute("INSERT INTO final VALUES (?)", (json.dumps(self.result),))
        recorded = app.open_session(self.box, self.db, self.delay)
        self.assertEqual(recorded, self.result)
        self.assertEqual(self.box.puts, 0)
        self.assertTrue(app.deliver(self.box, recorded, self.delay))
        self.assertEqual(self.box.puts, 1)

    def test_failure_before_commit_retries_same_doc(self):
        self.box.error = "before"
        self.assertTrue(app.deliver(self.box, self.result, self.delay))
        self.assertEqual(self.box.puts, 2)
        self.delay.assert_called_once_with(4)

    def test_failure_after_commit_only_reads(self):
        self.box.error = "after"
        self.assertTrue(app.deliver(self.box, self.result, self.delay))
        self.assertEqual(self.box.puts, 1)
        self.delay.assert_called_once_with(4)

    def test_retry_start_readback_only(self):
        self.box.error = "read"
        self.assertIsNone(app.open_session(self.box, self.db, self.delay))
        self.assertEqual(self.box.puts, 1)
        self.delay.assert_called_once_with(4)

    def test_foreign_start_or_ambiguous_put_cannot_start_turn(self):
        self.box.error = "after"
        with self.assertRaises(ValueError):
            app.open_session(self.box, self.db, self.delay)
        self.assertEqual(self.box.puts, 1)
        with self.assertRaises(ValueError):
            app.open_session(self.box, self.db, self.delay)

    def test_no_terminal_overwrite(self):
        self.box.doc = app.envelope(dict.fromkeys(app.FIELDS, "unavailable"), "credits")
        self.assertFalse(app.deliver(self.box, self.result, self.delay))
        self.assertEqual(self.box.puts, 0)
        self.delay.assert_not_called()

    def test_unexpected_remote_never_dispatches(self):
        self.box.doc = dict(app.STARTED, action="ignored")
        with self.assertRaises(ValueError):
            app.open_session(self.box, self.db, self.delay)
        self.assertEqual(self.box.puts, 0)

    def test_no_raw_or_open_ended_upload(self):
        for doc in (
            dict(app.STARTED, account="private"),
            dict(app.sampled(self.result["checks"]), log="private"),
        ):
            with self.assertRaises((ValueError, KeyError)):
                app.replace(self.box, self.box.sha, doc)
        self.assertEqual(self.box.puts, 0)

    def test_limited_offline_retries(self):
        self.box.owner = Mock(side_effect=TimeoutError)
        self.assertFalse(app.deliver(self.box, self.result, self.delay))
        self.assertEqual(self.box.owner.call_count, 4)
        self.assertEqual(self.box.puts, 0)

    def test_personal_identity_failure_does_not_retry(self):
        self.box.owner = Mock(side_effect=PermissionError)
        self.assertFalse(app.deliver(self.box, self.result, self.delay))
        self.box.owner.assert_called_once()
        self.delay.assert_not_called()
