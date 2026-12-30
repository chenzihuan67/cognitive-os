"""Synthetic, no network, model or project."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from unittest.mock import Mock

from cognitive_os.adapters.commercial import Approval, Route
from mini_center.advice import prompt, suggest
from mini_center.proposal import preview


BASE = (42, "booking", "jade")
ROUTE = Route("fixture", "responses", "demo", 96)
REQUEST = prompt(BASE)
GOOD = '{"template":"catalog","color":"blue"}'


def reply(text=GOOD):
    return dict(model="demo", status="completed", output=[
        dict(type="message", role="assistant", status="completed",
             content=[dict(type="output_text", text=text)])])


def approve(exchange, **changes):
    policy = dict(exchange=exchange, clock=lambda: 1, deadline=10, cost_source="api", max_extra=0)
    policy.update(changes)
    return Approval(ROUTE, REQUEST, **policy)


class CommercialAdvice(unittest.TestCase):
    def test_cost_and_default(self):
        transport = Mock()
        with self.assertRaises(PermissionError):
            suggest(BASE, ROUTE)
        for source, cost in [("cli", 0), ("subscription", 0), (None, 0), ("api", None),
                             ("api", False), ("api", 1), ("api", -1)]:
            with self.assertRaises(PermissionError):
                approve(transport, cost_source=source, max_extra=cost)
        transport.assert_not_called()

    def test_bound_and_static(self):
        send = Mock(return_value=reply())
        permit = approve(send)
        for other in (Route("other","responses","demo",96), Route("fixture","chat","demo",96),
                      Route("fixture","responses","new",96), Route("fixture","responses","demo",99)):
            with self.assertRaises(PermissionError):
                suggest(BASE, other, permit)
        with self.assertRaises(PermissionError):
            suggest((42, "booking", "blue"), ROUTE, permit)
        self.assertEqual(suggest(BASE, ROUTE, permit), preview(BASE, "catalog", "blue"))
        self.assertNotIn("42", REQUEST)
        send.assert_called_once_with(ROUTE, dict(model="demo", input=REQUEST,
                                                max_output_tokens=96, store=False), 10)
        self.assertEqual(permit.state, "delivered")

    def test_parallel_and_revoke(self):
        for revoke in (False, True):
            entered, release = Event(), Event()
            def exchange(*_):
                entered.set()
                release.wait(5)
                return reply()
            send = Mock(side_effect=exchange)
            permit = approve(send)
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(suggest, BASE, ROUTE, permit)
                try:
                    self.assertTrue(entered.wait(3))
                    with self.assertRaises(PermissionError):
                        suggest(BASE, ROUTE, permit)
                    if revoke:
                        permit.revoke()
                finally:
                    release.set()
                if revoke:
                    with self.assertRaisesRegex(ValueError, "withheld"):
                        future.result()
                    self.assertEqual(permit.state, "revoked")
                else:
                    self.assertEqual(future.result()["proposed"], (43, "catalog", "blue"))
            send.assert_called_once()

    def test_unknown_no_retry(self):
        send = Mock(side_effect=TimeoutError("private"))
        permit = approve(send)
        with self.assertRaisesRegex(RuntimeError, "unknown"):
            suggest(BASE, ROUTE, permit)
        self.assertEqual(permit.state, "unknown")
        with self.assertRaises(PermissionError):
            suggest(BASE, ROUTE, permit)
        send.assert_called_once()

    def test_stop_before_dispatch(self):
        for reason in ("expired", "revoked"):
            now = [1]
            send = Mock()
            permit = approve(send, clock=lambda: now[0])
            if reason == "expired":
                now[0] = 10
            else:
                permit.revoke()
            with self.assertRaises(PermissionError):
                suggest(BASE, ROUTE, permit)
            self.assertEqual(permit.state, reason)
            send.assert_not_called()

    def test_tool_items_and_partial(self):
        tool, partial, wrong = reply(), reply(), reply()
        tool["output"].append({"type":"function_call"})
        partial["status"] = "incomplete"
        wrong["model"] = "other"
        for response in (tool, partial, wrong):
            permit = approve(Mock(return_value=response))
            with self.assertRaisesRegex(ValueError, "withheld"):
                suggest(BASE, ROUTE, permit)
            self.assertEqual(permit.state, "withheld")

    def test_only_template_and_color(self):
        for text in [GOOD[:-1]+',"command":"run"}', GOOD[:-1]+',"color":"jade"}',
                     GOOD.replace("catalog", "private"), '{"template":"booking","color":"jade"}',
                     GOOD[:-1]+',"allow":true}', "text", GOOD+" "*257]:
            permit = approve(Mock(return_value=reply(text)))
            with self.assertRaisesRegex(ValueError, "^invalid advice$"):
                suggest(BASE, ROUTE, permit)
