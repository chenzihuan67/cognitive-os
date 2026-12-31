import http.client
import json
import re
import sqlite3
from urllib.parse import urlencode
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from cognitive_os.dashboard import make_server


class DashboardTests(unittest.TestCase):
    def test_shared_controls_use_the_real_first_pending_job_and_preserve_readback(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        instance = root / "instance.toml"
        instance.write_text("schema_version = 1\n", encoding="utf-8")
        server = self.enterContext(make_server(instance, port=0, vault_research_copy=True))
        server.runtime.studio_busy = lambda: False
        hold = self.enterContext(patch.object(server.runtime, "shared_hold", return_value=None))
        self.enterContext(patch("cognitive_os.dashboard.discover", return_value={
            "host":dict(system="test", machine="test", logical_cpus=4, python_version="3.11"),
            "nvidia":dict(status="ok", devices=[]), "disks":[], "software":{}}))
        self.enterContext(patch("cognitive_os.dashboard.llm_status", return_value=dict(
            api="ready", installed=[dict(name="fixture:1", bytes=4, digest="c"*64)],
            selected="fixture:1", model_ready=True)))
        self.enterContext(patch("cognitive_os.dashboard.catalog", return_value=dict(api="ready", checkpoints=[])))
        service = dict(owned=False, state="stopped", installed=True, port_busy=False, exit_code=None, pid=None)
        self.enterContext(patch.object(server.services, "status", return_value=service))
        jobs = [dict(project="smoke_test", id=f"{i:032x}", state="pending", created_at="now", exit_code=None)
                for i in range(32)]
        self.enterContext(patch.object(server.runtime.queue, "jobs", return_value=jobs))
        stop = self.enterContext(patch.object(server.runtime, "manual_stop"))
        start = self.enterContext(patch.object(server.runtime, "manual_start"))
        kick = self.enterContext(patch.object(server.worker, "kick"))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)

        def request(path, action=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                if action:
                    conn.request("POST", path, urlencode(dict(token=token, action=action)),
                                 {"Origin":f"http://127.0.0.1:{server.server_port}",
                                  "Content-Type":"application/x-www-form-urlencoded"})
                else:
                    conn.request("GET", path)
                response = conn.getresponse()
                return response.status, response.read().decode()
            finally:
                conn.close()

        def get(path):
            code, content = request(path)
            self.assertEqual(code, 200)
            return content

        normal = get("/")
        token = re.search(r'name="token" value="([^"]+)"', normal)[1]
        guarded = ("start_ollama", "shutdown", "llm_sample", "sd_sample")
        for action in guarded:
            self.assertIn(f'value="{action}"', normal)
        hold.return_value = "model_install_pending"
        jobs[0]["project"] = "llm_chat"
        for path in ("/", "/diagnostics"):
            page = get(path)
            self.assertIn("私人模型许可", page)
            self.assertIn("暂缓自动停止", page)
            for action in guarded + ("stop_ollama", "work"):
                self.assertNotIn(f'value="{action}"', page)
            for link in ("/chat?history", "/model-lab?history"):
                self.assertIn(link, page)
        for action in ("register", "enqueue", "auto_ollama"):
            self.assertIn(f'value="{action}"', page)
        hold.reset_mock()
        self.assertNotIn("control_hold", json.loads(get("/api/status")))
        hold.assert_not_called()
        for action in guarded:
            self.assertEqual(request("/actions", action)[0], 409)
        for name in ("llm_chat", "llm_sample", "sd_sample"):
            jobs[0]["project"] = name
            self.assertNotIn('value="work"', get("/"))
            self.assertEqual(request("/actions", "work")[0], 409)
        start.assert_not_called()
        stop.assert_not_called()
        kick.assert_not_called()
        jobs[0]["project"], jobs[1]["project"] = "smoke_test", "llm_chat"
        self.assertIn('value="work"', get("/"))
        self.assertEqual(request("/actions", "work")[0], 303)
        kick.assert_called_once_with(manual=True)
        service.update(owned=True, state="running", port_busy=True, pid=32)
        with patch("cognitive_os.dashboard.vault_jobs.Intake.status", return_value={"running":True}):
            self.assertNotIn('value="stop_ollama"', get("/"))
            self.assertEqual(request("/actions", "stop_ollama")[0], 409)
        with patch.object(server.worker, "active", return_value=True):
            self.assertNotIn('value="stop_ollama"', get("/"))
            self.assertEqual(request("/actions", "stop_ollama")[0], 409)
        jobs[-1]["state"] = "running"
        self.assertNotIn('value="stop_ollama"', get("/"))
        self.assertEqual(request("/actions", "stop_ollama")[0], 409)
        jobs[-1]["state"] = "pending"
        for reason in ("unresolved_tasks", "state_unavailable"):
            hold.return_value = reason
            self.assertNotIn('value="stop_ollama"', get("/"))
            self.assertEqual(request("/actions", "stop_ollama")[0], 409)
        stop.assert_not_called()
        hold.return_value = "model_install_pending"
        self.assertIn('value="stop_ollama"', get("/"))
        self.assertEqual(request("/actions", "stop_ollama")[0], 303)
        stop.assert_called_once_with()
        hold.return_value = None
        self.assertIn('value="shutdown"', get("/"))
        self.assertNotIn("显卡操作暂缓", get("/"))

    def test_local_dashboard_and_api(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            instance = root / "instance.toml"
            instance.write_text('schema_version = 1\n[projects."<script>"]\nruntime = "external"\nworkspace = "projects/lab"\n', encoding="utf-8")
            inventory = {"host": {"system": "Test", "machine": "test", "logical_cpus": 4, "python_version": "3.11"},
                         "nvidia": {"status": "ok", "devices": [{"name": "Test GPU", "memory_total_mib": 24576, "memory_free_mib": 20480, "driver_version": "test"}]},
                         "disks": [], "software": {}}
            with patch("cognitive_os.dashboard.discover", return_value=inventory), \
                 patch("cognitive_os.dashboard.llm_status", return_value={"api": "unavailable", "installed": [], "selected": "qwen3.5:9b", "model_ready": False}):
                with make_server(instance, port=0) as server:
                    thread = Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        port = server.server_port
                        def request(path, headers=None, method="GET", body=None):
                            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                            try:
                                connection.request(method, path, body=body, headers=headers or {})
                                response = connection.getresponse()
                                if path == "/" and response.status == 200:
                                    self.assertEqual(response.getheader("Referrer-Policy"), "same-origin")
                                return response.status, response.read().decode("utf-8")
                            finally:
                                connection.close()

                        code, html = request("/")
                        self.assertEqual(code, 200)
                        self.assertIn("Test GPU", html)
                        self.assertIn("后台服务管理", html)
                        self.assertIn("/model-lab", html)
                        self.assertIn("/chat", html)
                        self.assertNotIn('value="enqueue"', html)
                        self.assertIn('value="enqueue"', request("/diagnostics")[1])
                        self.assertEqual(request("/chat")[0], 200)
                        self.assertEqual(request("/chat/../instance.toml")[0], 404)
                        self.assertEqual(request("/model-lab")[0], 200)
                        self.assertEqual(request("/model-results/../instance.toml")[0], 404)
                        self.assertEqual(request("/logs/ollama")[0], 200)
                        self.assertIn("&lt;script&gt;", html)
                        self.assertNotIn("<script>", html)
                        code, content = request("/api/status")
                        self.assertEqual(code, 200)
                        data = json.loads(content)
                        self.assertEqual(data["queue"]["recent"], [])
                        self.assertEqual(data["registry"]["projects"][0]["id"], "<script>")
                        self.assertEqual(request("/", {"Host": "example.com"})[0], 403)
                        self.assertEqual(request("/", {"Sec-Fetch-Site": "cross-site"})[0], 403)
                        self.assertEqual(request("/missing")[0], 404)
                        self.assertEqual(request("/", method="POST")[0], 404)
                        token = re.search(r'name="token" value="([^"]+)"', html).group(1)
                        headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/x-www-form-urlencoded"}
                        def post(action, csrf=token, origin=headers):
                            return request("/actions", origin, "POST", urlencode({"action": action, "token": csrf}))[0]
                        self.assertEqual(post("enqueue", "bad"), 403)
                        self.assertEqual(post("shutdown", "bad"), 403)
                        self.assertEqual(post("enqueue", origin={**headers, "Origin": "null"}), 403)
                        self.assertEqual(post("enqueue", origin={**headers, "Origin": "https://example.com"}), 403)
                        self.assertEqual(post("enqueue", origin={**headers, "Sec-Fetch-Site": "cross-site"}), 403)
                        self.assertEqual(post("enqueue", origin={"Content-Type": headers["Content-Type"]}), 403)
                        self.assertEqual(json.loads(request("/api/status")[1])["queue"]["recent"], [])
                        self.assertEqual(request("/actions", headers, "POST", "")[0], 400)
                        self.assertEqual(post("register"), 303)
                        self.assertEqual(post("register"), 303)
                        self.assertEqual(post("enqueue"), 303)
                        data = json.loads(request("/api/status")[1])
                        self.assertEqual(data["queue"]["counts"]["pending"], 1)
                        self.assertEqual(post("work"), 303)
                        deadline = monotonic() + 5
                        succeeded = False
                        while monotonic() < deadline:
                            code, body = request("/api/status")
                            data = json.loads(body)
                            if code == 503 and data.get("retryable") is True:
                                self.assertIn(data["reason"], ("sqlite_busy","file_sharing"))
                                sleep(0.05)
                                continue
                            # Never treat a permanent or unidentified failure as success.
                            self.assertEqual(code,200,data.get("reason","unexpected status"))
                            if data["queue"]["counts"].get("succeeded") == 1:
                                succeeded = True
                                break
                            sleep(0.05)
                        self.assertTrue(succeeded,"approved smoke task did not reach a verified success snapshot")
                        self.assertEqual(data["queue"]["counts"]["succeeded"], 1)
                        artifacts = list((root / "projects/smoke_test").glob("smoke-*.txt"))
                        self.assertEqual(len(artifacts), 1)
                        self.assertEqual(artifacts[0].read_text(encoding="utf-8").strip(), "Cognitive OS smoke test OK")
                        self.assertIn('[projects."<script>"]', instance.read_text(encoding="utf-8"))
                    finally:
                        server.shutdown()
                        thread.join(timeout=5)


    def test_snapshot_http_error_contract_and_bounded_read_retry(self):
        with TemporaryDirectory() as temp:
            instance=Path(temp)/"instance.toml"
            instance.write_text("schema_version = 1\n",encoding="utf-8")
            busy=sqlite3.OperationalError("private internal path must not be exposed")
            busy.sqlite_errorcode=sqlite3.SQLITE_BUSY
            permanent=OSError("private internal path must not be exposed")
            share=OSError("private internal path must not be exposed")
            share.winerror=32
            with make_server(instance,port=0) as server:
                thread=Thread(target=server.serve_forever,daemon=True)
                thread.start()
                def get():
                    c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                    try:
                        c.request("GET","/api/status")
                        r=c.getresponse()
                        self.assertIn("application/json",r.getheader("Content-Type"))
                        return r.status,json.loads(r.read())
                    finally:
                        c.close()
                try:
                    with patch("cognitive_os.dashboard.snapshot",side_effect=[busy,share,{"schema_version":1,"fixture":"ok"}]) as fn:
                        self.assertEqual(get(),(200,{"schema_version":1,"fixture":"ok"}))
                        self.assertEqual(fn.call_count,3)
                    with patch("cognitive_os.dashboard.snapshot",side_effect=busy) as fn:
                        status,body=get()
                        self.assertEqual(status,503)
                        self.assertEqual(body,{"schema_version":1,"status":"unavailable","error":"snapshot_unavailable",
                                               "reason":"sqlite_busy","retryable":True})
                        self.assertEqual(fn.call_count,3)
                    with patch("cognitive_os.dashboard.snapshot",side_effect=permanent) as fn:
                        status,body=get()
                        self.assertEqual(status,503)
                        self.assertEqual(body["reason"],"instance_io_unavailable")
                        self.assertFalse(body["retryable"])
                        self.assertNotIn("private internal",json.dumps(body))
                        self.assertEqual(fn.call_count,1)
                    with patch("cognitive_os.dashboard.snapshot",side_effect=ValueError("private config")) as fn:
                        status,body=get()
                        self.assertEqual(status,503)
                        self.assertEqual(body["reason"],"instance_invalid")
                        self.assertFalse(body["retryable"])
                        self.assertEqual(fn.call_count,1)
                finally:
                    server.shutdown()
                    thread.join(timeout=5)
