"""Cross-process and loopback owner commands, only on disposable fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import time
import unittest

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu
from init_instance import initialize


class OwnerFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "fixture")
        self.core = Core(self.config, cpu.OWNER)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.until = int(time.time()) + 600
        self.submit = dict(operation="submit", request="1"*32, deadline=self.until, values=[84, 37])
        self.start()

    def start(self):
        self.scope = self.enterContext(ExitStack())
        self.http, url, _, _ = self.scope.enter_context(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.origin, self.key = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.scope.callback(thread.join)
        self.scope.callback(self.http.shutdown)

    def cli(self, args, ok=True):
        result = subprocess.run([sys.executable, "-B", "-m", "cognitive_os.cli", "cpu-task", str(self.config)],
                                text=True, capture_output=True, input=json.dumps(args), timeout=15)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        if ok:
            return json.loads(result.stdout)

    def web(self, args, expected=200, key=None, action="cpuTask"):
        with closing(HTTPConnection(*self.http.server_address, timeout=5)) as conn:
            conn.request("POST", "/api", json.dumps(dict(action=action, args=args)),
                         {"X-Session": key or self.key, "Origin": self.origin, "Content-Type": "application/json"})
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, expected, data)
            return data

    @staticmethod
    def race(*calls):
        gate = Barrier(len(calls), timeout=10)

        def run(call):
            gate.wait()
            return call()

        with ThreadPoolExecutor(len(calls)) as pool:
            return list(pool.map(run, calls))

    def approval(self, info):
        return dict(operation="authorize", task=info["task"], fingerprint=info["fingerprint"],
                    pin=info["pin"], until=self.until, confirmed=True)


class Submission(OwnerFixture):
    def test_disconnected_after_commit_returns_same_task_on_explicit_retry(self):
        from http.client import IncompleteRead, RemoteDisconnected
        from unittest.mock import patch

        handler = self.http.RequestHandlerClass
        headers = handler.end_headers
        for i, fault in enumerate((BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            args = dict(self.submit, request=f"{i:032x}")

            def interrupt(request):
                if fault is ConnectionResetError:
                    raise fault()
                headers(request)

                def disconnected(_):
                    raise fault()

                request.wfile.write = disconnected

            with patch.object(handler, "end_headers", interrupt), patch.object(self.http, "handle_error") as error:
                with self.assertRaises((IncompleteRead, RemoteDisconnected)):
                    self.web(args)
                error.assert_not_called()
            rows = self.web({}, action="snapshot")["tasks"]
            self.assertEqual(len(rows), i+1)
            check = self.web(dict(args, operation="lookup_request"))
            self.assertEqual(check["task"], rows[-1]["id"])
            self.assertTrue(check["read_only"])
            retry = self.web(args)
            self.assertEqual(len(self.web({}, action="snapshot")["tasks"]), i+1)
            self.assertEqual([event[2] for event in self.core.events(cpu.OWNER, retry["task"])], ["submitted"])
            self.assertFalse(self.core.resources(cpu.OWNER))

    def test_same_request_both_origins_restart_exact_approval(self):
        a, b = self.race(lambda: self.cli(self.submit), lambda: self.web(self.submit))
        self.assertEqual(a, b)
        self.assertEqual(a["state"], "waiting_authorization")
        self.assertFalse(self.core.resources(cpu.OWNER))
        self.web({**self.submit, "values": [84, 38]}, 400)
        stale = self.key
        self.scope.close()
        self.start()
        self.web(self.approval(a), 403, key=stale)
        self.assertEqual(self.web(self.approval(b))["state"], "queued")
        self.cli(self.approval(a), ok=False)
        self.assertEqual(self.cli(self.submit)["revision"], 1)
        self.assertEqual([e[2] for e in self.core.events(cpu.OWNER, a["task"])], ["submitted", "authorized"])

    def test_untrusted_fields_and_roles_never_accepted(self):
        from cognitive_os.studio_server import dispatch
        for change in (dict(role="owner"), dict(argv=["echo"]), dict(path="/etc"),
                       dict(url="https://example.invalid"), dict(values=[True, 3]),
                       dict(capability="gpu.text.v1"), dict(values=[1, 2, 3])):
            self.web({**self.submit, **change}, 400)
        self.cli({**self.submit, "actor": "owner"}, ok=False)
        with self.assertRaises(ValueError):
            dispatch(self.http.remote_access.app, "cpuTask", self.submit, request_role="test")
        self.assertEqual(self.web({}, action="snapshot")["tasks"], [])

    def test_expired_changed_or_unconfirmed_grants_and_cancellation(self):
        self.web({**self.submit, "deadline": int(time.time()) - 1}, 400)
        info = self.web(self.submit)
        for patch in (dict(confirmed=1), dict(pin="0"*64), dict(fingerprint="0"*64),
                      dict(until=self.until+1), dict(until=1)):
            self.web({**self.approval(info), **patch}, 400)
        cancel = dict(operation="cancel", task=info["task"], confirmed=True)
        self.assertEqual(self.cli(cancel)["state"], "cancelled")
        self.web(self.approval(info), 400)
        self.assertFalse(self.core.resources(cpu.OWNER))

    def test_unregistered_or_other_owner_denied(self):
        for owner in ("owner", "test"):
            core = Core(initialize(self.root / owner), owner)
            if owner == "test":
                core.workflow(owner, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
            with self.assertRaises(PermissionError):
                cpu.command(core.path, self.submit)


class Execution(OwnerFixture):
    def ready(self, until=None):
        info = self.web(self.submit)
        grant = self.approval(info)
        if until is not None:
            grant["until"] = until
        queued = self.cli(grant)
        return dict(operation="execute", task=info["task"], revision=queued["revision"],
                    fingerprint=queued["fingerprint"])

    @staticmethod
    def review(info):
        return dict(operation="review", task=info["task"], attempt=info["attempt"],
                    artifact_digest=info["artifact_digest"], expected=47, accept=True, confirmed=True)

    def test_simultaneous_execution_and_reopen_then_independent_review(self):
        execute = self.ready()
        cli, web = self.race(lambda: self.cli(execute), lambda: self.web(execute))
        self.assertEqual(sum(r["executed"] for r in (cli, web)), 1)
        task = execute["task"]
        inspect = dict(operation="inspect", task=task)
        self.scope.close()
        self.start()
        pending = self.web(inspect)
        self.assertEqual((pending["state"], pending["result"]), ("review", 47))
        self.assertFalse(self.web(execute)["executed"])
        for patch in (dict(expected=48), dict(attempt="other"), dict(artifact_digest="f"*64),
                      dict(confirmed=1), dict(role="owner")):
            self.web({**self.review(pending), **patch}, 400)
        actual = self.cli(self.review(pending))
        self.assertEqual(actual, self.web(inspect))
        self.assertEqual((actual["state"], actual["result"]), ("accepted", 47))
        self.web(self.review(pending), 400)
        self.assertEqual([e[2] for e in self.core.events("owner", task)], [
            "submitted", "authorized", "admitted", "running", "driver_completed", "review", "accepted"])
        with self.core._transaction(False) as db:
            for table in ("tasks", "attempts", "artifacts", "reviews"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1)
        self.assertFalse(self.core.resources("owner"))

    def test_reverse_origins_and_rejected_result(self):
        info = self.cli(self.submit)
        self.web(self.approval(info))
        pending = self.cli(dict(operation="execute", task=info["task"], revision=1,
                                fingerprint=info["fingerprint"]))
        rejected = self.web({**self.review(pending), "accept": False})
        self.assertEqual(rejected["state"], "failed")
        self.assertNotIn("result", rejected)
        self.cli(self.approval(info), ok=False)

    def test_renewal_between_inspection_and_claim_requires_new_execution_request(self):
        from unittest.mock import patch
        from cognitive_os.task_core import local
        execute = self.ready()
        original = Core.claim_dispatch

        def renew(core, task, node, pin, **kwargs):
            self.core.authorize(cpu.OWNER, task, node, pin, self.until)
            return original(core, task, node, pin, **kwargs)

        with patch.object(Core, "claim_dispatch", renew), patch.object(local, "calculate", wraps=local.calculate) as run:
            self.web(execute, 400)
            run.assert_not_called()
        status = self.core.status(cpu.OWNER, execute["task"])
        self.assertEqual((status["revision"], status["state"], status["current_attempt"]), (2, "queued", None))
        self.assertFalse(self.core.resources(cpu.OWNER))
        self.cli(execute, ok=False)
        self.assertEqual(self.cli(dict(execute, revision=2))["result"], 47)

    def test_no_implicit_run_expiry_or_changed_command(self):
        from unittest.mock import patch
        execute = self.ready()
        for patch_args in (dict(argv=[]), dict(revision=True), dict(fingerprint="0"*64)):
            self.web({**execute, **patch_args}, 400)
        with patch("cognitive_os.task_core.time.time", return_value=self.until):
            self.web(execute, 400)
        self.assertFalse(self.core.resources("owner"))
        self.web(dict(operation="cancel", task=execute["task"], confirmed=True))
        self.cli(execute, ok=False)

    def test_revocation_during_execution_preserves_lease_and_discards_late_output(self):
        from threading import Event
        from unittest.mock import patch
        from cognitive_os.task_core import local
        execute = self.ready()
        started, finish = Event(), Event()

        def delayed(*args):
            started.set()
            if not finish.wait(10):
                raise TimeoutError()
            return 47

        with patch.object(local.local, "compute", side_effect=delayed), ThreadPoolExecutor(1) as pool:
            running = pool.submit(self.web, execute, 400)
            try:
                self.assertTrue(started.wait(5))
                result = self.cli(dict(operation="cancel", task=execute["task"], confirmed=True))
                self.assertEqual(result["state"], "cancel_requested")
            finally:
                finish.set()
            running.result()
        self.assertTrue(self.core.resources(cpu.OWNER))
        with self.assertRaises(PermissionError):
            self.core.result(cpu.OWNER, execute["task"])
        self.cli(execute, ok=False)

    def test_changed_output_cannot_pass_and_cancellation_remains_available(self):
        info = self.web(self.ready())
        cpu.object_path(self.core.path, info["attempt"]).write_bytes(b"42")
        self.web(self.review(info), 400)
        result = self.web(dict(operation="cancel", task=info["task"], confirmed=True))
        self.assertEqual(result["state"], "cancelled")

    def test_process_dies_before_output_persistence_no_replay(self):
        execute = self.ready()
        child = """
