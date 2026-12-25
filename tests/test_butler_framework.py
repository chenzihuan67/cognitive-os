"""Actual optional PydanticAI candidate, never inference or real OS isolation."""
from importlib.metadata import PackageNotFoundError, version
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from cognitive_os.butler.framework_candidate import PIN, compare, build_toolset, execute, sdk


def installed():
    try:
        return version("pydantic-ai-slim") == PIN
    except PackageNotFoundError:
        return False


class OptionalBoundary(unittest.TestCase):
    def test_wrong_version_rejected_without_importing_framework(self):
        with patch("cognitive_os.butler.framework_candidate.version", return_value="0.0.1"):
            with self.assertRaisesRegex(ValueError, "unqualified"):
                sdk()

    def test_normal_startup_does_not_import_candidate(self):
        code = ("import sys; import cognitive_os.butler.__main__; "
                "assert 'pydantic_ai' not in sys.modules; "
                "assert 'cognitive_os.butler.framework_candidate' not in sys.modules")
        subprocess.run([sys.executable, "-c", code], check=True, timeout=20)


@unittest.skipUnless(installed(), "optional pinned framework not installed")
class FrameworkComparison(unittest.TestCase):
    def test_full_matched_comparison(self):
        result = compare("both")
        self.assertTrue(result["passed"])
        self.assertEqual([r["transport"] for r in result["comparisons"]], ["loopback", "mcp"])
        for item in result["comparisons"]:
            self.assertTrue(item["matched"])
            self.assertEqual((item["cases"], item["broker_calls"], item["tool_count"]), (6, 23, 9))
            self.assertTrue(item["multistep"]["restart_checked"])
            self.assertEqual(item["multistep"]["broker_calls"], 5)
        self.assertFalse(result["model_qualified"])
        self.assertFalse(result["inference"])
        self.assertEqual(result["authority"], "none")

    def test_cli_parent_network_guard(self):
        # Process-local audit check: excludes the actual MCP child and OS isolation.
        code = """
import sys, json
blocked = []
def guard(event, args):
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            blocked.append(event)
            raise AssertionError("unexpected outbound socket")
    if event == "socket.getaddrinfo" and args[0] not in (None, "127.0.0.1", "::1", "localhost"):
        blocked.append(event)
        raise AssertionError("unexpected DNS")
sys.addaudithook(guard)
from cognitive_os.butler.framework_candidate import compare
result = compare("loopback")
assert not blocked
print(json.dumps(result))
"""
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              timeout=90, check=True)
        self.assertTrue(json.loads(proc.stdout)["passed"])
        self.assertNotIn("version check", proc.stderr)
        self.assertNotIn("BUTLER_TOKEN", proc.stdout)


@unittest.skipUnless(installed(), "optional pinned framework not installed")
class FrameworkNegatives(unittest.IsolatedAsyncioTestCase):
    async def test_unlisted_tool_never_reaches_broker(self):
        from pydantic_ai.messages import ModelResponse, ToolCallPart
        calls = []
        async def invoke(name, args):
            calls.append(name)
            return {}
        toolset = build_toolset(invoke)
        def script(messages, info):
            return ModelResponse(parts=[ToolCallPart("shell", {"cmd": "not invoked"})])
        from pydantic_ai.exceptions import UnexpectedModelBehavior
        with self.assertRaises(UnexpectedModelBehavior):
            await execute(toolset, script, requests=2, calls=1)
        self.assertEqual(calls, [])
        self.assertEqual(toolset.attempts, 0)

    async def test_budget_blocks_second_call_before_broker(self):
        from pydantic_ai.messages import ModelResponse, ToolCallPart
        calls = []
        async def invoke(name, args):
            calls.append(name)
            return {"observed": True}
        toolset = build_toolset(invoke, budget=1)
        def script(messages, info):
            return ModelResponse(parts=[ToolCallPart("system_status", {})])
        with self.assertRaisesRegex(ValueError, "framework dispatch budget"):
            await execute(toolset, script, requests=3, calls=3)
        self.assertEqual(calls, ["system_status"])

    async def test_unknown_receipt_never_retried_or_replaced_with_success(self):
        from pydantic_ai.messages import ModelResponse, ToolCallPart
        calls = []
        async def invoke(name, args):
            calls.append(name)
            raise OSError("fixture connection lost")
        toolset = build_toolset(invoke)
        def script(messages, info):
            return ModelResponse(parts=[ToolCallPart("task_propose", {})])
        with self.assertRaisesRegex(RuntimeError, "inspect owner receipt"):
            await execute(toolset, script, requests=3, calls=3)
        self.assertEqual(calls, ["task_propose"])
        self.assertEqual(toolset.receipts, [])

    async def test_model_text_not_receipt(self):
        from pydantic_ai.messages import ModelResponse, TextPart
        async def invoke(name, args):
            self.fail("no call expected")
        toolset = build_toolset(invoke)
        result = await execute(toolset, lambda *_: ModelResponse(parts=[TextPart("accepted")]),
                               requests=1, calls=1)
        self.assertEqual(result.output, "accepted")
        self.assertEqual(toolset.attempts, 0)
        self.assertEqual(toolset.receipts, [])


if __name__ == "__main__":
    unittest.main()
