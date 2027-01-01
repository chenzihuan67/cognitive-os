"""Synthetic, disposable owner paths. Never select a real instance or engine."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from subprocess import CalledProcessError
import sys
import subprocess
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

    def test_dashboard_unified_serves_same_owner_ledger_and_no_legacy_fallback(self):
        from contextlib import redirect_stdout
        from http.client import HTTPConnection
        from io import StringIO
        from threading import Thread
        from urllib.parse import urlsplit
        from unittest.mock import patch
        from cognitive_os import cli as entry, ship

        before = self.core.path.read_bytes()
        real = ship.studio_server.server
        captured = []
        def loopback(app):
            server, address = real(app)
            captured.append(server)
            return server, address

        def run_requests(address):
            url = urlsplit(address)
            def snapshot():
                client = HTTPConnection(url.hostname, url.port, timeout=5)
                try:
                    client.request("POST", "/api", json.dumps(dict(action="snapshot", args={})),
                                   {"Origin":"http://" + url.netloc, "X-Session":url.fragment,
                                    "Content-Type":"application/json"})
                    response = client.getresponse()
                    captured.append((response.status, json.loads(response.read())))
                finally:
                    client.close()
                    captured[0].shutdown()
            worker = Thread(target=snapshot)
            worker.start()
            return True

        with patch.object(ship.studio_server, "server", side_effect=loopback), \
                patch("webbrowser.open", side_effect=run_requests), redirect_stdout(StringIO()) as output:
            self.assertEqual(entry.main(["dashboard", "--unified", "--open", str(self.config)]), 0)
        self.assertNotIn("http", output.getvalue())
        self.assertEqual(captured[0].server_address[0], "127.0.0.1")
        status, data = captured[1]
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in data["tasks"]], [self.task])
        self.assertNotIn("owner_session", data)
        self.assertEqual(before, self.core.path.read_bytes())
        with ship.workspaces(self.config.parent, require_core=True):
            with self.assertRaises(ValueError), ship.workspaces(self.config.parent, require_core=True):
                self.fail("second session")
        for flags in ((), ("--port", "8765"), ("--vault-research-copy",), ("--disk", ".")):
            with self.assertRaises(CalledProcessError):
                cli(self.config, "dashboard", "--unified", *flags)
        empty = initialize(self.root / "empty")
        with self.assertRaises(CalledProcessError):
            cli(empty, "dashboard", "--unified", "--open")
        with patch.object(ship.studio_server, "Studio", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "统一内核"), ship.workspaces(empty.parent, require_core=True):
                self.fail("legacy fallback")
        self.assert_single()

    def test_unified_enqueue_and_work_once_only_dispatch_the_named_authorized_calculation(self):
        import time
        from cognitive_os.task_core import cpu

        def invoke(action, body, *args, ok=True, instance=self.config):
            result = subprocess.run([sys.executable, "-BS", "-m", "cognitive_os.cli", action, "--unified",
                                     str(instance), *args], input=body if type(body) is str else json.dumps(body),
                                    capture_output=True,
                                    text=True, timeout=10)
            self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
            if ok:
                return json.loads(result.stdout)

        until = int(time.time()) + 600
        request = dict(values=[47, 5], request="e"*32, deadline=until)
        invoke("enqueue", request, cpu.PROJECT, ok=False)
        other = initialize(self.root / "other")
        invoke("enqueue", request, cpu.PROJECT, ok=False, instance=other)
        self.assertFalse((other.parent / ".cognitive-os" / "jobs.sqlite3").exists())
        self.core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        project = "a"*32
        cpu.command(self.core.path, dict(operation="create_project", project=project, confirmed=True))
        invoke("enqueue", request, project, "--", "unavailable_command", ok=False)
        for change in (dict(project=project), dict(operation="authorize"), dict(argv=["no"]),
                       dict(request="z"*5000)):
            invoke("enqueue", dict(request, **change), project, ok=False)
        self.assertEqual(len(json.loads(cli(self.config, "jobs"))), 1)
        invoke("enqueue", '{"values":[1,2],' + json.dumps(request)[1:], project, ok=False)
        task = invoke("enqueue", request, project)
        self.assertEqual(task, invoke("enqueue", request, project))
        self.assertEqual(task["state"], "waiting_authorization")
        body = dict(project=project, task=task["task"], revision=1, fingerprint=task["fingerprint"])
        invoke("work-once", body, ok=False)
        cpu.command(self.core.path, dict(operation="authorize", project=project, task=task["task"],
                                         fingerprint=task["fingerprint"], pin=task["pin"], until=until, confirmed=True))
        for change in (dict(operation="review"), dict(revision=2), dict(project="c"*32), dict(fingerprint="f"*64)):
            invoke("work-once", dict(body, **change), ok=False)
        self.assertIsNone(self.core.status("owner", task["task"])["current_attempt"])
        result = invoke("work-once", body)
        self.assertEqual((result["state"], result["result"], result["executed"]), ("review", 42, True))
        self.assertFalse(invoke("work-once", body)["executed"])
        self.assertEqual(self.core.status("owner", self.task)["state"], "queued")
        self.assert_single()

    def test_unified_cancel_and_interruption_require_same_attempt_and_evidence(self):
        from cognitive_os.ship_update import update_hold
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.core.dispatch(ticket, "fixture", pin, b"in", "session")
        self.core.lost(ticket)
        before = self.core.resources("owner")
        self.assertTrue(before)
        result = json.loads(cli(self.config, "cancel", self.task, "--unified"))
        self.assertEqual(result["state"], "cancel_requested")
        self.assertEqual(json.loads(cli(self.config, "cancel", self.task, "--unified")), result)
        self.assertEqual(self.core.resources("owner"), before)
        cmd = [sys.executable, "-BS", "-m", "cognitive_os.cli", "mark-interrupted", str(self.config),
               self.task, "--unified", "--confirm-worker-stopped"]
        proof = dict(attempt=ticket.attempt, session="session", evidence_hash=digest(b"stopped"), verified_stopped=True)

        def invoke(payload, command=cmd):
            return subprocess.run(command, input=json.dumps(payload), capture_output=True, text=True, timeout=15)
        self.assertNotEqual(invoke(proof, cmd[:-1]).returncode, 0)
        for bad in (dict(attempt="a"*32), dict(session="other"), dict(evidence_hash="short"),
                    dict(verified_stopped=1), dict(task=self.task), dict(operation="recover"), dict(extra="x"*4096)):
            refused = invoke(dict(proof, **bad))
            self.assertNotEqual(refused.returncode, 0)
            self.assertFalse(refused.stdout)
            self.assertEqual(update_hold(self.config), "unresolved_tasks")
            self.assertEqual(self.core.resources("owner"), before)
        done = invoke(proof)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["state"], "cancelled")
        self.assertFalse(self.core.resources("owner"))
        self.assertIsNone(update_hold(self.config))
        self.assertNotEqual(invoke(proof).returncode, 0)
        self.assertEqual(self.core.attempt_record("owner", self.task, ticket.attempt)["stop_digest"],
                         proof["evidence_hash"])
        self.assert_single()

    def test_unified_cancel_does_not_initialize_or_touch_legacy_queue(self):
        config = initialize(self.root / "other")
        with self.assertRaises(CalledProcessError):
            cli(config, "cancel", self.task, "--unified")
        self.assertFalse(list(config.parent.rglob("*.sqlite3")))
        queue = JobQueue(config)
        before = queue.jobs()
        with self.assertRaises(CalledProcessError):
            cli(config, "cancel", self.task, "--unified")
        self.assertEqual(queue.jobs(), before)
        self.assertFalse(list(config.parent.rglob("tasks.sqlite3")))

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
        from contextlib import ExitStack
        from threading import Thread
        from cognitive_os import ship
        self.server_scope = self.enterContext(ExitStack())
        self.http, url, control, _ = self.server_scope.enter_context(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.assertIsNone(control)
        self.origin, self.key = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.server_scope.callback(thread.join)
        self.server_scope.callback(self.http.shutdown)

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

    def test_concurrent_cli_and_http_during_real_cpu_then_cold_reopen(self):
        import time
        from cognitive_os import instance_archive, ship_update
        from cognitive_os.task_core import local, Request
        until = int(time.time()) + 300
        values = [84, 37]
        spec = Request("work", local.CAPABILITY, "stock", digest(local.encode(values)), until)
        task = self.core.submit("owner", "stock-count", spec)
        self.core.authorize("owner", task, local.NODE, local.pin(), until)
        folder = self.config.parent / "outputs"
        folder.mkdir()

        def same_state(state):
            gate = Barrier(2, timeout=10)

            def read(source):
                gate.wait()
                if source == "cli":
                    return json.loads(cli(self.config, "jobs"))
                status, data = self.post("snapshot", {})
                self.assertEqual(status, 200)
                return data["tasks"]

            with ThreadPoolExecutor(2) as pool:
                a, b = pool.map(read, ("cli", "http"))
            self.assertEqual(a, b)
            record, = [row for row in a if row["id"] == task]
            self.assertEqual(record["state"], state)
            self.assert_single()
            return record["current_attempt"]

        def save(ref, value):
            self.assertEqual(same_state("running"), ref)
            self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")
            self.assertIsNone(local.execute(self.core, task, values, self.fail))
            with (folder / ref).open("xb") as stream:
                stream.write(value)

        self.assertIsNone(same_state("queued"))
        self.assertEqual(local.execute(self.core, task, values, save), digest(b"47"))
        attempt = same_state("review")
        actual = (folder / attempt).read_bytes()
        self.assertEqual(actual, b"47")
        self.core.review("owner", task, attempt, actual, criteria_ref="count",
                         evidence_hash=digest(b"checked independently"), accept=True)
        self.assertEqual(same_state("accepted"), attempt)
        self.assertIsNone(ship_update.update_hold(self.config))
        self.server_scope.close()
        anchor = instance_archive.build(self.config.parent, self.root / "backup")
        instance_archive.build(self.root / "backup", self.root / "restore", anchor)
        restored = self.root / "restore/data"
        config = restored / "instance.toml"
        self.assertEqual(json.loads(cli(config, "jobs")), json.loads(cli(self.config, "jobs")))
        result = Core(config, "owner").result("owner", task)
        self.assertEqual(result["attempt"], attempt)
        self.assertEqual((restored / "outputs" / result["artifact_ref"]).read_bytes(), b"47")

    def test_queue_owner_api_is_local_exact_and_read_only(self):
        import time
        from cognitive_os.task_core import Request
        req = Request("work", "model.install.v1", "manifest", digest(b"checked"), int(time.time()) + 300)
        task = self.core.submit("owner", "install", req)
        args = {"operation": "personalModelQueueStatus"}
        self.assertEqual(self.post("remoteOwner", args, key="wrong")[0], 403)
        self.assertEqual(self.post("remoteOwner", {**args, "role": "personal"})[0], 400)
        self.assertEqual(self.post("remoteOwner", {"operation": "personalModelEnqueue"})[0], 400)
        status, data = self.post("remoteOwner", args)
        self.assertEqual(status, 200)
        item, = data["items"]
        self.assertEqual((item["id"], item["state"]), (task, "waiting_authorization"))
        self.assertTrue(data["read_only"])
        self.assert_single()


class Installation(Instance):
    def setUp(self):
        super().setUp()
        from cognitive_os.task_core import Request
        from cognitive_os import ship
        import time
        self.until = int(time.time()) + 300
        self.pin = digest(b"manifest")
        self.tasks = []
        for i in range(5):
            spec = Request("work", "model.install.v1", "model" + str(i), digest(b"input"), self.until)
            task = self.core.submit("owner", "install" + str(i), spec)
            self.core.authorize("owner", task, "installer", self.pin, self.until)
            self.tasks.append(task)
        http, _, _, _ = self.enterContext(ship.workspaces(self.config.parent, self.root, remote_port=0))
        self.owner = http.remote_access

    def items(self):
        return self.owner.owner("personalModelQueueStatus")["items"]

    def start(self):
        ticket = self.core.claim(self.tasks[0], "installer", self.pin)
        self.assertTrue(self.core.dispatch(ticket, "installer", self.pin, b"input", "pull"))
        return ticket

    def test_five_intents_same_ids_no_legacy_queue(self):
        from cognitive_os.remote_access import RemoteAccess
        self.assertEqual([item["id"] for item in self.items()], self.tasks)
        self.assertEqual([item["state"] for item in self.items()], ["queued"] * 5)
        for operation in ("personalModelEnqueue", "personalModelQueueResume",
                          "personalModelQueueRetryClean", "personalModelQueueCancel"):
            with self.assertRaises(MixedAuthority):
                self.owner.owner(operation, confirmed=True)
        with self.assertRaises(MixedAuthority):
            RemoteAccess(self.config, self.owner.app)
        self.assert_single()

    def test_real_observer_no_inferred_progress_or_resume(self):
        from cognitive_os.task_core.installation import reporter
        from cognitive_os import studio_install
        ticket = self.start()
        report = reporter(self.core, ticket)
        with studio_install.reporting(report):
            studio_install.report("downloading", 20, 100)
            self.assertEqual(self.items()[0]["progress"]["completed"], 20)
            studio_install.report("engine_verifying")
            self.assertIsNone(self.items()[0]["progress"]["total"])
            studio_install.report("verifying", 50, 100)
        self.assertEqual(self.owner.app.snapshot()["tasks"][1]["installation"], self.items()[0])
        self.core.lost(ticket)
        self.assertTrue(self.items()[0]["needs_review"])
        self.assertEqual(self.items()[0]["phase"], "unknown")
        self.assertIsNone(self.core.claim(self.tasks[1], "installer", self.pin))
        with self.assertRaises(PermissionError):
            report("downloading", 100, 100)
        self.assert_single()

    def test_bound_progress_does_not_substitute_for_review(self):
        from dataclasses import replace
        from cognitive_os.task_core.installation import reporter
        ticket = self.start()
        with self.assertRaises(PermissionError):
            reporter(self.core, replace(ticket, secret="other"))("verifying", 1, 5)
        for args in (("downloading", 6, 5), ("private", None, None), ("verifying", True, 5)):
            with self.assertRaises(ValueError):
                reporter(self.core, ticket)(*args)
        reporter(self.core, ticket)("download_complete", 100, 100)
        self.assertEqual(self.items()[0]["state"], "running")
        self.core.completed(ticket, "installer", self.pin, "pull", "receipt", b"checked")
        self.assertEqual(self.items()[0]["state"], "review")
        self.assertEqual(self.core.result("owner", self.tasks[0])["digest"], digest(b"checked"))
        self.assert_single()


class Archive(Instance):
    def validate(self):
        from cognitive_os import instance_archive
        source = self.config.parent
        instance_archive.validate(source, instance_archive.inventory(source))

    def running(self):
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.core.dispatch(ticket, "fixture", pin, b"in", "session")
        return ticket

    def test_admission_history_must_match_task_and_every_grant_revision(self):
        from cognitive_os import instance_archive
        for index, sql in enumerate((
                "DELETE FROM events WHERE kind='submitted'",
                "UPDATE events SET receipt_ref='other' WHERE kind='submitted'",
                "UPDATE events SET receipt_ref='2' WHERE kind='authorized'",
                "UPDATE events SET kind='other' WHERE kind='admitted'",
                "UPDATE events SET seq=100 WHERE kind='authorized' AND receipt_ref='2'",
                "UPDATE grants SET valid_until=0 WHERE revision=1")):
            with self.subTest(sql=sql):
                config, core, task = fixture(self.root / f"case{index}", "gpu.text.v1")
                with core._transaction() as db:
                    until = db.execute("SELECT valid_until FROM grants").fetchone()[0]
                core.authorize("owner", task, "fixture", digest(b"fixture"), until)
                self.assertIsNotNone(core.claim(task, "fixture", digest(b"fixture")))
                instance_archive.validate(config.parent, instance_archive.inventory(config.parent))
                with core._transaction() as db:
                    db.execute(sql)
                destination = self.root / f"copy{index}"
                with self.assertRaises(ValueError):
                    instance_archive.build(config.parent, destination)
                self.assertFalse(destination.exists())

    def test_unknown_survives_cold_restore(self):
        from cognitive_os import instance_archive
        ticket = self.running()
        self.core.lost(ticket)
        original = self.core.path.read_bytes()
        anchor = instance_archive.build(self.config.parent, self.root / "copy")
        from tests.probe_v4_cold_replay import rehearse
        report = rehearse(self.root / "copy", anchor)
        self.assertFalse(report["activated"])
        execution = report["counts"]["execution"]
        self.assertTrue(execution["needs_stop_verification"])
        self.assertEqual((execution["attempts"], execution["unresolved_attempts"]), (1, 1))
        self.assertEqual(execution["held_leases"], len(self.core.resources("owner")))
        self.assertEqual(sum(execution["stops"].values()), 0)
        self.assertNotIn(ticket.attempt, str(report))
        instance_archive.build(self.root / "copy", self.root / "restore", anchor)
        restored = Core(self.root / "restore/data/instance.toml", "owner")
        self.assertEqual(restored.resources("owner"), self.core.resources("owner"))
        self.assertEqual(restored.status("owner", self.task)["state"], "unknown")
        self.assertEqual(self.core.path.read_bytes(), original)

    def test_owner_verified_stop_is_counted_only_in_the_later_rescue_copy(self):
        from cognitive_os import instance_archive
        from tests.probe_v4_cold_replay import rehearse
        ticket = self.running()
        self.core.cancel("owner", self.task)
        package = self.root / "cancelling"
        anchor = instance_archive.build(self.config.parent, package)
        self.core.confirm_stopped("owner", self.task, ticket.attempt, session="session",
                                  evidence_hash=digest(b"checked"), verified_stopped=True)
        later = self.root / "stopped"
        second = instance_archive.build(self.config.parent, later)
        for root, key, pending in ((later, second, False), (package, anchor, True)):
            report = rehearse(root, key)["counts"]["execution"]
            self.assertIs(report["needs_stop_verification"], pending)
            self.assertEqual(report["stops"]["owner_verified_stop"], int(not pending))
            self.assertEqual(report["unresolved_attempts"], int(pending))
            self.assertEqual(report["held_leases"] > 0, pending)

    def test_interruption_and_cancellation_need_their_ordered_attempt_events(self):
        ticket = self.running()
        self.core.lost(ticket)
        self.validate()
        self.core.cancel("owner", self.task)
        self.validate()
        self.core.confirm_stopped("owner", self.task, ticket.attempt, session="session",
                                  evidence_hash=digest(b"checked"), verified_stopped=True)
        self.validate()
        for kind in ("running", "revoked", "cancel_requested", "cancelled"):
            with self.subTest(kind=kind):
                with self.core._transaction() as db:
                    db.execute("UPDATE events SET kind='misplaced' WHERE kind=?", (kind,))
                with self.assertRaises(ValueError):
                    self.validate()
                with self.core._transaction() as db:
                    db.execute("UPDATE events SET kind=? WHERE kind='misplaced'", (kind,))

    def test_direct_cancel_does_not_require_intermediate_unknown(self):
        ticket = self.running()
        self.core.cancel("owner", self.task)
        self.validate()
        self.core.confirm_stopped("owner", self.task, ticket.attempt, session="session",
                                  evidence_hash=digest(b"checked"), verified_stopped=True)
        self.validate()

    def test_rejected_attempt_review_before_result_cannot_be_restored(self):
        ticket = self.running()
        self.core.completed(ticket, "fixture", digest(b"fixture"), "session", "answer", b"output")
        self.core.review("owner", self.task, ticket.attempt, b"output", criteria_ref="review",
                         evidence_hash=digest(b"checked"), accept=False)
        self.validate()
        self.core.cancel("owner", self.task)
        self.validate()
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=100 WHERE kind='driver_completed'")
        with self.assertRaises(ValueError):
            self.validate()

    def test_partial_lease_set_fails_preflight(self):
        self.running()
        with self.core._transaction() as db:
            db.execute("DELETE FROM leases WHERE resource='gpu:0'")
        with self.assertRaises(ValueError):
            self.validate()

    def test_stop_must_match_event_after_release(self):
        ticket = self.running()
        self.core.lost(ticket)
        self.core.confirm_stopped("owner", self.task, ticket.attempt, session="session",
                                  evidence_hash=digest(b"checked"), verified_stopped=True)
        self.validate()
        with self.core._transaction() as db:
            db.execute("UPDATE stops SET evidence_hash=?", (digest(b"unrelated"),))
        with self.assertRaises(ValueError):
            self.validate()

    def test_missing_index_or_unknown_version_not_upgraded(self):
        for i, sql in enumerate(("PRAGMA user_version=999", "DROP INDEX one_holder")):
            config, core, _ = fixture(self.root / str(i), "cpu.digest.v1")
            with core._transaction() as db:
                db.execute(sql)
            from cognitive_os import instance_archive
            destination = self.root / ("copy" + str(i))
            with self.assertRaises(ValueError):
                instance_archive.build(config.parent, destination)
            self.assertFalse(destination.exists())

    def test_accepted_requires_bound_independent_review(self):
        ticket = self.running()
        self.core.completed(ticket, "fixture", digest(b"fixture"), "session", "out", b"result")
        self.validate()
        self.core.review("owner", self.task, ticket.attempt, b"result", criteria_ref="check",
                         evidence_hash=digest(b"proof"), accept=True)
        self.validate()
        with self.core._transaction() as db:
            db.execute("DELETE FROM reviews")
        with self.assertRaises(ValueError):
            self.validate()

    def test_mixed_archives_are_not_promoted(self):
        self.core.path.with_name("jobs.sqlite3").touch()
        with self.assertRaises(MixedAuthority):
            self.validate()


class UpdateHold(Instance):
    def hold(self):
        from cognitive_os.ship_update import update_hold
        return update_hold(self.config)

    def test_reopen_unknown_and_cancel_hold_until_exact_owner_stop(self):
        from cognitive_os.ship_update import unresolved
        self.assertIsNone(self.hold())
        self.assertTrue(unresolved(self.config, control_gpu_only=True))
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.assertEqual(self.hold(), "unresolved_tasks")
        self.core.dispatch(ticket, "fixture", pin, b"in", "session")
        self.assertEqual(self.hold(), "unresolved_tasks")
        self.core.lost(ticket)
        reopened = Core(self.config, "owner")
        self.assertEqual(self.hold(), "unresolved_tasks")
        reopened.cancel("owner", self.task)
        self.assertEqual(self.hold(), "unresolved_tasks")
        reopened.confirm_stopped("owner", self.task, ticket.attempt, session="session",
                                 evidence_hash=digest(b"checked"), verified_stopped=True)
        self.assertIsNone(self.hold())
        with reopened._transaction() as db:
            db.execute("DELETE FROM stops")
        self.assertEqual(self.hold(), "state_unavailable")
        self.assert_single()

    def test_mixed_authority_and_unsupported_version_are_unavailable(self):
        with self.core._transaction() as db:
            db.execute("PRAGMA user_version=999")
        self.assertEqual(self.hold(), "state_unavailable")
        self.core.path.with_name("studio.sqlite3").touch()
        self.assertEqual(self.hold(), "state_unavailable")

    def test_task_projection_cannot_hide_live_attempt_or_lease(self):
        self.core.claim(self.task, "fixture", digest(b"fixture"))
        with self.core._transaction() as db:
            db.execute("UPDATE tasks SET state='failed'")
        self.assertEqual(self.hold(), "unresolved_tasks")
        with self.core._transaction() as db:
            db.execute("UPDATE leases SET released=1")
        self.assertEqual(self.hold(), "unresolved_tasks")

    def test_release_timestamp_and_lease_set_must_match_stop(self):
        ticket = self.core.claim(self.task, "fixture", digest(b"fixture"))
        self.core.cancel("owner", self.task)
        self.assertIsNone(self.hold())
        for sql in ("UPDATE leases SET released=1", "UPDATE leases SET generation=0",
                    "UPDATE stops SET source='driver_completed'",
                    "DELETE FROM leases WHERE resource='gpu:0'", "DELETE FROM leases"):
            with self.subTest(sql=sql):
                with self.core._transaction() as db:
                    db.execute("SAVEPOINT damage")
                    db.execute(sql)
                    from cognitive_os.task_core import inspection
                    with self.assertRaises(ValueError):
                        inspection.unresolved_snapshot(self.core.path, db)
                    db.execute("ROLLBACK TO damage")
        with self.core._transaction() as db:
            db.execute("UPDATE leases SET released=1 WHERE attempt=?", (ticket.attempt,))
        self.assertEqual(self.hold(), "state_unavailable")

    def test_impossible_lease_clock_blocks_upgrade_archive_and_handoff(self):
        from cognitive_os.task_core import archive, handoff, inspection
        ticket = self.core.claim(self.task, "fixture", digest(b"fixture"))
        self.core.cancel("owner", self.task)
        with self.core._transaction() as db:
            started, ended = db.execute("SELECT started,ended FROM attempts").fetchone()
        for value in (started, ended, started-1, ended+1, "unknown"):
            with self.subTest(heartbeat=value):
                with self.core._transaction() as db:
                    db.execute("UPDATE leases SET heartbeat=? WHERE attempt=?", (value, ticket.attempt))
                valid = value in (started, ended)
                self.assert_metadata_only(None if valid else "state_unavailable")
                self.assertEqual(inspection.unresolved(self.core.path), not valid)
                with inspection.readonly(self.core.path) as db:
                    if valid:
                        archive.validate(db, self.core.path)
                        handoff.build_package(self.core.path, revision_ref="b"*40)
                    else:
                        with self.assertRaises(ValueError):
                            archive.validate(db, self.core.path)
                        with self.assertRaises(ValueError):
                            handoff.build_package(self.core.path, revision_ref="b"*40)

    def test_failure_reason_matches_stop_metadata_without_reading_session_or_receipts(self):
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.assertFalse(self.core.dispatch(ticket, "fixture", pin, b"wrong", "session"))
        self.assert_metadata_only()
        for reason in (None, "owner_verified_stop"):
            with self.subTest(reason=reason):
                with self.core._transaction() as db:
                    db.execute("UPDATE attempts SET error=?", (reason,))
                self.assert_metadata_only("state_unavailable")

    def test_cancelled_attempt_cannot_carry_a_failure_reason(self):
        self.core.claim(self.task, "fixture", digest(b"fixture"))
        self.core.cancel("owner", self.task)
        self.assert_metadata_only()
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET error='not_sent'")
        self.assert_metadata_only("state_unavailable")

    def test_input_only_clearance_interruptions_hold_updates_without_payload_reads(self):
        from cognitive_os.task_core import document_domain as docs
        from unittest.mock import patch
        import time
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        until = int(time.time()) + 600
        info = docs.submit(self.core, "d"*32, kind="csv", content_bytes=b'a,b\n"broken',
                           deadline=until, source_label="bad", retention="temporary_study")
        docs.authorize(self.core, info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                       until=until, confirmed=True)
        refused = docs.execute(self.core, info["task"])
        self.assertTrue(refused["parser_rejected"])
        args = {k: refused[k] for k in ("task", "attempt", "input_hash", "refused_digest")}
        def clear():
            return docs.clear_refused(self.core, **args, confirmed=True)
        with patch.object(docs, "event", side_effect=OSError), self.assertRaises(OSError):
            clear()
        self.assert_metadata_only("unresolved_tasks")
        source = docs._obj_path(self.core.path, "inputs", args["input_hash"])
        self.assertTrue(source.exists())
        with patch.object(Path, "unlink", side_effect=OSError), self.assertRaises(OSError):
            clear()
        self.assert_metadata_only("unresolved_tasks")
        self.assertTrue(source.exists())
        unlink = Path.unlink
        def stop(path):
            if path.parent.name == "clearance-holds":
                raise OSError("interrupted after original removed")
            unlink(path)
        with patch.object(Path, "unlink", stop), self.assertRaises(OSError):
            clear()
        self.assertFalse(source.exists())
        self.assert_metadata_only("unresolved_tasks")
        self.assertTrue(clear()["originals_cleared"])
        self.assertTrue(clear()["originals_cleared"])
        self.assert_metadata_only()

    def test_update_after_parser_rejection_still_reads_only_metadata(self):
        from cognitive_os.task_core import document_domain as docs
        import time
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        until = int(time.time()) + 600
        info = docs.submit(self.core, "c"*32, kind="csv", content_bytes=b'a,b\n"broken',
                           deadline=until, source_label="bad")
        docs.authorize(self.core, info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                       until=until, confirmed=True)
        self.assertTrue(docs.execute(self.core, info["task"])["parser_rejected"])
        self.assert_metadata_only()
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET error=NULL")
        self.assertEqual(self.hold(), "state_unavailable")
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET error='parser_rejected'")
            db.execute("UPDATE stops SET evidence_hash=?", ("0"*64,))
        self.assertEqual(self.hold(), "state_unavailable")

    def test_no_engine_payload_access_or_writes(self):
        self.assert_metadata_only()

    def assert_metadata_only(self, expected=None):
        import sqlite3
        from unittest.mock import patch
        connect = sqlite3.connect
        blocked = []

        def guard(operation, table, column, *rest):
            if operation == sqlite3.SQLITE_READ and (
                    table in ("events", "artifacts", "workflows", "grants", "reviews")
                    or column in ("spec", "input_hash", "session_ref", "worker_hash", "node", "pin")):
                blocked.append((table, column))
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        def observe(target, *args, **kwargs):
            db = connect(target, *args, **kwargs)
            if target != ":memory:":
                db.set_authorizer(guard)
            return db

        original = self.core.path.read_bytes()
        with patch.object(sqlite3, "connect", side_effect=observe):
            self.assertEqual(self.hold(), expected)
        self.assertFalse(blocked)
        self.assertEqual(self.core.path.read_bytes(), original)
        self.assert_single()


class EvidenceDamage(Instance):
    def test_existing_client_rechecks_exclusive_index_before_claim(self):
        with self.core._transaction() as db:
            db.execute("DROP INDEX one_holder")
        with self.assertRaises(ValueError):
            self.core.claim(self.task, "fixture", digest(b"fixture"))
        with self.assertRaises(ValueError):
            Core(self.config, "owner")

    def test_owner_change_stops_existing_client(self):
        with self.core._transaction() as db:
            db.execute("UPDATE authority SET owner='other'")
        with self.assertRaises(PermissionError):
            self.core.cancel("owner", self.task)

    def test_no_unreviewed_acceptance_for_cli_or_dependent_task(self):
        import time
        from cognitive_os.task_core import Request
        pin = digest(b"fixture")
        ticket = self.core.claim(self.task, "fixture", pin)
        self.core.dispatch(ticket, "fixture", pin, b"in", "session")
        self.core.completed(ticket, "fixture", pin, "session", "out", b"result")
        self.core.review("owner", self.task, ticket.attempt, b"result", criteria_ref="check",
                         evidence_hash=digest(b"proof"), accept=True)
        spec = Request("work", "cpu.digest.v1", "ref", digest(b"in"), int(time.time()) + 600,
                       dependencies=(self.task,))
        child = self.core.submit("owner", "child", spec)
        self.core.authorize("owner", child, "fixture", pin, spec.deadline)
        with self.core._transaction() as db:
            db.execute("DELETE FROM reviews")
        with self.assertRaises(CalledProcessError):
            cli(self.config, "jobs")
        with self.assertRaises(ValueError):
            self.core.result("owner", self.task)
        with self.assertRaises(ValueError):
            self.core.claim(child, "fixture", pin)
        self.assertFalse(self.core.resources("owner"))


class LegacyReopen(unittest.TestCase):
    def test_retained_handles_cannot_recreate_legacy_ledgers_after_directory_switch(self):
        from cognitive_os.remote_access import RemoteAccess
        from cognitive_os.studio import Studio
        root = Path(self.enterContext(TemporaryDirectory()))
        config = initialize(root / "测试 #1")
        queue = JobQueue(config)
        studio = Studio(config)
        from cognitive_os.model_assets import Assets
        studio.assets = Assets(studio.path.parent, studio)
        remote = RemoteAccess(config, studio, port=0)
        self.assertIsNone(remote.http)
        self.assertEqual(queue.jobs(), [])
        self.assertFalse(studio.gpu_busy())
        self.assertFalse(remote.config()[0])
        state = queue.database.parent
        state.rename(root / "preserved")
        core = Core(config, "owner")
        before = core.path.read_bytes()
        for operation in (queue.jobs, studio.gpu_busy, remote.config):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(MixedAuthority):
                    operation()
        self.assertEqual(core.path.read_bytes(), before)
        for name in ("jobs.sqlite3", "studio.sqlite3", "remote-access.sqlite3"):
            self.assertFalse((state / name).exists())
            self.assertTrue((root / "preserved" / name).is_file())


class UnifiedReviewHistory(Instance):
    def test_review_history_agrees_across_cli_studio_and_archive_after_regrant(self):
        import time
        from cognitive_os import instance_archive
        from cognitive_os.task_core import Request
        from cognitive_os.task_core.workspace import CoreWorkspace

        until = int(time.time()) + 600
        task = self.core.submit("owner", "two", Request("work", "gpu.text.v1", "private",
                                digest(b"private"), until, max_attempts=2))
        pin = digest(b"worker")
        def history():
            return json.loads(cli(self.config, "task-review", task, "--unified"))
        self.assertEqual(history()["decisions"], [])
        for i, accept in enumerate((False, True)):
            self.core.authorize("owner", task, "worker", pin, until)
            ticket = self.core.claim(task, "worker", pin)
            self.core.dispatch(ticket, "worker", pin, b"private", "fixture_session")
            self.core.completed(ticket, "worker", pin, "fixture_session", ticket.attempt, b"sample")
            self.assertEqual(len(history()["decisions"]), i)
            self.core.review("owner", task, ticket.attempt, b"sample", criteria_ref="independent",
                             evidence_hash=digest(str(i).encode()), accept=accept)
        before = self.core.path.read_bytes()
        result = history()
        self.assertEqual([r["verdict"] for r in result["decisions"]], ["failed", "accepted"])
        self.assertEqual([r["revision"] for r in result["decisions"]], [1, 2])
        self.assertNotIn("private", str(result))
        self.assertNotIn("fixture_session", str(result))
        app = CoreWorkspace(self.core.path)
        self.assertEqual(app.local_request("taskControl", dict(operation="review_history", task=task)), result)
        with self.assertRaises(CalledProcessError):
            cli(self.config, "task-review", task, "missing.json", "--unified")
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assert_single()
        instance_archive.build(self.config.parent, self.root / "valid")
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET verdict='accepted' WHERE verdict='failed'")
        with self.assertRaises(CalledProcessError):
            history()
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "wrong")

    def test_unified_review_never_creates_a_legacy_or_missing_authority(self):
        config = initialize(self.root / "fresh")
        with self.assertRaises(CalledProcessError):
            cli(config, "task-review", self.task, "--unified")
        self.assertFalse(list(config.parent.rglob("*.sqlite3")))