import os, sys
from cognitive_os import cli
from cognitive_os.task_core import cpu
cpu.store_object = lambda *args: os._exit(73)
sys.exit(cli.main(["cpu-task", sys.argv[1]]))
"""
        process = subprocess.run([sys.executable, "-B", "-c", child, str(self.config)],
                                 input=json.dumps(execute), text=True, timeout=10)
        self.assertEqual(process.returncode, 73)
        task = execute["task"]
        self.scope.close()
        reopened = Core(self.config, cpu.OWNER)
        self.assertEqual(reopened.recover(cpu.OWNER, time.time_ns()), 1)
        info = self.cli(dict(operation="inspect", task=task))
        self.assertEqual(info["state"], "unknown")
        self.start()
        self.web(execute, 400)
        self.assertEqual(len(reopened.resources(cpu.OWNER)), 1)
        attempt = info["attempt"]
        record = reopened.attempt_record(cpu.OWNER, task, attempt)
        self.assertIsNone(record["ended"])
        reopened.confirm_stopped(cpu.OWNER, task, attempt, session=record["session_ref"],
                                 evidence_hash=cpu.digest(b"waited for child exit 73"), verified_stopped=True)
        self.assertFalse(reopened.resources(cpu.OWNER))
        self.cli(execute, ok=False)

    def test_cold_backup_checks_inputs_and_accepted_original(self):
        from cognitive_os import instance_archive
        info = self.cli(self.review(self.web(self.ready())))
        self.scope.close()
        package = self.root / "good"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "restored", anchor)
        for ref in (info["attempt"], cpu.digest(b"[84,37]")):
            target = cpu.object_path(self.core.path, ref)
            original = target.read_bytes()
            target.write_bytes(b"48")
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, self.root / "bad")
            self.assertFalse((self.root / "bad").exists())
            target.write_bytes(original)
