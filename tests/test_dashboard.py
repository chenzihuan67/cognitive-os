import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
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
            with patch("cognitive_os.dashboard.discover", return_value=inventory):
                with make_server(instance, port=0) as server:
                    thread = Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        port = server.server_port
                        def request(path, headers=None, method="GET"):
                            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                            try:
                                connection.request(method, path, headers=headers or {})
                                response = connection.getresponse()
                                return response.status, response.read().decode("utf-8")
                            finally:
                                connection.close()

                        code, html = request("/")
                        self.assertEqual(code, 200)
                        self.assertIn("Test GPU", html)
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
                        self.assertEqual(request("/", method="POST")[0], 501)
                    finally:
                        server.shutdown()
                        thread.join(timeout=5)
