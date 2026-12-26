"""Only synthetic status documents and a loopback model. Never use a logged-in client."""

import base64
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, contextmanager, redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from compute_lab import build_echo, model_check, personal_gate, personal_trials
from compute_lab import direct_echo as app
from compute_lab.clients import binary
from compute_lab.providers import environment
from compute_lab.relay import encode
from compute_lab.test_personal import stream
from compute_lab.test_usage import TABLE
from compute_lab.usage import text_meter

LOGIN = "Logged in as example@gmail.com.\r\n"
OAUTH_LOGIN = "Signed in as example@gmail.com (Google OAuth).\r\n"


def native_report():
    """Fully synthetic usage --json envelope, with an idle partner window."""
    groups = []
    for group, prefix in (("Gemini Models", "gemini"), ("Claude and GPT models", "3p")):
        buckets = []
        for key, name in (("5h", "Five Hour"), ("weekly", "Weekly")):
            idle = prefix == "3p" and key == "5h"
            buckets.append(
                {
                    "id": prefix + "-" + key,
                    "name": name + " Limit Remaining",
                    "window": key,
                    "remaining_fraction": 1 if idle else 0.625,
                    "reset_time": "1970-01-01T00:00:00Z"
                    if idle
                    else "2032-08-09T01:42:10.123Z",
                }
            )
        groups.append({"name": group, "buckets": buckets})
    return {
        "status": "SUCCESS",
        "num_turns": 0,
        "response": "unformatted",
        "command": {"name": "usage", "data": {"groups": groups}},
    }


def generated():
    module = ModuleType("offline_generated_check")
    data = build_echo.render().split(b"\n", 1)[1]
    exec(compile(data, "check.cmd", "exec"), module.__dict__)  # noqa: S102
    return module


class Sink:
    def __init__(self, doc):
        self.doc = doc
        self.writes = 0
        self.owners = 0
        self.lost = False

    def owner(self):
        self.owners += 1

    def api(self, path, payload=None):
        data = encode(self.doc)
        sha = hashlib.sha256(data).hexdigest()[:40]
        if payload is None:
            assert path == app.RECEIPT + "?ref=" + app.BRANCH
            return {
                "type": "file",
                "encoding": "base64",
                "size": len(data),
                "content": base64.b64encode(data),
                "sha": sha,
            }
        assert (
            payload["sha"] == sha
            and path == app.RECEIPT
            and payload["branch"] == app.BRANCH
        )
        self.writes += 1
        self.doc = json.loads(base64.b64decode(payload["content"]))
        if self.lost:
            raise TimeoutError


