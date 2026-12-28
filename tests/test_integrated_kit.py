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
            self.assertEqual(len(list(check(Path(tmp).resolve()))), 3)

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
