"""Real performance store with deterministic, local observations only."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from cognitive_os import performance
from cognitive_os.task_core import Core, telemetry
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class Telemetry(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(root / "fixture")
        self.core = Core(self.config, "owner")
        self.app = CoreWorkspace(self.core.path)
        self.now = int(time.time())
        self.stamp = self.now - 20
        self.device = dict(index=0, name="synthetic", utilization_percent=42, power_w=0)
        self.probe = dict(status="ok", devices=[self.device])
        self.meter = performance.Performance(self.core.path.with_name("performance-v1.sqlite3"),
                                             clock=lambda: self.stamp, probe=lambda: self.probe)

    def gpu(self):
        return self.app.snapshot()["workbench"]["metrics"]["gpu"]

    def test_current_zero_missing_and_replacement_same_second(self):
        self.meter.collect_once()
        self.assertEqual(self.gpu()["power_w"], 0)
        self.device.update(utilization_percent=0, power_w=None)
        self.meter.collect_once()
        gpu = self.gpu()
        self.assertEqual(gpu["utilization_percent"], 0)
        self.assertIsNone(gpu["power_w"])
        self.assertEqual(len(gpu["observations"]), 1)
        self.stamp += 10
        self.probe.update(status="probe_failed")
        self.meter.collect_once()
        gpu = self.gpu()
        self.assertFalse(gpu["available"])
        self.assertEqual(gpu["latest"]["status"], "probe_failed")
        self.assertEqual(len(gpu["observations"]), 1)
        self.assertFalse(gpu["current"])

    def test_device_directory_includes_older_observed_slots_without_triggering_a_probe(self):
        self.stamp = self.now - 90
        self.meter.collect_once()
        self.device.update(index=1, name="other:device")
        for _ in range(30):
            self.stamp += 1
            self.meter.collect_once()
        self.assertNotIn("gpu:0:synthetic", {r["resource"] for r in self.gpu()["observations"]})
        def listing(**args):
            return self.app.local_request("performanceQuery", dict(devices=True, **args))
        first = listing(limit=1)
        self.assertEqual(first["devices"], [dict(resource="gpu:0:synthetic", latest=self.now-90)])
        self.assertEqual(first["next_after"], "gpu:0:synthetic")
        last = listing(after=first["next_after"])
        self.assertEqual(last["devices"], [dict(resource="gpu:1:other:device", latest=self.stamp)])
        self.assertIsNone(last["next_after"])
        for invalid in (dict(after=None), dict(after="invalid"), dict(limit=True), dict(task="one"), dict(metric="gpu.power")):
            with self.assertRaises(ValueError):
                listing(**invalid)
        with self.meter.db() as db:
            db.execute("UPDATE observations SET label='wrong' WHERE stamp=?", (self.stamp,))
        with self.assertRaises(ValueError):
            listing()

    def test_device_cursor_cannot_bypass_clock_or_retention(self):
        self.meter.collect_once()
        args = dict(resource="gpu:0:synthetic", metric="gpu.power", limit=1)
        def stamps(now, before):
            with patch.object(telemetry.time, "time", return_value=now):
                result = telemetry.request(self.core.path, dict(args, before=before))
            return [item["stamp"] for item in result["samples"]]
        end = self.stamp + performance.RETENTION
        self.assertEqual(stamps(self.stamp-1, end), [])
        self.assertEqual(stamps(self.stamp, self.stamp), [])
        self.assertEqual(stamps(end, self.stamp+1), [self.stamp])
        self.assertEqual(stamps(end+1, self.stamp+1), [])

    def test_device_series_probe_pages_keep_gaps_and_zero(self):
        self.meter.collect_once()
        self.stamp += 1
        self.device.update(power_w=None)
        self.meter.collect_once()
        self.stamp += 1
        self.probe.update(status="probe_failed")
        self.meter.collect_once()
        self.stamp += 1
        self.probe.update(status="ok")
        self.device.update(name="replacement", power_w=39)
        self.meter.collect_once()
        args = dict(resource="gpu:0:synthetic", metric="gpu.power", limit=2)
        def read(**changes):
            return self.app.local_request("performanceQuery", dict(args, **changes))
        with TemporaryDirectory() as directory:
            absent = Path(directory) / "tasks.sqlite3"
            with self.assertRaises(ValueError):
                telemetry.request(absent, args)
            self.assertFalse(list(absent.parent.iterdir()))
        first = read()
        proc = subprocess.run([sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server",
                               "--instance", str(self.config)], input=json.dumps({
                                   "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "task_core_performance", "arguments": args}
                               })+"\n", text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(first, json.loads(proc.stdout)["result"]["structuredContent"])
        self.assertEqual(first["scope"], "whole_device")
        self.assertEqual(first["unit"], "W")
        self.assertEqual(first["next_before"], self.stamp-1)
        self.assertEqual([(r["status"], r["value"]) for r in first["samples"]],
                         [("ok", None), ("probe_failed", None)])
        second = read(before=first["next_before"])
        self.assertEqual([r["value"] for r in second["samples"]], [None, 0])
        self.assertIsNone(second["next_before"])
        self.assertEqual(read(resource="gpu:0:replacement")["samples"][0]["value"], 39)
        for bad in (dict(before=True), dict(before=None), dict(resource="gpu:16:x"), dict(task="job"),
                    dict(metric="task.elapsed"), dict(limit=201)):
            with self.assertRaises(ValueError):
                read(**bad)
        with self.meter.db() as db:
            db.execute("UPDATE observations SET unit='bad' WHERE metric='gpu.power'")
        with self.assertRaises(ValueError):
            read(limit=10)

    def test_stale_future_or_damaged_observation_never_live(self):
        self.stamp = self.now - 120
        self.meter.collect_once()
        self.assertTrue(self.gpu()["stale"])
        self.assertFalse(self.gpu()["available"])
        self.stamp = self.now + 600
        self.meter.collect_once()
        self.assertFalse(self.gpu()["available"])
        self.assertTrue(all(r["stamp"] < self.now for r in self.gpu()["observations"]))
        with self.meter.db() as db:
            db.execute("UPDATE observations SET unit='other'")
        self.assertFalse(self.gpu()["available"])
        with self.meter.db() as db:
            db.execute("PRAGMA user_version=999")
        self.assertFalse(self.gpu()["available"])

    def test_mcp_actual_stdio_same_multi_device_no_attribution(self):
        self.probe["devices"].append(dict(self.device, index=1, power_w=39))
        self.stamp = self.now
        self.meter.collect_once()
        perf = self.app.local_request("performanceQuery", {"limit": 1})
        proc = subprocess.run([sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server",
                               "--instance", str(self.config)], input=json.dumps({
                                   "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "task_core_performance", "arguments": {"limit": 1}}
                               })+"\n", text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(perf, json.loads(proc.stdout)["result"]["structuredContent"])
        gpu = perf["device"]["gpu"]
        self.assertEqual(gpu["scope"], "whole_device")
        self.assertEqual(len(gpu["observations"]), 1)
        self.assertEqual(len(gpu["current"]), 4)
        self.assertIsNone(gpu["power_w"])
        self.assertEqual(perf["tasks"]["gpu_attribution"], "unknown")

    def test_older_task_outside_recent_window_without_device_probe(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cpu
        self.core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        tasks = []
        for i in range(11):
            item = cpu.command(self.core.path, dict(operation="submit", request=f"{i:032x}", values=[9, i],
                                                     deadline=self.now+900))
            auth = cpu.command(self.core.path, dict(operation="authorize", task=item["task"], confirmed=True,
                                                    fingerprint=item["fingerprint"], pin=item["pin"], until=self.now+900))
            tasks.append(cpu.command(self.core.path, dict(operation="execute", task=item["task"],
                             revision=auth["revision"], fingerprint=item["fingerprint"])))
        first = tasks[0]["task"]
        self.assertNotIn(first, str(telemetry.query(self.core.path, limit=10)["tasks"]["recent_runs"]))
        before = self.core.path.read_bytes()
        with patch.object(telemetry, "gpu_snapshot", side_effect=AssertionError("not device scope")):
            result = self.app.local_request("performanceQuery", dict(task=first))
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["recent_runs"][0]["attempt"], tasks[0]["attempt"])
        self.assertNotIn("device", result)
        self.assertNotIn("values", str(result))
        self.assertEqual(self.core.path.read_bytes(), before)
        for bad in (dict(task=None), dict(task="missing"), dict(task=first, limit=True), dict(task=first, role="host")):
            with self.assertRaises(ValueError):
                self.app.local_request("performanceQuery", bad)

    def test_single_authority_read_and_clock_regression(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cpu, inspection
        self.core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        item = cpu.command(self.core.path, dict(operation="submit", request="a"*32, values=[7, 2],
                                                 deadline=self.now+900))
        auth = cpu.command(self.core.path, dict(operation="authorize", task=item["task"], confirmed=True,
                                                fingerprint=item["fingerprint"], pin=item["pin"], until=self.now+900))
        cpu.command(self.core.path, dict(operation="execute", task=item["task"], revision=auth["revision"],
                                         fingerprint=item["fingerprint"]))
        with patch.object(inspection, "readonly", wraps=inspection.readonly) as read:
            data = telemetry.query(self.core.path)
            self.assertEqual(read.call_count, 1)
        run, = data["tasks"]["recent_runs"]
        self.assertFalse(data["tasks"]["unresolved"])
        self.assertGreaterEqual(run["elapsed_ms"], 0)
        self.assertEqual(inspection.workbench_summary(self.core.path)["metrics"]["recent_runs"], [run])
        self.assertAlmostEqual(run["to_running_ms"] + run["running_to_stop_ms"], run["elapsed_ms"], delta=.0011)
        def read():
            return telemetry.request(self.core.path, dict(task=item["task"]))["recent_runs"][0]
        with self.core._transaction() as db:
            db.execute("UPDATE events SET at=? WHERE kind='running'", (run["ended_ns"]+1,))
        self.assertIsNone(read()["to_running_ms"])
        with self.core._transaction() as db:
            db.execute("UPDATE events SET at=? WHERE kind='running'", (run["ended_ns"],))
        self.assertEqual(read()["running_to_stop_ms"], 0)
        with self.core._transaction() as db:
            db.execute("""INSERT INTO events(task,attempt,at,kind)
                          SELECT task,attempt,at,kind FROM events WHERE kind='running'""")
        self.assertIsNone(read()["running_to_stop_ms"])
        self.assertEqual(read()["elapsed_ms"], run["elapsed_ms"])
        with patch("time.time_ns", return_value=run["ended_ns"]-1):
            self.assertIsNone(telemetry.query(self.core.path)["tasks"]["recent_runs"][0]["elapsed_ms"])
        with self.core._transaction() as db:
            db.execute("UPDATE attempts SET started=ended+1000000000")
        self.assertIsNone(inspection.workbench_summary(self.core.path)["metrics"]["recent_runs"][0]["elapsed_ms"])
