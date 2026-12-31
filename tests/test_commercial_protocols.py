"""Only in-memory protocol fixtures. No client or service is configured."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch

from cognitive_os.adapters.commercial import Approval, Codec, Route, Text
from mini_center import advice
from mini_center.proposal import preview

BASE = (0, "booking", "jade")
PROMPT = advice.prompt(BASE)
ANSWER = '{"template":"catalog","color":"blue"}'
ROUTE = Route("sample", "chat", "demo", 128)
OTHER = Route("another", "local_v1", "demo", 128)
CODEC = Codec("local_v1", "completion",
              lambda route, text: dict(question=text, model=route.model, limit=route.limit),
              lambda route, reply: reply["answer"] if reply["model"] == route.model else None)


def allow(send, route=ROUTE, **options):
    params = dict(clock=lambda: 1, deadline=10, cost_source="api", max_extra=0)
    params.update(options)
    return Approval(route, PROMPT, exchange=send, **params)


def replies():
    return {
        "chat": dict(model="demo", choices=[dict(finish_reason="stop",
                     message=dict(role="assistant", content=ANSWER))]),
        "messages": dict(model="demo", type="message", role="assistant", stop_reason="end_turn",
                         content=[dict(type="text", text=ANSWER)]),
        "responses": dict(model="demo", status="completed", output=[
            dict(type="message", role="assistant", status="completed",
                 content=[dict(type="output_text", text=ANSWER)])]),
    }


class Receipts(unittest.TestCase):
    def test_expiry_before_transport_is_not_unknown(self):
        for times in ([1, 10], [1, 1, 10], [1, 1, 1, 10]):
            with self.subTest(ticks=times):
                send = Mock()
                permit = allow(send, clock=iter(times).__next__)
                with self.assertRaises(PermissionError):
                    advice.suggest(BASE, ROUTE, permit)
                self.assertEqual(permit.receipt(), dict(state="expired", dispatched=False,
                                                       capability="completion"))
                with self.assertRaises(PermissionError):
                    advice.suggest(BASE, ROUTE, permit)
                send.assert_not_called()

    def test_transport_exception_is_unknown_even_for_permission_error(self):
        for error in (PermissionError("fixture"), TimeoutError("fixture"), ValueError("fixture")):
            send = Mock(side_effect=error)
            permit = allow(send)
            with self.assertRaisesRegex(RuntimeError, "^outcome unknown; no automatic retry$"):
                advice.suggest(BASE, ROUTE, permit)
            self.assertEqual(permit.receipt(), dict(state="unknown", dispatched=True,
                                                   capability="completion"))
            with self.assertRaises(PermissionError):
                advice.suggest(BASE, ROUTE, permit)
            send.assert_called_once()

    def test_revocation_during_encoding_never_enters_transport(self):
        entered, release = Event(), Event()

        def encode(route, text):
            entered.set()
            release.wait(5)
            return CODEC.encode(route, text)

        send = Mock()
        permit = allow(send, OTHER, codec=Codec(OTHER.protocol, "completion", encode, CODEC.decode))
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(advice.suggest, BASE, OTHER, permit)
            try:
                self.assertTrue(entered.wait(3))
                self.assertFalse(permit.receipt()["dispatched"])
                permit.revoke()
            finally:
                release.set()
            with self.assertRaises(PermissionError):
                result.result()
        self.assertEqual(permit.receipt(), dict(state="revoked", dispatched=False, capability="completion"))
        send.assert_not_called()

    def test_revocation_after_handoff_never_describes_unsent(self):
        def exchange(*_):
            self.assertEqual(permit.receipt(), dict(state="in_progress", dispatched=True,
                                                    capability="completion"))
            permit.revoke()
            return replies()["chat"]

        permit = allow(exchange)
        with self.assertRaisesRegex(ValueError, "withheld"):
            advice.suggest(BASE, ROUTE, permit)
        self.assertEqual(permit.receipt(), dict(state="revoked", dispatched=True, capability="completion"))

    def test_all_protocols_reject_error_even_when_empty(self):
        for protocol, reply in replies().items():
            route = Route("sample", protocol, "demo")
            for error in ({}, False, "", 0, [], {"message": "untrusted"}):
                with self.subTest(protocol=protocol, error=error):
                    send = Mock(return_value=dict(reply, error=error))
                    permit = allow(send, route)
                    with self.assertRaisesRegex(ValueError, "^response withheld$"):
                        advice.suggest(BASE, route, permit)
                    self.assertEqual(permit.state, "withheld")
                    self.assertTrue(permit.receipt()["dispatched"])
                    send.assert_called_once()
            ok = allow(Mock(return_value=dict(reply, error=None)), route)
            self.assertEqual(advice.suggest(BASE, route, ok), preview(BASE, "catalog", "blue"))

    def test_chat_rejects_malformed_tool_or_refusal_fields(self):
        for field, value in (("refusal", ""), ("tool_calls", {}), ("function_call", {})):
            reply = replies()["chat"]
            reply["choices"][0]["message"][field] = value
            with self.assertRaisesRegex(ValueError, "withheld"):
                advice.suggest(BASE, ROUTE, allow(Mock(return_value=reply)))

    def test_text_delivery_does_not_mean_advice_is_valid(self):
        send = Mock(return_value=dict(model="demo", answer='{"command":"untrusted"}'))
        permit = allow(send, OTHER, codec=CODEC)
        with self.assertRaisesRegex(ValueError, "^invalid advice$"):
            advice.suggest(BASE, OTHER, permit)
        self.assertEqual(permit.state, "delivered")
        self.assertNotIn("untrusted", json.dumps(permit.receipt()))


class Protocols(unittest.TestCase):
    def test_explicit_host_codec_still_requires_unused_matching_approval(self):
        send = Mock(return_value=dict(model="demo", answer=ANSWER))
        permit = allow(send, OTHER, codec=CODEC)
        with self.assertRaises(PermissionError):
            advice.suggest(BASE, ROUTE, permit)
        self.assertEqual(permit.state, "ready")
        self.assertEqual(advice.suggest(BASE, OTHER, permit), preview(BASE, "catalog", "blue"))
        permit.receipt()["state"] = "ready"
        with self.assertRaises(PermissionError):
            advice.suggest(BASE, OTHER, permit)
        send.assert_called_once_with(OTHER, dict(question=PROMPT, model="demo", limit=128), 10)
        self.assertEqual(permit.receipt(), dict(state="delivered", dispatched=True, capability="completion"))

    def test_protocol_must_be_known_or_bound_to_host(self):
        send = Mock()
        for route, codec in ((ROUTE, CODEC), (OTHER, None), (OTHER, {"protocol": "local_v1"})):
            with self.assertRaises(ValueError):
                allow(send, route, codec=codec)
        for name, capability in (("chat", "completion"), ("local_v1", "tools"),
                                  ("../external", "completion")):
            with self.assertRaises(ValueError):
                Codec(name, capability, CODEC.encode, CODEC.decode)
        send.assert_not_called()

    def test_codec_implies_neither_cost_nor_permission(self):
        send = Mock()
        for source, cost in (("cli", 0), ("subscription", 0), ("api", 1), ("api", False)):
            with self.assertRaises(PermissionError):
                allow(send, OTHER, codec=CODEC, cost_source=source, max_extra=cost)
        client = Text(OTHER, exchange=send, codec=CODEC)
        self.assertEqual(client.describe("demo")["capabilities"], ["completion"])
        with self.assertRaises(PermissionError):
            client.generate_text("demo", PROMPT)
        send.assert_not_called()

    def test_failed_encoding_never_claims_delivery_or_retries(self):
        send = Mock()
        codec = Codec("local_v1", "completion", Mock(side_effect=ValueError("hidden")), CODEC.decode)
        permit = allow(send, OTHER, codec=codec)
        with self.assertRaisesRegex(PermissionError, "^no confirmed allowance$"):
            advice.suggest(BASE, OTHER, permit)
        self.assertFalse(permit.receipt()["dispatched"])
        self.assertEqual(permit.state, "withheld")
        send.assert_not_called()

    def test_offline_comparison_and_backwards_compatibility(self):
        with patch("socket.socket", side_effect=AssertionError("no transport")):
            original = advice.offline_check()
            result = advice.offline_check("all")
            self.assertEqual(set(original), {"mode", "plan"})
            self.assertEqual(original["plan"], result["plan"])
            self.assertEqual(set(result["protocols"]), set(replies()))
            for protocol in result["protocols"]:
                single = advice.offline_check(protocol)
                self.assertEqual(single["plan"], original["plan"])
                self.assertEqual(list(single["protocols"]), [protocol])
                self.assertEqual(single["external_requests"], 0)
                self.assertEqual(single["transport"], "memory")
            with self.assertRaises(ValueError):
                advice.offline_check("import")

    def test_offline_comparison_must_not_hide_a_different_valid_plan(self):
        check = advice._check_protocol

        def switch(current, protocol):
            plan, receipt = check(current, protocol)
            if protocol == "messages":
                plan = preview(current, "catalog", "blue")
            return plan, receipt

        with patch.object(advice, "_check_protocol", side_effect=switch):
            with self.assertRaisesRegex(ValueError, "^offline comparison failed$"):
                advice.offline_check("all")

    def test_text_and_approval_reject_cross_protocol_before_request(self):
        from cognitive_os.adapters.commercial import Chat, Messages, Responses
        from types import SimpleNamespace

        send, permit = Mock(), Mock()
        duck = SimpleNamespace(protocol="local_v1", capability="completion", encode=Mock(), decode=Mock())
        wrong = Route("sample", "custom", "demo", 128)
        for route, codec in [(ROUTE, Responses()), (ROUTE, Messages()), (ROUTE, Chat()),
                             (OTHER, duck), (OTHER, Responses()), (wrong, CODEC),
                             (SimpleNamespace(protocol="chat"), None)]:
            with self.subTest(route=route, codec=codec):
                with self.assertRaises(ValueError):
                    Text(route, exchange=send, permit=permit, codec=codec)
                with self.assertRaises(ValueError):
                    allow(send, route, codec=codec)
        permit.assert_not_called()
        send.assert_not_called()
        duck.encode.assert_not_called()
        duck.decode.assert_not_called()

    def test_direct_host_codec_is_one_use_for_matching_completion_only(self):
        send = Mock(return_value=dict(model="demo", answer=ANSWER))
        client = Text(OTHER, codec=CODEC, permit=lambda *_: (10, 0), clock=lambda: 1, exchange=send)
        self.assertEqual(client.generate_text("demo", PROMPT)["response"], ANSWER)
        with self.assertRaises(PermissionError):
            client.generate_text("demo", PROMPT)
        send.assert_called_once_with(OTHER, CODEC.encode(OTHER, PROMPT), 10)

    def test_offline_policy_check_rejects_dropped_binding_or_cost_check(self):
        from mini_center import advice_check

        with patch.object(advice_check, "Text", return_value=None):
            with self.assertRaisesRegex(ValueError, "accepted an invalid request"):
                advice.offline_check("all")
        original = advice_check.Approval

        def wrong_source(*args, **kwargs):
            if kwargs.get("cost_source") == "cli":
                kwargs["cost_source"] = "api"
            return original(*args, **kwargs)

        with patch.object(advice_check, "Approval", side_effect=wrong_source):
            with self.assertRaisesRegex(ValueError, "accepted an invalid request"):
                advice.offline_check("all")

    def test_offline_check_detects_unknown_misreported_as_delivered(self):
        original = Approval.receipt

        def wrong_state(grant):
            data = original(grant)
            if data["state"] == "unknown":
                data["state"] = "delivered"
            return data

        with patch.object(Approval, "receipt", wrong_state):
            with self.assertRaisesRegex(ValueError, "retried or misreported"):
                advice.offline_check("all")

    def test_offline_single_or_default_requires_a_real_delivery_flag(self):
        for dispatched in (0, 1, "true", False):
            for name in (None, "chat", "all"):
                with self.subTest(protocol=name, dispatched=dispatched):
                    result = preview(BASE, "booking3", "blue")
                    receipt = dict(state="delivered", dispatched=dispatched, capability="completion")
                    with patch.object(advice, "_check_protocol", return_value=(result, receipt)):
                        with self.assertRaisesRegex(ValueError, "^offline comparison failed$"):
                            advice.offline_check(name)