class TestDirect(unittest.TestCase):
    def test_generated_entry_reopen_and_receipt(self):
        """Use the real Windows lock on CI. Only synthetic reports and a local sink."""
        mod = generated()
        events = stream("A")
        events[-1]["result"]["response"] = "COS_READY"
        ok = ("ok", "\n".join(map(json.dumps, events)), "")
        for reply, expected, code in (
            (ok, mod.status("verified", "complete"), 0),
            (("timeout", "", ""), mod.status("unconfirmed", "cli"), 2),
        ):
            with tempfile.TemporaryDirectory(prefix="echo path ") as folder:
                home = Path(folder).resolve()
                local = home / "Local"
                state = local / "CognitiveOS-Personal-1"
                state.mkdir(parents=True)
                db_path = state / "echo.sqlite"
                with closing(sqlite3.connect(db_path)) as db:
                    db.executescript("""
                        CREATE TABLE direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT);
                        INSERT INTO direct_result VALUES(1,'held','profile');
                        INSERT INTO direct_result VALUES(2,'held','usage_table');
                        INSERT INTO direct_result VALUES(3,'held','identity');
                        CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT);
                    """)
                sink = Sink(mod.EMPTY)
                console = io.StringIO()
                windows = SimpleNamespace(
                    name="nt",
                    environ=os.environ,
                    pathsep=os.pathsep,
                    defpath=os.defpath,
                )
                shell = Mock()
                shell.windll.shell32.IsUserAnAdmin.return_value = 0
                # Never refer to a real account, executable, credential or repository.
                env = {
                    "PATH": "",
                    "PROGRAMFILES": str(home),
                    "LOCALAPPDATA": str(local),
                }
                with (
                    patch.dict(os.environ, env, clear=True),
                    patch.dict(
                        sys.modules, {} if os.name == "nt" else {"msvcrt": Mock()}
                    ),
                    patch.object(Path, "home", return_value=home),
                    patch.object(mod, "os", windows),
                    patch.object(mod, "ctypes", shell),
                    patch.object(mod, "Mailbox", return_value=sink),
                    patch.object(mod, "check_binary"),
                    patch.object(
                        mod,
                        "invoke",
                        side_effect=[
                            ("ok", "", OAUTH_LOGIN),
                            ("ok", json.dumps(native_report()), ""),
                            reply,
                        ],
                    ) as invoke,
                    redirect_stdout(console),
                ):
                    self.assertEqual(mod.run_direct(), code)
                    self.assertEqual(mod.run_direct(), code)
                self.assertEqual(sink.doc, expected)
                self.assertEqual(sink.writes, 1)
                self.assertEqual(invoke.call_count, 3)
                self.assertEqual(
                    invoke.call_args.args[0][1:], mod.command("agy", "echo")[1:]
                )
                self.assertNotIn("gmail", console.getvalue())
                self.assertNotIn("remaining_fraction", console.getvalue())
                self.assertEqual(
                    {p.name for p in state.iterdir()}, {"guard", "echo.sqlite"}
                )
                with closing(sqlite3.connect(db_path)) as db:
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM direct_result").fetchone(),
                        (4,),
                    )
                    self.assertEqual(
                        db.execute("SELECT state FROM model_check").fetchall(),
                        [("pass" if code == 0 else "reserved",)],
                    )

    def test_json_receipt_precedes_any_text_display(self):
        mod = generated()
        doc = native_report()
        for raw in (doc, doc["command"]["data"]):
            for output_pipe in ("stdout", "stderr"):
                line = "\ufeff" + json.dumps(raw) + "\r\n"
                response = (
                    ("ok", line, "") if output_pipe == "stdout" else ("ok", "", line)
                )
                with (
                    tempfile.TemporaryDirectory() as temp,
                    patch.dict(os.environ, {}, clear=True),
                    patch.object(mod, "check_binary"),
                    patch.object(
                        mod, "invoke", side_effect=[("ok", "", LOGIN), response]
                    ) as cli,
                ):
                    root = Path(temp).resolve()
                    account = mod.DirectAccount("agy", root, root)
                    self.assertEqual(account.snapshot()["5h"], 62.5)
                    self.assertEqual(
                        [call.args[0][1:] for call in cli.call_args_list],
                        [["login", "--status"], ["usage", "--json"]],
                    )
                    self.assertEqual(account.env["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")

    def test_blank_report_allows_one_display_read_only(self):
        a = app.DirectAccount("agy", Path("."), Path("."))
        for blank in ("", "{}"):
            a.query = Mock(side_effect=[blank, TABLE])
            self.assertEqual(a.read_usage()[1]["weekly"], 63)
            self.assertEqual(
                [c.args for c in a.query.call_args_list],
                [("usage", "--json"), ("usage", "--output-format", "text")],
            )

    def test_partial_or_conflicting_data_never_falls_back(self):
        for bad in (
            "disabled",
            "duplicate",
            "wrong_cmd",
            "error",
            "turn",
            "wrong_window",
            "absolute",
            "missing",
            "mismatch",
            "stale",
            "low",
            "unlabelled",
            "team",
            "paid",
        ):
            doc = native_report()
            groups = doc["command"]["data"]["groups"]
            buckets = groups[0]["buckets"]
            if bad == "disabled":
                buckets[1]["disabled"] = True
            elif bad == "duplicate":
                buckets.append(buckets[1])
            elif bad == "wrong_cmd":
                doc["command"]["name"] = "other"
            elif bad == "error":
                doc["command"]["data"]["status"] = "ERROR"
            elif bad == "turn":
                doc["num_turns"] = 1
            elif bad == "wrong_window":
                buckets[0]["window"] = "weekly"
            elif bad == "absolute":
                buckets[0]["remaining_amount"] = 41
            elif bad == "missing":
                buckets.pop()
            elif bad == "mismatch":
                buckets[1]["name"] = "Five Hour Limit Remaining"
            elif bad == "stale":
                buckets[0]["reset_time"] = "2020-01-01T00:00:00Z"
            elif bad == "low":
                buckets[0]["remaining_fraction"] = 0.19
            elif bad == "unlabelled":
                groups.pop()
            elif bad == "team":
                groups[1]["description"] = "pay-as-you-go"
            else:
                doc["useG1Credits"] = True
            with (
                self.subTest(bad=bad),
                closing(sqlite3.connect(":memory:")) as db,
                patch.object(app, "profile"),
                patch.object(app, "check_binary"),
                patch.object(model_check, "echo") as echo,
            ):
                account = app.DirectAccount("agy", Path("."), Path("."))
                account.query = Mock(side_effect=[LOGIN, json.dumps(doc), TABLE])
                result = app.outcome(account, db)
                self.assertEqual(result["state"], "held")
                self.assertEqual(account.query.call_count, 2)
                echo.assert_not_called()
                self.assertEqual(
                    db.execute("SELECT count(*) FROM model_check").fetchone()[0], 0
                )

    def test_native_pipes_with_spaces_and_explicit_json_argument(self):
        # Actual shell-free subprocess launch. No user account or model endpoint.
        module = generated()
        stub = """
import os,sys
assert os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE")=="true"
assert sys.argv[1:] in (["login","--status"],["usage","--json"])
if sys.argv[1]=="login":
    print(LOGIN,file=sys.stderr)
else:
    print(REPORT,file=sys.stdout)
"""
        with (
            tempfile.TemporaryDirectory(prefix="quota check ") as folder,
            patch.dict(os.environ, {}, clear=False),
            patch.object(module, "profile"),
            patch.object(module, "check_binary"),
        ):
            root = Path(folder).resolve()
            cli = root / "test subprocess.py"
            cli.write_text(
                "LOGIN="
                + repr(LOGIN)
                + "\nREPORT="
                + repr(json.dumps(native_report()))
                + "\n"
                + stub,
                encoding="ascii",
            )
            invoke = module.invoke

            def fixture(argv, *args):
                return invoke([sys.executable, "-I", "-B", str(cli), *argv[1:]], *args)

            with patch.object(module, "invoke", side_effect=fixture):
                result = module.DirectAccount("agy", root, root).snapshot()
                self.assertEqual(result["weekly"], 62.5)

    def test_zero_byte_exception_is_only_for_the_native_default(self):
        mod = generated()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(os.environ, {}, clear=True),
        ):
            root = Path(temp).resolve()
            default = root / ".gemini/config/mcp_config.json"
            default.parent.mkdir(parents=True)
            for content in (b"", b"{}", b'{"mcpServers":{}}'):
                default.write_bytes(content)
                mod.profile(root, detail=True)
                self.assertEqual(default.read_bytes(), content)
            for content in (
                b" ",
                b"{",
                b"null",
                b"[]",
                b'{"mcpServers":{"a":{}}}',
                b'{"mcpServers":{},"mcpServers":{}}',
            ):
                default.write_bytes(content)
                with self.assertRaises(mod.Hold) as err:
                    mod.profile(root, detail=True)
                self.assertEqual(err.exception.code, "profile_mcp")
            default.write_bytes(b"")
            other = root / ".gemini/mcp_config.json"
            other.write_bytes(b"")
            with self.assertRaises(mod.Hold):
                mod.profile(root, detail=True)

    def test_profile_reason_is_redacted(self):
        mod = generated()
        for data, reason in (
            (b"", "profile_settings"),
            (b'{"permissions":{"allow":["command(*)"]}}', "profile_permissions"),
            (b'{"useG1Credits":true}', "credits"),
            (b'{"modelProvider":"gemini"}', "profile_settings"),
        ):
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch.dict(os.environ, {}, clear=True),
            ):
                root = Path(tmp).resolve()
                file = root / ".gemini/antigravity-cli/settings.json"
                file.parent.mkdir(parents=True)
                file.write_bytes(data)
                with self.assertRaises(mod.Hold) as error:
                    mod.profile(root, detail=True)
                self.assertEqual(error.exception.code, reason)
                self.assertEqual(mod.status("held", reason)["reason"], reason)

    def test_recovery_requires_old_hold_and_intact_attempt_history(self):
        mod = generated()
        for first, attempt in (
            (None, None),
            (("held", "credits"), None),
            (("held", "profile"), "missing"),
            (("unconfirmed", "cli"), None),
            (("verified", "complete"), None),
            (("held", "profile"), "reserved"),
            (("held", "profile"), "pass"),
        ):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute(
                    "CREATE TABLE direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT)"
                )
                if first:
                    db.execute("INSERT INTO direct_result VALUES(1,?,?)", first)
                    db.execute(
                        "INSERT INTO direct_result VALUES(2,'held','usage_table')"
                    )
                    db.execute("INSERT INTO direct_result VALUES(3,'held','identity')")
                if attempt != "missing":
                    db.execute(
                        "CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT)"
                    )
                    if attempt:
                        db.execute("INSERT INTO model_check VALUES(1,?)", (attempt,))
                with patch.object(mod, "once") as invoke:
                    res = mod.outcome(Mock(), db, recovery_only=True)
                    self.assertIn(res["state"], ("held", "unconfirmed"))
                    invoke.assert_not_called()

    def test_recover_from_exact_unsubmitted_holds(self):
        mod = generated()
        events = stream("A")
        events[-1]["result"]["response"] = "COS_READY"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
            patch.object(mod, "check_binary"),
            patch.object(
                mod,
                "invoke",
                side_effect=[
                    ("ok", OAUTH_LOGIN, ""),
                    ("ok", json.dumps(native_report()), ""),
                    ("ok", "\n".join(map(json.dumps, events)), ""),
                ],
            ) as native,
        ):
            root = Path(tmp).resolve()
            path = root / ".gemini/config/mcp_config.json"
            path.parent.mkdir(parents=True)
            path.touch()
            db_path = root / "echo.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                db.execute(
                    "CREATE TABLE direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT)"
                )
                db.execute(
                    "CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT)"
                )
                with db:
                    db.execute("INSERT INTO direct_result VALUES(1,'held','profile')")
                    db.execute(
                        "INSERT INTO direct_result VALUES(2,'held','usage_table')"
                    )
                    db.execute("INSERT INTO direct_result VALUES(3,'held','identity')")
            for _ in range(2):
                with closing(sqlite3.connect(db_path)) as db:
                    doc = mod.outcome(
                        mod.DirectAccount("agy", root, root), db, recovery_only=True
                    )
                    self.assertEqual(doc, mod.status("verified", "complete"))
                    self.assertEqual(
                        db.execute(
                            "SELECT * FROM direct_result ORDER BY id"
                        ).fetchall(),
                        [
                            (1, "held", "profile"),
                            (2, "held", "usage_table"),
                            (3, "held", "identity"),
                            (4, "verified", "complete"),
                        ],
                    )
                    self.assertEqual(
                        db.execute("SELECT * FROM model_check").fetchall(),
                        [(1, "pass")],
                    )
            self.assertEqual(native.call_count, 3)
            self.assertEqual(path.stat().st_size, 0)

    def test_missing_or_conflicting_second_hold_cannot_submit(self):
        mod = generated()
        for second in (
            None,
            ("held", "identity"),
            ("verified", "complete"),
            ("unconfirmed", "receipt"),
        ):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute(
                    "CREATE TABLE direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT)"
                )
                db.execute(
                    "CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT)"
                )
                db.execute("INSERT INTO direct_result VALUES(1,'held','profile')")
                if second:
                    db.execute("INSERT INTO direct_result VALUES(2,?,?)", second)
                db.execute("INSERT INTO direct_result VALUES(3,'held','identity')")
                with patch.object(mod, "once") as invoke:
                    self.assertEqual(
                        mod.outcome(Mock(), db, recovery_only=True),
                        mod.status("held", "prior"),
                    )
                    invoke.assert_not_called()

    def test_earlier_attempts_never_authorize_fresh_login(self):
        mod = generated()
        for third in (
            None,
            ("held", "profile"),
            ("unconfirmed", "cli"),
            ("verified", "complete"),
        ):
            with closing(sqlite3.connect(":memory:")) as db:
                db.executescript("""
                    CREATE TABLE direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT);
                    INSERT INTO direct_result VALUES(1,'held','profile');
                    INSERT INTO direct_result VALUES(2,'held','usage_table');
                    CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT);
                """)
                if third:
                    db.execute("INSERT INTO direct_result VALUES(3,?,?)", third)
                with patch.object(mod, "invoke") as native:
                    self.assertEqual(
                        mod.outcome(Mock(), db, recovery_only=True),
                        mod.status("held", "prior"),
                    )
                    native.assert_not_called()

    def test_exact_google_oauth_marker(self):
        mod = generated()
        for report in (TABLE, json.dumps(native_report())):
            for login in (
                OAUTH_LOGIN,
                OAUTH_LOGIN.strip().rstrip("."),
                "\x1b[32m" + OAUTH_LOGIN.strip() + "\x1b[0m",
            ):
                self.assertEqual(
                    mod.identity(login, report, native_usage=report),
                    "example@gmail.com",
                )
            for login in (
                OAUTH_LOGIN.replace("gmail.com", "company.invalid"),
                OAUTH_LOGIN.replace("Google OAuth", "Google Cloud / Enterprise"),
                OAUTH_LOGIN.replace("Google OAuth", "Enterprise LLM Gateway"),
                OAUTH_LOGIN.replace("Google OAuth", "unknown"),
                OAUTH_LOGIN + "extra",
                OAUTH_LOGIN + "Signed in as other@gmail.com.",
                OAUTH_LOGIN.replace("Google OAuth", "API key"),
                OAUTH_LOGIN.replace("Google OAuth", "Google OAuth) (credits"),
            ):
                with self.subTest(login=login), self.assertRaises(mod.Hold):
                    mod.identity(login, report, native_usage=report)
        with self.assertRaises(mod.Hold):
            mod.identity(OAUTH_LOGIN, TABLE)

    def test_sign_in_failure_is_distinct_from_format(self):
        mod = generated()
        for response, reason in (
            (("failed", "", "offline"), "login_read"),
            (("ok", "Signed in as example@gmail.com (unknown).", ""), "login_format"),
            (
                ("ok", "Signed in as example@company.invalid (Google OAuth).", ""),
                "identity",
            ),
        ):
            with (
                closing(sqlite3.connect(":memory:")) as db,
                patch.object(mod, "profile"),
                patch.object(mod, "check_binary"),
                patch.object(mod, "invoke", side_effect=[response, ("ok", TABLE, "")]),
                patch.object(mod, "echo") as echo,
            ):
                account = mod.DirectAccount("agy", Path("."), Path("."))
                self.assertEqual(mod.outcome(account, db), mod.status("held", reason))
                echo.assert_not_called()

    def test_conflicting_pipes_are_not_a_valid_allowance(self):
        mod = generated()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                mod,
                "invoke",
                return_value=("ok", json.dumps(native_report()), "unexpected warning"),
            ),
        ):
            account = mod.DirectAccount("agy", Path(folder), Path(folder))
            with self.assertRaises(mod.Hold) as exc:
                account.read_usage()
            self.assertEqual(exc.exception.code, "usage_conflict")

    def test_no_install_or_delegation(self):
        payload = build_echo.render()
        self.assertEqual(payload, build_echo.render())
        for word in (
            b"urllib",
            b"layout_report",
            b"compute-relay.json",
            b"--remote-agent",
            b"pip install",
            b"compute-personal.json",
            b"call_mcp_tool",
            b"example@gmail.com",
        ):
            self.assertNotIn(word, payload)
        mod = generated()
        self.assertEqual(
            mod.command("agy", "echo"), personal_trials.command("agy", "echo")
        )
        with self.assertRaises(ValueError):
            mod.command("agy", "B")
        self.assertEqual(mod.REASONS, app.REASONS)

    def test_standalone_one_call(self):
        mod = generated()
        events = stream("A")
        events[-1]["result"]["response"] = "COS_READY"
        with (
            tempfile.TemporaryDirectory() as temp,
            closing(sqlite3.connect(":memory:")) as db,
            patch.object(mod, "profile"),
            patch.object(mod, "check_binary"),
            patch.object(
                mod,
                "invoke",
                side_effect=[
                    ("ok", "", LOGIN),
                    ("ok", TABLE, ""),
                    ("ok", "\n".join(map(json.dumps, events)), ""),
                ],
            ) as native,
        ):
            account = mod.DirectAccount("agy", Path(temp), Path(temp))
            result = mod.outcome(account, db)
            self.assertEqual(result, app.status("verified", "complete"))
            self.assertEqual(mod.outcome(account, db), result)
            calls = [c.args[0] for c in native.call_args_list]
            self.assertEqual(
                calls,
                [
                    ["agy", "login", "--status"],
                    ["agy", "usage", "--json"],
                    mod.command("agy", "echo"),
                ],
            )
            box = Sink(app.EMPTY)
            self.assertTrue(mod.deliver_result(box, result))
            self.assertEqual(box.doc, result)
            self.assertNotIn("gmail", json.dumps(result))
            self.assertEqual(box.writes, 1)

    def test_personal_login_and_both_included_groups_required(self):
        for login, display in (
            ("", TABLE),
            ("Logged in as user@firm.test", TABLE),
            ("Logged in as test@gmail.com. Workspace", TABLE),
            ("Logged in as test@gmail.com. AI credit overages enabled", TABLE),
            ("Authenticated", TABLE + "\nLogged in as example@gmail.com."),
            (LOGIN, TABLE.split("Claude")[0]),
            (LOGIN, TABLE + "\nPay-as-you-go"),
            (LOGIN, TABLE.replace("33%", "invalid")),
            (LOGIN, TABLE.replace("Claude and GPT models", "Gemini Team")),
            (LOGIN, TABLE.replace("Five Hour Limit", "Weekly Limit")),
        ):
            with (
                self.subTest(login=login),
                closing(sqlite3.connect(":memory:")) as db,
                patch.object(personal_gate, "profile"),
                patch.object(app, "profile"),
                patch.object(app, "check_binary"),
                patch.object(model_check, "echo") as echo,
            ):
                account = app.DirectAccount("agy", Path("."), Path("."))
                account.query = Mock(side_effect=[login, display])
                self.assertEqual(app.outcome(account, db)["state"], "held")
                echo.assert_not_called()
        with self.assertRaises(personal_gate.Hold):
            personal_gate.identity(LOGIN, TABLE)

    def test_no_replay_after_partial_or_previous_session(self):
        for old in ("pass", "reserved", None):
            with (
                closing(sqlite3.connect(":memory:")) as db,
                patch.object(model_check, "echo", side_effect=TimeoutError) as echo,
            ):
                if old:
                    db.execute(
                        "CREATE TABLE model_check(id INTEGER PRIMARY KEY, state TEXT)"
                    )
                    db.execute("INSERT INTO model_check VALUES(1,?)", (old,))
                account = Mock(temp=Path("."))
                account.snapshot.return_value = text_meter(TABLE)
                first = app.outcome(account, db)
                self.assertEqual(
                    first,
                    app.status("held", "prior")
                    if old == "pass"
                    else app.status("unconfirmed", "interrupted"),
                )
                self.assertEqual(app.outcome(account, db), first)
                self.assertEqual(echo.call_count, 0 if old else 1)

    def test_status_only_retry_and_conflicts(self):
        doc = app.status("verified", "complete")
        box = Sink(app.EMPTY)
        box.lost = True
        self.assertTrue(app.deliver_result(box, doc, lambda _: None))
        self.assertEqual(box.writes, 1)
        for previous in (
            app.status("held", "plan"),
            dict(app.EMPTY, command="run"),
            {"state": "verified"},
        ):
            box = Sink(previous)
            self.assertFalse(app.deliver_result(box, doc))
            self.assertEqual(box.writes, 0)
        box = Sink(app.EMPTY)
        self.assertFalse(app.deliver_result(box, dict(doc, usage=1)))
        self.assertFalse(app.deliver_result(box, dict(doc, reason="identity")))
        self.assertEqual(box.writes, 0)


