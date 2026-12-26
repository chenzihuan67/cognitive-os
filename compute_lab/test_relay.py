import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from compute_lab import relay as r


class Box:
    def __init__(self):
        self.doc = {
            "catalog": r.VERSION,
            "seq": 1,
            "job": "accept",
            "expires": int(time.time()) + 100,
            "state": "pending",
        }
        self.sha = 1

    def read(self):
        return self.doc.copy(), self.sha

    def replace(self, sha, doc):
        if sha != self.sha:
            raise ValueError
        self.sha += 1
        self.doc = doc
        return self.sha


class Relay(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.run_tests = Mock(return_value=dict.fromkeys(r.CHECKS["accept"], "pass"))

    def tick(self):
        return r.tick(self.box, self.db, self.run_tests)

    def test_once(self):
        original = self.box.doc.copy()
        self.tick()
        self.assertEqual(
            self.box.doc,
            dict(original, state="done", results=self.run_tests.return_value),
        )
        self.assertEqual(self.tick(), "idle")
        self.box.doc = original
        self.assertEqual(self.tick(), "replay refused")
        self.run_tests.assert_called_once()

    def test_deny(self):
        original = self.box.doc.copy()
        for change in (
            {"job": "cmd"},
            {"seq": True},
            {"seq": 0},
            {"path": "."},
            {"catalog": "old"},
            {"state": "hack"},
        ):
            self.box.doc = dict(original, **change)
            with self.assertRaises(ValueError):
                self.tick()
        for stamp in (1, int(time.time()) + 10 * 86400):
            self.box.doc = dict(original, expires=stamp)
            self.assertEqual(self.tick(), "expired")
        self.run_tests.assert_not_called()

    def test_claim_race(self):
        with (
            patch.object(self.box, "replace", side_effect=ValueError),
            self.assertRaises(ValueError),
        ):
            self.tick()
        self.run_tests.assert_not_called()

    def test_timeout_before_delivery(self):
        with (
            patch.object(self.box, "replace", side_effect=TimeoutError) as put,
            self.assertRaises(TimeoutError),
        ):
            self.tick()
        previous = put.call_args.args[1]
        with patch.object(self.box, "replace", wraps=self.box.replace) as retry:
            self.tick()
            self.assertEqual(retry.call_args_list[0].args[1], previous)
        self.assertEqual(self.box.doc["state"], "done")
        self.run_tests.assert_called_once()

    def test_timeout_after_delivery(self):
        put = self.box.replace

        def lost(sha, doc):
            put(sha, doc)
            raise TimeoutError

        with (
            patch.object(self.box, "replace", side_effect=lost),
            self.assertRaises(TimeoutError),
        ):
            self.tick()
        self.tick()
        self.assertEqual(self.box.doc["state"], "interrupted")
        self.run_tests.assert_not_called()

    def test_claim_limit(self):
        with patch.object(self.box, "replace", side_effect=TimeoutError) as put:
            for _ in range(3):
                with self.assertRaises(TimeoutError):
                    self.tick()
            self.assertEqual(self.tick(), "claim retry limit")
            self.assertEqual(put.call_count, 3)
        self.run_tests.assert_not_called()

    def test_no_retry_if_blob_changed(self):
        with (
            patch.object(self.box, "replace", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            self.tick()
        self.box.sha += 1
        self.assertEqual(self.tick(), "replay refused")
        self.run_tests.assert_not_called()

    def test_no_replay_after_execution_started(self):
        original = self.box.doc.copy()
        self.run_tests.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.box.doc = original
        self.box.sha = 1
        self.assertEqual(self.tick(), "replay refused")
        self.run_tests.assert_called_once()

    def test_crash(self):
        self.run_tests.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.tick()
        self.assertEqual(self.box.doc["state"], "interrupted")
        self.run_tests.assert_called_once()

    def test_unknown_owner(self):
        self.box.doc.update(state="running", claim="a" * 32)
        self.assertEqual(self.tick(), "unowned")
        self.run_tests.assert_not_called()

    def test_retry_delivery_only(self):
        original = self.box.replace

        def unreliable(sha, doc):
            if doc["state"] == "done":
                raise TimeoutError
            return original(sha, doc)

        with (
            patch.object(self.box, "replace", side_effect=unreliable),
            self.assertRaises(TimeoutError),
        ):
            self.tick()
        self.tick()
        self.assertEqual(self.box.doc["state"], "done")
        self.run_tests.assert_called_once()

    def test_refuse_raw_logs(self):
        self.run_tests.return_value["agy"] = "private log"
        with self.assertRaises(ValueError):
            self.tick()
        self.assertNotIn("private", str(self.box.doc))

    def test_account(self):
        with (
            patch.object(r, "binary", return_value="gh"),
            patch.dict(r.os.environ, {"GH_TOKEN": "test"}),
        ):
            client = r.Mailbox()
            self.assertNotIn("GH_TOKEN", client.env)
            client.api = Mock(return_value={"login": "other"})
            with self.assertRaises(PermissionError):
                client.replace("test", self.box.doc)
            client.api.assert_called_once_with("user")

    def test_transport(self):
        with patch.object(r, "binary", return_value="gh"):
            client = r.Mailbox()
        owner = {"login": r.OWNER}
        sha = "a" * 40
        data = {
            "type": "file",
            "encoding": "base64",
            "size": 150,
            "sha": sha,
            "content": r.base64.b64encode(r.encode(self.box.doc)),
        }
        client.api = Mock(
            side_effect=[owner, data, owner, {"content": {"sha": "b" * 40}}]
        )
        doc, rev = client.read()
        self.assertEqual(doc, self.box.doc)
        self.assertEqual(client.replace(rev, doc), "b" * 40)
        payload = client.api.call_args.args[1]
        self.assertEqual(payload["sha"], sha)
        self.assertEqual(payload["branch"], r.BRANCH)


class Status(unittest.IsolatedAsyncioTestCase):
    async def test_workspace(self):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.skipTest("optional MCP SDK")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            db = sqlite3.connect(base / "journal.sqlite")
            try:
                r.tick(Box(), db, lambda job: dict.fromkeys(r.CHECKS[job], "pass"))
            finally:
                db.close()
            server = json.loads(r.relay_config(base))["mcpServers"][r.NAME]
            async with (
                stdio_client(StdioServerParameters(**server)) as streams,
                ClientSession(*streams) as session,
            ):
                await session.initialize()
                self.assertEqual(
                    {t.name for t in (await session.list_tools()).tools},
                    {"cpu", "test_status"},
                )
                out = await session.call_tool("test_status", {})
                self.assertFalse(out.isError)
                self.assertIn("pass", str(out.content))
