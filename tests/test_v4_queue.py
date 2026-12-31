"""Owner-only isolated queue, no downloaded models or external connections."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from threading import Barrier

from cognitive_os.task_core import Core, control, installation as install
from tests.test_task_install_writes import SyntheticInstallFixture


class Catalog(SyntheticInstallFixture):
    def submit(self, number, model):
        return install.submit_catalog(self.core, f"{number:032x}", model, self.until)

    def test_simultaneous_distinct_or_matching_request(self):
        for index, same in enumerate((False, True)):
            model = install.SYNTHETIC_CATALOG[index][0]
            barrier = Barrier(6, timeout=8)

            def competing(i):
                barrier.wait()
                try:
                    return self.submit(20 if same else i, model)["task"]
                except ValueError as exc:
                    self.assertEqual(str(exc), "model already registered")
                    return None

            with ThreadPoolExecutor(6) as pool:
                result = [v for v in pool.map(competing, range(6)) if v]
            self.assertEqual(len(result), 6 if same else 1)
            self.assertEqual(len(set(result)), 1)
        self.assertEqual(sum(bool(it["task"]) for it in install.catalog_status(self.core.path)), 2)

    def ready(self):
        entries = []
        for i, (model, _) in enumerate(reversed(install.SYNTHETIC_CATALOG)):
            item = self.submit(i, model)
            info = install.authorize(self.core, item["task"], fingerprint=item["fingerprint"],
                                     pin=item["pin"], until=self.until, confirmed=True)
            entries.append({k: info[k] for k in ("task", "revision", "fingerprint")})
        return entries

    def run_queue(self, tasks, **kwargs):
        return control.install_command(self.core.path, dict(
            operation="run_catalog", tasks=tasks, confirmed=True, **kwargs))

    def test_bounded_snapshot_order_and_reopen(self):
        entries = self.ready()
        for invalid in (entries[::-1], entries[0:1]*2, [{**entries[0], "path": "/tmp"}],
                        [{**entries[0], "revision": True}], [{**entries[0], "fingerprint": "0"*64}]):
            with self.assertRaises((ValueError, PermissionError)):
                self.run_queue(invalid)
        with self.assertRaises(ValueError):
            self.run_queue(entries, url="https://invalid")
        self.assertFalse(self.core.resources("owner"))
        result = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.cli", "install-task", str(self.config)],
            input=json.dumps(dict(operation="run_catalog", tasks=entries, confirmed=True)),
            text=True, capture_output=True, timeout=10, check=True)
        self.assertEqual(json.loads(result.stdout)["review"], [e["task"] for e in entries])
        reopened = Core(self.config, "owner")
        items = sorted(install.catalog_status(reopened.path), key=lambda it: it["position"])
        self.assertEqual([it["task"] for it in items], [e["task"] for e in entries])
        for it in items:
            self.assertEqual(it["state"], "review")
            self.assertEqual(it["progress"]["phase"], "verifying")
            self.assertEqual(it["progress"]["completed"], len(("synthetic-catalog-v1:" + it["model"]).encode()))
            self.assertFalse(it["permitted"])
        with self.assertRaises(PermissionError):
            self.run_queue(entries)
        self.assert_single_authority()
        self.assertFalse(reopened.resources("owner"))

    def test_snapshot_rejected_before_any_dispatch_if_cancelled(self):
        entries = self.ready()
        self.core.cancel("owner", entries[-1]["task"])
        with self.assertRaises(PermissionError):
            self.run_queue(entries)
        self.assertIsNone(self.core.status("owner", entries[0]["task"])["current_attempt"])
