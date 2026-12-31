"""Normal UI entry links stay in one tab; the isolated companion stays guarded."""
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from urllib.parse import urlsplit
from cognitive_os.ship import workspaces
from cognitive_os.remote_access import _page_html


class UnifiedWorkspace(TestCase):
    def test_companion_returns_to_owner_shell_without_exposing_token(self):
        with TemporaryDirectory() as folder:
            with workspaces(Path(folder) / "personal", observe_performance=False) as (studio, url, control, _):
                addr = urlsplit(url)
                thread = Thread(target=studio.serve_forever)
                thread.start()
                def get(port, path, headers=None):
                    h = HTTPConnection("127.0.0.1", port, timeout=10)
                    try:
                        h.request("GET", path, headers=headers or {})
                        r = h.getresponse()
                        return r.status, r.read().decode()
                    finally:
                        h.close()
                try:
                    status, root = get(addr.port, "/")
                    self.assertEqual(status, 200)
                    self.assertIn('id="modelSections"', root)
                    self.assertIn('id="modelCatalog"', root)
                    self.assertNotIn('target="_blank"', root)
                    self.assertIn('旧版对话记录（只读）', root)
                    for path in ("/", "/vault", "/model-lab", "/chat?history"):
                        status, body = get(control.server_port, path)
                        self.assertEqual(status, 200)
                        self.assertIn(f'href="http://{addr.netloc}/"', body)
                        self.assertNotIn(addr.fragment, body)
                    self.assertEqual(get(control.server_port, "/vault", {"Sec-Fetch-Site":"cross-site"})[0], 403)
                    self.assertEqual(get(addr.port, "/", {"Host":"invalid.example"})[0], 404)
                finally:
                    studio.shutdown()
                    thread.join()

    def test_remote_navigation_does_not_offer_old_chat_as_normal_entry(self):
        folder = Path(__file__).resolve().parents[1] / "cognitive_os"
        page = (folder / "remote_tools.html").read_bytes()
        for role in ("personal", "test"):
            html = _page_html("remote_tools.html", page, "fixture", role).decode()
            self.assertNotIn('href="/remote-chat"', html)
            self.assertIn('href="/">AI 工作台', html)
            self.assertIn('href="/remote-vault"', html)
            self.assertEqual('id="performanceLink" hidden' in html, role == "test")
