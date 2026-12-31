from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from cognitive_os.adapters.commercial import Route, Text
from mini_center.workspace import _publish_closed
from studio_kit.start import check


class Kit(unittest.TestCase):
    def test_isolated_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            steps = list(check(Path(tmp).resolve()))
            self.assertIn("升级与回退演练", steps[-1])
            self.assertIn("停教后建议消失", steps[-2])
            self.assertEqual(len(steps), 5)

    def test_closed_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.zip"
            def abort(link):
                raise ValueError()
            with self.assertRaises(ValueError):
                _publish_closed(path, b"old", abort)
            self.assertFalse(path.exists())
            _publish_closed(path, b"new", lambda link: link())
            self.assertEqual(path.read_bytes(), b"new")


class Commercial(unittest.TestCase):
    def adapter(self, exchange, permission=(9, 0), protocol="chat", clock=lambda: 1):
        return Text(Route("synthetic", protocol, "demo"), exchange=exchange,
                    permit=lambda *_: permission, clock=clock)

    def test_default_and_unverified_cost(self):
        send = Mock()
        with self.assertRaises(PermissionError):
            Text(Route("synthetic", "chat", "demo")).generate_text("demo", "test")
        for permission in (None, (9, None), (9, 100), (9, False), (1, 0), (999, 0)):
            with self.assertRaises(PermissionError):
                self.adapter(send, permission).generate_text("demo", "test")
        send.assert_not_called()

    def test_interchange(self):
        for protocol, reply in [
            ("chat", dict(choices=[dict(finish_reason="stop", message=dict(role="assistant", content="28"))])),
            ("messages", dict(type="message", stop_reason="end_turn", role="assistant",
                              content=[dict(type="text", text="28")]))]:
            send = Mock(return_value=dict(model="demo", **reply))
            client = self.adapter(send, protocol=protocol)
            self.assertEqual(client.generate_text("demo", "37-9")["response"], "28")
            self.assertEqual(send.call_args.args[1]["messages"], [dict(role="user", content="37-9")])
            with self.assertRaises(PermissionError):
                client.generate_text("demo", "37-9")
            send.assert_called_once()

    def test_no_retry_or_leak(self):
        send = Mock(side_effect=TimeoutError("synthetic-secret"))
        client = self.adapter(send)
        with self.assertRaisesRegex(RuntimeError, "^outcome unknown; no automatic retry$"):
            client.generate_text("demo", "test")
        with self.assertRaises(PermissionError):
            client.generate_text("demo", "test")
        send.assert_called_once()

    def test_no_late_or_wrong_delivery(self):
        reply = dict(model="demo", choices=[dict(finish_reason="stop", message=dict(role="assistant", content="28"))])
        for result, end in [(reply, 9), (dict(reply, model="other"), 2), (dict(reply, error="private"), 3)]:
            with self.assertRaisesRegex(ValueError, "^response withheld$"):
                self.adapter(Mock(return_value=result), clock=iter([1, end]).__next__).generate_text("demo", "test")


class Proposal(unittest.TestCase):
    def test_no_write_or_authority(self):
        from mini_center.proposal import request
        raw = '{"current":[0,"booking","jade"],"template":"catalog","color":"blue"}'
        plan = request(raw)
        self.assertEqual(plan["proposed"], (1, "catalog", "blue"))
        self.assertEqual(set(plan["targets"]), {"wechat", "douyin"})
        for bad in ('"path":"x"', '"command":"run"', '"color":"jade"', '"allow":true'):
            with self.assertRaises(ValueError):
                request(raw[:-1] + "," + bad + "}")


class Portable(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch("tempfile.gettempdir", return_value=temp.name))

    def test_rollback_keeps_source_and_history(self):
        from mini_center import resume, workspace
        original = workspace.create(("wechat",))
        with workspace.reopen(original) as (desk, slots):
            for i in range(21):
                desk.save(slots[0], i, "catalog", ("jade", "blue")[i % 2])
            desk.packs.change("disable", "wechat")
            code = resume.checkpoint(desk, slots)
            desk.save(slots[0], 21, "booking", "blue")
        replica = resume.restore(code)
        with workspace.reopen(replica) as (copy, fresh):
            self.assertFalse(set(fresh) & set(slots))
            self.assertEqual(code, resume.checkpoint(copy, fresh))
            self.assertEqual(copy.packs.status(), {"wechat": "disabled", "douyin": "absent"})
            self.assertEqual(copy.version(fresh[0]), (21, "catalog", "jade"))
        with workspace.reopen(original) as (desk, slots):
            self.assertEqual(desk.version(slots[0]), (22, "booking", "blue"))

    def test_reject_before_create(self):
        from mini_center import resume, workspace
        from unittest.mock import patch
        with workspace.reopen(workspace.create(())) as (desk, slots):
            code = resume.checkpoint(desk, slots)
        with patch.object(workspace, "create") as create:
            for raw in ("", code.replace(".00.", ".20."), code + "x", "../" + code):
                with self.assertRaises(ValueError):
                    resume.restore(raw)
            create.assert_not_called()

    def test_missing_table_no_implicit_repair(self):
        from mini_center import workspace
        handle = workspace.create()
        with workspace.reopen(handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("ALTER TABLE mini_heads RENAME TO hidden_heads")
        with self.assertRaises(ValueError), workspace.reopen(handle):
            self.fail()
        with desk.packs.transaction() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='mini_heads'").fetchone())

    def test_reopened_loopback_offer_is_one_use(self):
        from http.client import HTTPConnection
        import json
        from urllib.parse import urlsplit
        from mini_center import resume, workspace
        key = workspace.create(("wechat",))
        with workspace.reopen(key) as (desk, slots):
            desk.allow(slots[0], "wechat", 120)
        with workspace.reopen(key) as (desk, slots), resume.local_page(desk.app) as url:
            self.assertFalse(hasattr(desk.app, "assets"))
            parts = urlsplit(url)
            self.assertEqual(parts.hostname, "127.0.0.1")
            def call(action, args=None):
                conn = HTTPConnection(parts.hostname, parts.port, timeout=3)
                try:
                    conn.request("POST", "/api", json.dumps({"action": action, "args": args or {}}),
                                 {"X-Session": parts.fragment, "Origin": "http://" + parts.netloc,
                                  "Content-Type": "application/json"})
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()
            desk.app.selection = "1", slots[0]
            self.assertEqual(call("snapshot")[1]["mini_offers"], [])
            self.assertEqual(call("allow")[0], 400)
            desk.allow(slots[0], "wechat", 120)
            offer, = call("snapshot")[1]["mini_offers"]
            self.assertEqual(call("miniExport", offer)[1]["sha256"], offer["sha256"])
            with self.assertRaises(ValueError):
                workspace.export(desk, slots[0], "1", "wechat")
