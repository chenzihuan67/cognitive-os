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
