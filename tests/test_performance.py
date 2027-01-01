"""Synthetic private observations and real local/remote request boundaries."""
import json
from http.client import HTTPConnection
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
import time
from urllib.parse import urlsplit
from uuid import uuid4
import unittest
from unittest.mock import patch, Mock

from cognitive_os import performance as p
from cognitive_os import studio_server, studio_tools
from cognitive_os.remote_access import RemoteAccess, Denied, _page_html
from cognitive_os.private_state import state_database
from init_instance import initialize


SAMPLE = {"status":"ok", "devices":[{"index":0,"name":"GPU-TEST","memory_total_mib":24576,
    "memory_free_mib":12288,"utilization_percent":60,"temperature_c":43,"power_w":125.5}]}


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.clock = 1000000
        self.probe = Mock(return_value=SAMPLE)
        self.meter = p.Performance(self.root/"obs.sqlite3",probe=self.probe,clock=lambda:self.clock)

    def test_real_samples_missingness_gap_and_bucket_contract(self):
        self.meter.collect_once()
        self.clock += 10
        self.probe.return_value = {"status":"ok","devices":[{**SAMPLE["devices"][0],
                  "utilization_percent":0,"memory_free_mib":None,"power_w":None,"temperature_c":float("nan")}]}
        self.meter.collect_once()
        self.clock += 40
        self.probe.return_value = {"status":"probe_failed","devices":[SAMPLE["devices"][0]]}
        self.meter.collect_once()
        reading = self.meter.query(window_seconds=100,buckets=10)
        self.assertEqual(reading["schema_version"], 1)
        self.assertEqual(reading["collector"]["latest"]["status"], "probe_failed")
        self.assertEqual(reading["current"], [])
        series = {s["metric"]:s for s in reading["series"]}
        self.assertEqual(series["gpu.memory.used"]["points"][0]["maximum"], 12288)
        self.assertEqual(series["gpu.utilization"]["unit"], "percent")
        self.assertEqual([v["average"] for v in series["gpu.utilization"]["points"]],[60,0])
        self.assertEqual(len(series["gpu.power"]["points"]),1)
        self.assertEqual(series["gpu.power"]["source"],"nvidia-smi")
        self.assertIsNone(self.meter.query(window_seconds=100,include_series=False)["series"])
        self.assertFalse(self.meter.path.with_name(self.meter.path.name+"-wal").exists())
        self.clock += 40
        self.assertTrue(self.meter.query(window_seconds=100)["collector"]["stale"])
        for args in ({"window_seconds":p.RETENTION+1},{"buckets":361},{"task_limit":201},
                     {"start":True},{"end":"bad"},{"window_seconds":0}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                self.meter.query(**args)

    def test_energy_only_integrates_adjacent_valid_power_samples(self):
        # Pair 0-10s: 100 to 300 W -> 2000 W*s. A failed probe at
        # 20s and missing power at 40s must prevent bridging.
        origin=self.clock
        def sample(offset, watts, *, index=0, label="GPU-TEST", status="ok"):
            self.clock=origin+offset
            self.probe.return_value={"status":status,"devices":[{**SAMPLE["devices"][0],
                "index":index,"name":label,"power_w":watts}]}
            self.meter.collect_once()
        sample(0,100);sample(10,300);sample(20,None,status="probe_failed")
        sample(30,300);sample(40,None);sample(50,300);sample(60,300)
        # Long disconnected interval and different GPU identity.
        sample(100,300);sample(110,200,label="GPU-OTHER")
        sample(120,200,label="GPU-OTHER")
        result=self.meter.query(start=origin,end=origin+120)
        rows={r["label"]:r for r in result["estimated_gpu_energy"]}
        r=rows["GPU-TEST"];self.assertEqual(r["intervals"],2)
        self.assertEqual(r["observed_seconds"],20)
        self.assertAlmostEqual(r["estimated_wh"],5000/3600)
        self.assertAlmostEqual(r["coverage_fraction"],20/120)
        self.assertEqual(r["method"],"trapezoid_valid_sample_pairs")
        self.assertEqual(rows["GPU-OTHER"]["observed_seconds"],10)
        self.assertAlmostEqual(rows["GPU-OTHER"]["estimated_wh"],2000/3600)
        # No extrapolation across window boundaries, no estimate for one sample.
        single=self.meter.query(start=origin+101,end=origin+111)["estimated_gpu_energy"][0]
        self.assertIsNone(single["estimated_wh"]);self.assertEqual(single["observed_seconds"],0)
        self.assertIsNone(self.meter.query(start=origin,end=origin+120,include_series=False)["estimated_gpu_energy"])

    def test_zero_power_is_not_missing_and_invalid_power_is_excluded(self):
        origin=self.clock
        def sample(offset, value):
            self.clock=origin+offset
            self.probe.return_value={"status":"ok","devices":[{**SAMPLE["devices"][0],"power_w":value}]}
            self.meter.collect_once()
        sample(0,0);sample(10,0);sample(20,1e308);sample(30,100)
        r=self.meter.query(start=origin,end=origin+30)["estimated_gpu_energy"][0]
        self.assertEqual(r["estimated_wh"],0)
        self.assertEqual(r["observed_seconds"],10)
        self.assertEqual(r["samples"],3)

    def test_truncated_reply_diagnostics_ignore_invalid_counts(self):
        from cognitive_os.studio_tools import FinishedTextError, text_result
        for count in (True, -1, 2**53, 10**400, 0, 12):
            with self.assertRaises(FinishedTextError) as failure:
                text_result(dict(done_reason="length", eval_count=count))
            self.assertEqual("token" in str(failure.exception), type(count) is int and count in (0, 12))

    def test_capture_never_combines_distinct_engine_receipts(self):
        stats = {}
        with p.capture(stats):
            p.engine_response(dict(eval_count=6, eval_duration=300000000, prompt_eval_count=7))
            self.assertEqual(stats["task.decode.throughput"], 20)
            p.engine_response(dict(eval_duration=600000000))
            self.assertEqual(stats, {"task.decode.duration": 600000000})
            p.engine_response(dict(eval_count=2**53, load_duration=2**53-1, total_duration=10**400))
            self.assertEqual(stats, {"task.load.duration": 2**53-1})
            p.engine_response({})
            self.assertEqual(stats, {})

    def test_task_metrics_are_measured_only_scoped_and_durable(self):
        stats={}
        p.engine_response({"eval_count":500})  # outside an observed task ignored
        self.assertEqual(stats,{})
        raw={"eval_count":100,"eval_duration":4_000_000_000,"total_duration":5_000_000_000,
             "prompt_eval_count":23,"response":"secret","prompt_eval_duration":True,
             "unknown":42,"load_duration":-1}
        with p.capture(stats):
            p.engine_response(raw)
        self.assertEqual(stats["task.decode.throughput"],25)
        self.assertNotIn("task.load.duration",stats)
        self.assertNotIn("task.prefill.duration",stats)
        spec={"name":"fixture:latest","pin":"f"*64,"kind":"text","lane":"gpu",
              "source":"private path","prompt":"do not copy","license_note":"private"}
        self.meter.record_task(task="a"*32,spec=spec,started=self.clock-5,ended=self.clock,elapsed=5,
                               outcome="review",measurements=stats)
        # A duplicate or failure cannot overwrite an existing observed task.
        self.meter.record_task(task="a"*32,spec=spec,started=self.clock-9,ended=self.clock,elapsed=9,
                               outcome="failed",measurements={})
        restored=p.Performance(self.meter.path,clock=lambda:self.clock)
        reading=restored.query()
        row,=reading["tasks"]
        self.assertEqual(row["outcome"],"review")
        self.assertEqual({m["metric"]:m["value"] for m in row["metrics"]}["task.elapsed"],5)
        wire=json.dumps(reading)
        for secret in ("do not copy","private path","secret","license_note"):
            self.assertNotIn(secret,wire)
        self.clock += p.RETENTION+1
        self.meter.collect_once()
        self.assertEqual(restored.query()["tasks"],[])

    def test_observation_failure_is_not_success(self):
        self.probe.side_effect=OSError("private diagnostic")
        self.meter.collect_once()
        result=self.meter.query()
        self.assertEqual(result["collector"]["state"],"unavailable")
        self.assertTrue(result["collector"]["stale"])
        self.assertNotIn("private diagnostic",json.dumps(result))

    def test_studio_observer_failure_never_changes_real_task(self):
        config=initialize(self.root/"ship")
        app=studio_server.Studio(config)
        # Studio timestamps real task completions. A fixed query end can exclude
        # the next task when this test crosses a wall-clock second.
        self.meter.clock = time.time
        app.performance=self.meter
        project=app.project("private fixture")
        task=app.submit(project,uuid4().hex,"report",b"id,amount\na,1\n")
        app.run(task)
        row,=self.meter.query()["tasks"]
        self.assertEqual(row["task"],task)
        self.assertEqual(row["outcome"],"review")
        self.assertGreaterEqual(row["metrics"][0]["value"],0)
        task2=app.submit(project,uuid4().hex,"report",b"id,amount\na,2\n")
        with patch.object(self.meter,"record_task",side_effect=RuntimeError):
            app.run(task2)
        self.assertEqual(json.loads(app.result(task2,True)[1])["a"]["known_sum"],2)
        task3=app.submit(project,uuid4().hex,"report",b"id,amount\na,3\n")
        with patch.object(studio_tools,"execute",side_effect=ValueError("private exception")):
            with self.assertRaises(ValueError):app.run(task3)
        found=next(t for t in self.meter.query()["tasks"] if t["task"]==task3)
        self.assertEqual(found["outcome"],"failed")
        self.assertNotIn("private exception", json.dumps(found))

    def test_http_private_read_and_role_guard(self):
        config=initialize(self.root/"ship")
        app=studio_server.Studio(config)
        app.performance=self.meter
        self.meter.collect_once()
        server,url=studio_server.server(app)
        addr=urlsplit(url)
        worker=Thread(target=server.serve_forever);worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        conn=HTTPConnection(addr.hostname,addr.port,timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET","/performance")
        res=conn.getresponse();self.assertEqual(res.status,200)
        self.assertIn(b"/performance.js",res.read())
        def request(key):
            conn.request("POST","/api",json.dumps({"action":"performanceRead","args":{}}),
                 {"Origin":"http://"+addr.netloc,"X-Session":key,"Content-Type":"application/json"})
            out=conn.getresponse();return out.status,json.loads(out.read())
        self.assertEqual(request("wrong")[0],403)
        status,data=request(addr.fragment)
        self.assertEqual(status,200);self.assertTrue(data["available"])
        self.assertEqual(data["current"][0]["label"],"GPU-TEST")
        access=RemoteAccess(config,app,0)
        self.addCleanup(access.stop)
        with self.assertRaises(Denied):access.dispatch("test","performanceRead",{})
        with self.assertRaises(Denied):access.dispatch("personal","performanceRead",{"sql":"SELECT input"})
        self.assertTrue(access.dispatch("personal","performanceRead",{})["available"])
        for name in ("studio.html","remote_tools.html"):
            raw=Path(p.__file__).with_name(name).read_bytes()
            self.assertIn(b'id="performanceLink" hidden',_page_html(name,raw,"probe","test"))
            self.assertNotIn(b'id="performanceLink" hidden',_page_html(name,raw,"probe","personal"))
