import json
import subprocess
import sys
import unittest

from tests.v4_lab import base_revision, prepare
from tests.v4_local_model import parse, run


@unittest.skipUnless(sys.platform == "linux", "isolated Linux lab")
class LocalInventory(unittest.TestCase):
    def setUp(self):
        from tests.test_a3_ollama_bridge import A3OllamaBridgeTests
        f = self.fake = A3OllamaBridgeTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.lab = f.root / "empty"
        prepare(self.lab, create=True, revision=base_revision())
        self.common = ["--lab", str(self.lab), "--model", f.model, "--manifest", f.digest]
        self.port = ["--port", str(f.bridge.port)]
        self.register = ["register", "--request", "sample", "--deadline", str(f.until)]
        self.first = self.call(*self.register)
        self.task = ["--task", self.first["task"]]
        self.observe = ["observe", *self.task, *self.port, "--until", str(f.until),
                        "--fingerprint", self.first["fingerprint"], "--revision", "0"]

    def call(self, *args):
        return run(parse([*self.common, *args]))

    def test_cold_roundtrip_and_stale_review(self):
        def cli(*args):
            return json.loads(subprocess.check_output([sys.executable, "-B", "-m", "tests.v4_local_model",
                                                       *self.common, *args], text=True, timeout=20))
        self.assertEqual(cli(*self.register), self.first)
        self.assertFalse(self.fake.state.requests)
        data = cli(*self.observe)
        self.assertEqual(data["state"], "review")
        self.assertEqual(data, cli("status", *self.task))
        review = [*self.task, *self.port, "--attempt", data["attempt"], "--receipt"]
        with self.assertRaises(PermissionError):
            self.call("accept", *review, "0"*64)
        self.assertEqual(self.fake.state.requests, ["/api/tags"]*2)
        accepted = cli("accept", *review, data["receipt"])
        self.assertEqual(accepted["state"], "accepted")
        self.assertEqual(accepted, cli("status", *self.task))
        self.assertEqual(self.fake.state.requests, ["/api/tags"]*3)

    def test_retry_missing_tag_and_offline_rejection(self):
        from cognitive_os.ollama_adapter import UnconfirmedVersion
        self.fake.state.inventory = {}
        with self.assertRaises(UnconfirmedVersion):
            self.call(*self.observe)
        self.assertEqual(self.call("status", *self.task)["revision"], 1)
        with self.assertRaises(PermissionError):
            self.call(*self.observe)
        self.fake.state.inventory[self.fake.model] = self.fake.digest
        data = self.call(*self.observe[:-1], "1")
        result = self.call("reject", *self.task, "--attempt", data["attempt"], "--receipt", data["receipt"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(self.fake.state.requests, ["/api/tags"]*3)

    def test_mismatch_before_network(self):
        for index, value in ((-3, "a"*64), (-1, "1"), (4, "0")):
            modified = self.observe.copy()
            modified[index] = value
            with self.assertRaises((PermissionError, ValueError)):
                self.call(*modified)
        self.assertEqual(self.first, self.call("status", *self.task))
        for tag in ("other:1", "other:cloud", "untagged"):
            self.common[3] = tag
            with self.assertRaises((PermissionError, ValueError)):
                self.call(*self.observe)
        self.common[3] = self.fake.model
        (self.lab / "V4-LAB").write_bytes(b"other")
        with self.assertRaises(ValueError):
            self.call(*self.observe)
        self.assertFalse(self.fake.state.requests)
