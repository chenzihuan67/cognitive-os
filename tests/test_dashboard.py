import http.client
import json
import re
from urllib.parse import urlencode
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from cognitive_os.dashboard import make_server


class DashboardTests(unittest.TestCase):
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
                        while monotonic() < deadline:
                            data = json.loads(request("/api/status")[1])
                            if data["queue"]["counts"].get("succeeded") == 1:
                                break
                            sleep(0.05)
                        self.assertEqual(data["queue"]["counts"]["succeeded"], 1)
                        artifacts = list((root / "projects/smoke_test").glob("smoke-*.txt"))
                        self.assertEqual(len(artifacts), 1)
                        self.assertEqual(artifacts[0].read_text(encoding="utf-8").strip(), "Cognitive OS smoke test OK")
                        self.assertIn('[projects."<script>"]', instance.read_text(encoding="utf-8"))
                    finally:
                        server.shutdown()
                        thread.join(timeout=5)
