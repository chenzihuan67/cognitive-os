import unittest

from compute_lab.local import ROOT, compute


class CPU(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(compute("difference", {"values": [37, 9]}), 28)
        self.assertEqual(compute("sum", {"values": [1, -5, 6]}), 2)
        self.assertEqual(
            compute("batch", {"values": [-2, 6]}),
            {"total": 4, "count": 2, "min": -2, "max": 6},
        )

    def test_text(self):
        text = "ERROR: a (test_a.C)\nFAIL: b (test_b.B)\nok\nok"
        self.assertEqual(
            compute("classify", {"text": text})["counts"], {"test_a": 1, "test_b": 1}
        )
        self.assertEqual(compute("compact", {"text": text})["unique"], 3)
        self.assertEqual(compute("filter", {"text": text, "query": "ok"})["count"], 2)
        self.assertTrue(
            compute("filter", {"text": "x\n" * 21, "query": "x"})["truncated"]
        )
        self.assertEqual(
            compute("search", {"query": "def work_once"})["hits"][0][0], "queue"
        )

    def test_bad_input(self):
        for op, data in [
            ("shell", {}),
            ("sum", {"values": [True]}),
            ("sum", {"values": [0] * 4097}),
            ("filter", {"text": "a" * 262145, "query": "a"}),
            ("search", {"query": "x", "path": ".."}),
        ]:
            with self.assertRaises(ValueError):
                compute(op, data)


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        await self.session(False)

    async def test_trusted_suite(self):
        await self.session(True)

    async def session(self, trusted):
        import sys

        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.skipTest("optional MCP SDK")
        opts = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-m", "compute_lab.mcp_server"],
            cwd=ROOT,
            env={"COS_TRUSTED_TESTS": "1" if trusted else "0"},
        )
        async with stdio_client(opts) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = [t.name for t in (await client.list_tools()).tools]
            if trusted:
                self.assertIn("regression", tools)
                result = await client.call_tool("regression", {})
                self.assertEqual(
                    result.structuredContent, {"status": "ok", "errors": 0}
                )
                return
            self.assertEqual(tools, ["cpu"])
            answer = await client.call_tool(
                "cpu", {"op": "difference", "data": {"values": [37, 9]}}
            )
            self.assertEqual(answer.structuredContent["result"], 28)
            self.assertTrue(
                (await client.call_tool("cpu", {"op": "run", "data": {}})).isError
            )
