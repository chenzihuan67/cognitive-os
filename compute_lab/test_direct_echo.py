"""Only synthetic status documents and a loopback model. Never use a logged-in client."""

import base64
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from compute_lab import build_echo, model_check, personal_gate, personal_trials
from compute_lab import direct_echo as app
from compute_lab.clients import binary
from compute_lab.providers import environment
from compute_lab.relay import encode
from compute_lab.test_personal import stream
from compute_lab.test_usage import TABLE

LOGIN = "Logged in as example@gmail.com.\r\n"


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

    def test_recover_from_exact_unsubmitted_profile_hold(self):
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
                    ("ok", LOGIN, ""),
                    ("ok", TABLE, ""),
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
                        [(1, "held", "profile"), (2, "verified", "complete")],
                    )
                    self.assertEqual(
                        db.execute("SELECT * FROM model_check").fetchall(),
                        [(1, "pass")],
                    )
            self.assertEqual(native.call_count, 3)
            self.assertEqual(path.stat().st_size, 0)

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
                    ["agy", "usage"],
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
                account.snapshot.return_value = app.text_meter(TABLE)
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
                env=env,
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
        print(
            "Fresh isolated agy created empty default, listed no MCP servers, profile accepted unchanged file."
        )


if __name__ == "__main__":
    from compute_lab.personal_smoke import smoke

    if not unittest.main(exit=False).result.wasSuccessful():
        raise SystemExit(1)
    check_native_default()
    smoke(direct=generated().echo)
