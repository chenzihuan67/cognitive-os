from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, Request, digest
from cognitive_os.task_core.nodes import ACPStdioDriver, NodeRegistration, NodeRegistry, Principal
from init_instance import initialize


PEER = """
import json, os, pathlib, sys
mode, trace = sys.argv[1:]
def emit(**message):
    print(json.dumps(dict(jsonrpc="2.0", **message)), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    method, params = m["method"], m["params"]
    with open(trace, "a") as log:
        print(method, file=log)
    if method == "initialize":
        emit(id=1, result={"protocolVersion": 9 if mode == "version" else 1})
    elif method == "session/new":
        assert params == {"cwd": os.getcwd(), "mcpServers": []}
        emit(id=2, result={"sessionId": "peer-id"})
    elif method == "session/prompt":
        assert params["sessionId"] == "peer-id"
        if mode == "wait":
            continue
        if mode == "ambiguous":
            print('{"jsonrpc":"2.0","id":3,"result":{"stopReason":"cancelled","stopReason":"end_turn"}}', flush=True)
            break
        if mode == "partial":
            print('{"jsonrpc":"2.0","id":3,"result":{"stopReason":"end_turn"}}', end="", flush=True)
            break
        if mode == "mixed_response":
            emit(id=3, result={"stopReason":"end_turn"}, params={"sessionId":"other"})
            break
        if mode in ("mixed_update", "invalid_text", "valid_pair"):
            extra = {"result": {"stopReason":"cancelled"}} if mode == "mixed_update" else {}
            text = chr(0xd800) if mode == "invalid_text" else "🌱"
            emit(method="session/update", params={"sessionId":"peer-id", "update":{
                "sessionUpdate":"agent_message_chunk", "content":{"type":"text","text":text}}}, **extra)
        if mode == "mid_stream":
            emit(method="session/update", params={"sessionId":"peer-id", "update":{
                "sessionUpdate":"agent_message_chunk", "content":{"type":"text","text":"未完"}}})
            break
        if mode == "metadata":
            emit(method="session/update", params={"sessionId":"peer-id", "update":{
                "sessionUpdate":"agent_message_chunk", "content":{"type":"text","text":"片段"}},
                "_meta":{"usage":float("inf")}})
        for word in ["甲", "乙"]:
            emit(method="session/update", params={
                "sessionId": "wrong" if mode == "cross" else "peer-id",
                "update": {"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":word}}})
        emit(id=3, result={"stopReason":"end_turn"})
        if mode == "duplicate":
            emit(id=3, result={"stopReason":"end_turn"})
        if mode == "exit":
            os._exit(4)
    elif method == "session/cancel":
        assert "id" not in m and params == {"sessionId":"peer-id"}
        emit(id=3, result={"stopReason":"cancelled"})
"""