@contextmanager
def native_test_home():
    temp = tempfile.TemporaryDirectory()
    root = Path(temp.name).resolve()
    try:
        yield root
    finally:
        # The vendor updater can keep its handle open briefly after usage exits.
        # Only retry test-directory cleanup, without killing or invoking agy again.
        deadline = time.monotonic() + 40
        while True:
            try:
                temp.cleanup()
                break
            except PermissionError as error:
                if (
                    getattr(error, "winerror", None) != 32
                    or not error.filename
                    or Path(error.filename).resolve()
                    != root / ".gemini/antigravity-cli/updater/update.lock"
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(0.5)
        assert not root.exists()


def check_native_default():
    """Reproduce the stock 1.6.4 file without using any existing login."""
    mod = generated()
    exe = binary("agy")
    with native_test_home() as root:
        folder = str(root)
        env = environment(root)
        env.update(
            APPDATA=folder,
            LOCALAPPDATA=folder,
            HTTPS_PROXY="http://127.0.0.1:1",
            HTTP_PROXY="http://127.0.0.1:1",
        )

        def run(*args):
            return subprocess.run(
                [exe, *args],
                env={**env, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
                cwd=root,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=35,
                check=False,
            )

        default = root / ".gemini/config/mcp_config.json"
        assert not default.exists()
        probe = run("usage", "--json")
        assert (
            probe.returncode != 0 and default.is_file() and default.stat().st_size == 0
        )
        listing = run("mcp", "list")
        assert (
            listing.returncode == 0
            and b"No MCP servers configured" in listing.stdout + listing.stderr
        )
        with patch.dict(os.environ, env, clear=True):
            mod.profile(root, detail=True)
        assert default.read_bytes() == b""
        assert not (root / ".gemini/antigravity-cli/updater/update.lock").exists()
        print(
            "Fresh isolated agy created empty default, listed no MCP servers, profile accepted unchanged file."
        )


if __name__ == "__main__":
    from compute_lab.personal_smoke import smoke

    if not unittest.main(exit=False).result.wasSuccessful():
        raise SystemExit(1)
    check_native_default()
    smoke(direct=generated().echo)
