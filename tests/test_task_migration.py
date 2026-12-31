"""Synthetic, disposable owner paths. Never select a real instance or engine."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from cognitive_os.queue import JobQueue
from cognitive_os.task_core import Core, digest
from cognitive_os.task_core.inspection import MixedAuthority
from init_instance import initialize
from tests.probe_task_migration import cli, fixture


class Instance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config, self.core, self.task = fixture(self.root / "core", "gpu.text.v1")

    def assert_single(self):
        for name in ("jobs.sqlite3", "studio.sqlite3", "remote-access.sqlite3"):
            self.assertFalse(self.core.path.with_name(name).exists())


class Cli(Instance):
    def test_jobs_tracks_live_state_without_private_input(self):
        data = cli(self.config, "jobs")
        row, = json.loads(data)
        self.assertEqual((row["id"], row["project"], row["state"]), (self.task, "lab", "queued"))
        self.assertEqual(set(row), {"id", "state", "project", "current_attempt", "revoked", "revision"})
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.core.dispatch(ticket, "fixture", pin, b"in", "session")
        self.core.lost(ticket)
        row, = json.loads(cli(self.config, "jobs"))
        self.assertEqual((row["state"], row["current_attempt"]), ("unknown", ticket.attempt))
        self.assert_single()

    def test_old_writers_blocked_before_any_side_effect(self):
        for action, args in (("enqueue", ("lab", "--", sys.executable)), ("work-once", ()),
                             ("cancel", (self.task,)), ("task-review", (self.task,)),
                             ("mark-interrupted", (self.task, "--confirm-worker-stopped")),
                             ("dashboard", ()), ("run", ("lab", "--", sys.executable)),
                             ("hub-review", ("1",))):
            with self.subTest(action=action), self.assertRaises(CalledProcessError) as failed:
                cli(self.config, action, *args)
            self.assertIn("统一内核", failed.exception.stderr)
        with self.assertRaises(MixedAuthority):
            JobQueue(self.config)
        self.assertEqual(self.core.status("owner", self.task)["state"], "queued")
        self.assert_single()

    def test_no_fallback_on_unknown_schema(self):
        with self.core._transaction() as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(CalledProcessError):
            cli(self.config, "jobs")
        self.assert_single()

    def test_simultaneous_initialization_chooses_one_authority(self):
        config = initialize(self.root / "race")
        gate = Barrier(2, timeout=10)

        def construct(factory):
            gate.wait()
            try:
                factory(config)
                return True
            except MixedAuthority:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(construct, [JobQueue, lambda c: Core(c, "owner")])), 1)
        self.assertEqual(len(list((config.parent / ".cognitive-os").glob("*.sqlite3"))), 1)


class StudioSession(Instance):
    def setUp(self):
        super().setUp()
        from threading import Thread
        from cognitive_os import ship
        self.http, url, control, _ = self.enterContext(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.assertIsNone(control)
        self.origin, self.key = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.shutdown)

    def post(self, action, args, key=None, origin=None):
        from contextlib import closing
        from http.client import HTTPConnection
        with closing(HTTPConnection(*self.http.server_address, timeout=5)) as conn:
            conn.request("POST", "/api", json.dumps(dict(action=action, args=args)),
                         {"X-Session": key or self.key, "Origin": origin or self.origin,
                          "Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    def test_same_ids_in_studio_and_cli(self):
        from cognitive_os.studio import Studio
        with self.assertRaises(MixedAuthority):
            Studio(self.config)
        status, data = self.post("snapshot", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["tasks"], json.loads(cli(self.config, "jobs")))
        self.assertTrue(data["read_only"])
        self.assertFalse(data["remote_configurable"])
        self.core.cancel("owner", self.task)
        self.assertEqual(self.post("snapshot", {})[1]["tasks"][0]["state"], "cancelled")
        self.assert_single()

    def test_deny_foreign_session_and_legacy_actions(self):
        from cognitive_os.studio_server import dispatch
        self.assertEqual(self.post("snapshot", {}, key="bad")[0], 403)
        self.assertEqual(self.post("snapshot", {}, origin="http://other")[0], 403)
        with self.assertRaises(ValueError):
            dispatch(self.http.remote_access.app, "snapshot", {}, request_role="personal")
        for action in ("run", "submit", "decide", "freeComfy", "assetStart", "result"):
            self.assertEqual(self.post(action, {"ident": self.task})[0], 400)
        self.assert_single()

    def test_original_assets_and_read_only_script(self):
        from contextlib import closing
        from http.client import HTTPConnection
        for route, marker in (("/", b"workspaceSummary"), ("/studio.js", b"data.read_only")):
            with closing(HTTPConnection(*self.http.server_address, timeout=5)) as conn:
                conn.request("GET", route)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(marker, response.read())