class Transport(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.trace = root / "methods"
        self.agent = root / "fixture.py"
        self.agent.write_text(PEER, encoding="utf-8")
        self.core = Core(initialize(root / "instance"), "owner", slots=2)
        self.core.workflow("owner", "flow", "p", "goal")
        pin = digest(PEER.encode())
        until = int(time.time()) + 120
        self.task = self.core.submit("owner", "r", Request(
            "flow", "cpu.digest.v1", "input", digest(b"example"), until))
        self.core.authorize("owner", self.task, "worker", pin, until)
        self.reg = NodeRegistry()
        self.reg.register_principal(Principal("p", "fixture"))
        self.reg.register_node(NodeRegistration("worker", "p", ("cpu.digest.v1",), "acp_stdio", pin))

    def execute(self, mode):
        driver = ACPStdioDriver(self.reg, "worker", [
            sys.executable, "-B", str(self.agent), mode, str(self.trace)], timeout=4)
        return driver.execute_task(self.core, self.task, input_bytes=b"example")

    def test_stream(self):
        status, data = self.execute("ok")
        self.assertEqual(status["state"], "review")
        self.assertEqual(json.loads(data)["text"], "甲乙")

    def rejected(self, mode):
        with self.assertRaises((ValueError, RuntimeError)):
            self.execute(mode)
        self.assertEqual(self.core.status("owner", self.task)["state"], "unknown")
        self.assertTrue(self.core.resources("owner"))

    def test_revoked_before_spawn_does_not_start_peer(self):
        from unittest.mock import patch
        with patch.object(self.core, "dispatch_current", return_value=False), \
                patch("asyncio.create_subprocess_exec") as launch:
            with self.assertRaises(PermissionError):
                self.execute("ok")
            launch.assert_not_called()
        self.assertFalse(self.trace.exists())
        self.assertEqual(self.core.status("owner", self.task)["state"], "unknown")
        self.assertTrue(self.core.resources("owner"))

    def test_cancel_after_initialization_blocks_remote_session(self):
        from unittest.mock import patch
        import asyncio
        from cognitive_os.task_core import offline_receipts
        spawn = asyncio.create_subprocess_exec
        writes = []

        async def track_writes(*args, **kwargs):
            process = await spawn(*args, **kwargs)
            send = process.stdin.write

            def track(frame):
                writes.append(json.loads(frame)["method"])
                return send(frame)

            process.stdin.write = track
            return process

        decode = offline_receipts.decode_frame

        def cancel_on_initialize(line):
            response = decode(line)
            if response.get("id") == 1:
                self.core.cancel("owner", self.task)
            return response

        with patch.object(offline_receipts, "decode_frame", side_effect=cancel_on_initialize), \
                patch.object(asyncio, "create_subprocess_exec", side_effect=track_writes):
            with self.assertRaises(PermissionError):
                self.execute("ok")
        self.assertEqual(writes, ["initialize"])
        self.assertEqual(self.trace.read_text().splitlines(), ["initialize"])
        self.assertEqual(self.core.status("owner", self.task)["state"], "cancel_requested")
        self.assertTrue(self.core.resources("owner"))

    def test_version_prevents_prompt(self):
        self.rejected("version")
        self.assertEqual(self.trace.read_text().splitlines(), ["initialize"])

    def test_response_with_notification_params(self):
        self.rejected("mixed_response")

    def test_update_with_result(self):
        self.rejected("mixed_update")

    def test_incomplete_unicode_character(self):
        self.rejected("invalid_text")

    def test_valid_unicode_pair(self):
        status, data = self.execute("valid_pair")
        self.assertEqual(status["state"], "review")
        self.assertEqual(json.loads(data)["text"], "🌱甲乙")

    def test_cross_session(self):
        self.rejected("cross")

    def test_duplicate(self):
        self.rejected("duplicate")

    def test_ambiguous_final_state_is_not_a_receipt(self):
        self.rejected("ambiguous")

    def test_missing_final_delimiter_is_not_a_receipt(self):
        self.rejected("partial")

    def test_drop_after_chunk_retains_lease(self):
        self.rejected("mid_stream")

    def test_nonfinite_notification_metadata(self):
        self.rejected("metadata")

    def test_abnormal_exit_after_response(self):
        self.rejected("exit")

    def test_timeout_sends_cancel_once_but_cannot_release_the_attempt(self):
        driver = ACPStdioDriver(self.reg, "worker", [
            sys.executable, "-B", str(self.agent), "wait", str(self.trace)], timeout=2)
        with self.assertRaises(TimeoutError):
            driver.execute_task(self.core, self.task, input_bytes=b"example")
        self.assertEqual(self.trace.read_text().splitlines(),
                         ["initialize", "session/new", "session/prompt", "session/cancel"])
        self.assertEqual(self.core.status("owner", self.task)["state"], "unknown")
        self.assertTrue(self.core.resources("owner"))
        self.assertNotIn("driver_completed", [r[2] for r in self.core.events("owner", self.task)])

    def test_cancel_notification_is_not_stop_evidence(self):
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.execute, "wait")
            for _ in range(150):
                if self.trace.exists() and "session/prompt" in self.trace.read_text():
                    break
                time.sleep(.01)
            self.core.cancel("owner", self.task)
            with self.assertRaises(PermissionError):
                job.result(timeout=5)
        self.assertIn("session/cancel", self.trace.read_text())
        self.assertEqual(self.core.status("owner", self.task)["state"], "cancel_requested")
        self.assertTrue(self.core.resources("owner"))
