"""Second real agent framework, separate environment, fixed synthetic model."""
from importlib.metadata import PackageNotFoundError, version
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from cognitive_os.butler.agents_candidate import PIN, MCP_PIN, sdk, compare, BrokerChannel, execute


def installed():
    try:
        return version("openai-agents") == PIN and version("mcp") == MCP_PIN
    except PackageNotFoundError:
        return False


class OptionalAgentsBoundary(unittest.TestCase):
    def test_incompatible_mcp_rejected(self):
        with patch("cognitive_os.butler.agents_candidate.version",
                   side_effect=lambda package: PIN if package == "openai-agents" else "1.29.0"):
            with self.assertRaisesRegex(ValueError, "unqualified candidate MCP"):
                sdk()

    def test_startup_does_not_import_sdk(self):
        subprocess.run([sys.executable, "-c", "import sys; import cognitive_os.butler.__main__; "
                        "assert 'agents' not in sys.modules"], timeout=20, check=True)


@unittest.skipUnless(installed(), "separate Agents SDK environment not installed")
class AgentsComparison(unittest.TestCase):
    def test_full_differential(self):
        result = compare("both")
        self.assertTrue(result["passed"])
        self.assertEqual(result["mcp_version"], MCP_PIN)
        self.assertEqual([r["transport"] for r in result["comparisons"]], ["loopback", "mcp"])
        for row in result["comparisons"]:
            self.assertTrue(row["matched"] and row["multistep"]["owner_review_separate"])
            self.assertEqual((row["cases"], row["broker_calls"], row["tool_count"]), (6, 23, 9))
            self.assertEqual(row["multistep"]["broker_calls"], 5)
        self.assertFalse(result["inference"])
        self.assertFalse(result["os_isolation_verified"])

    def test_no_parent_nonlocal_socket_or_dns(self):
        code = """
import sys, json
blocked = []
def guard(event, args):
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            blocked.append(event)
            raise AssertionError("nonlocal connect")
    if event == "socket.getaddrinfo" and args[0] not in (None, "127.0.0.1", "::1", "localhost"):
        blocked.append(event)
        raise AssertionError("nonlocal DNS")
sys.addaudithook(guard)
from cognitive_os.butler.agents_candidate import compare
result=compare("loopback")
assert not blocked
print(json.dumps(result))
"""
        proc = subprocess.run([sys.executable, "-c", code], timeout=90,
                              capture_output=True, text=True, check=True)
        self.assertTrue(json.loads(proc.stdout)["passed"])


@unittest.skipUnless(installed(), "separate Agents SDK environment not installed")
class AgentsNegatives(unittest.IsolatedAsyncioTestCase):
    async def test_unlisted_tool_not_dispatched(self):
        from agents.exceptions import ModelBehaviorError
        calls = []
        async def invoke(name, args):
            calls.append(name)
            return {}
        channel = BrokerChannel(invoke, 1)
        with self.assertRaises(ModelBehaviorError):
            await execute(channel, lambda _: ("shell", {}), turns=2)
        self.assertFalse(calls)

    async def test_budget_before_second_call(self):
        calls = []
        async def invoke(name, args):
            calls.append(name)
            return {"observed": True}
        channel = BrokerChannel(invoke, 1)
        from agents.exceptions import UserError
        with self.assertRaisesRegex(UserError, "framework dispatch budget"):
            await execute(channel, lambda _: ("system_status", {}), turns=3)
        self.assertEqual(calls, ["system_status"])

    async def test_unknown_not_retried(self):
        calls = []
        async def invoke(name, args):
            calls.append(name)
            raise OSError("fixture lost receipt")
        channel = BrokerChannel(invoke, 2)
        from agents.exceptions import UserError
        with self.assertRaisesRegex(UserError, "inspect owner receipt"):
            await execute(channel, lambda _: ("system_status", {}), turns=3)
        self.assertEqual(calls, ["system_status"])
        self.assertEqual(channel.receipts, [])

    async def test_text_never_becomes_receipt(self):
        async def invoke(name, args):
            self.fail("unexpected dispatch")
        channel = BrokerChannel(invoke, 1)
        result = await execute(channel, lambda _: None, turns=1, final="accepted")
        self.assertEqual(result.final_output, "accepted")
        self.assertFalse(channel.receipts)


if __name__ == "__main__":
    unittest.main()
