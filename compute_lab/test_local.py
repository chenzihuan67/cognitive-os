import unittest
from .local import compute, ROOT


class CPU(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(compute("difference", {"values":[37,9]}), 28)
        self.assertEqual(compute("sum", {"values":[1,-5,6]}), 2)
        self.assertEqual(compute("batch", {"values":[-2,6]}),
                         dict(total=4, count=2, min=-2, max=6))

    def test_text(self):
        text = "ERROR: a (test_a.C)\nFAIL: b (test_b.B)\nok\nok"
        self.assertEqual(compute("classify", dict(text=text))["counts"], {"test_a":1,"test_b":1})
        self.assertEqual(compute("compact", dict(text=text))["unique"], 3)
        self.assertEqual(compute("filter", dict(text=text, query="ok"))["count"], 2)
        self.assertTrue(compute("filter", dict(text="x\n"*21, query="x"))["truncated"])
        self.assertEqual(compute("search", dict(query="def work_once"))["hits"][0][0],"queue")

    def test_bad_input(self):
        for op, data in [("shell",{}),("sum",dict(values=[True])),("sum",dict(values=[0]*4097)),
                         ("filter",dict(text="a"*262145, query="a")),("search",dict(query="x",path=".."))]:
            with self.assertRaises(ValueError):
                compute(op,data)


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        import sys
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.skipTest("optional MCP SDK")
        opts = StdioServerParameters(command=sys.executable, args=["-B","-m","compute_lab.mcp_server"],cwd=ROOT)
        async with stdio_client(opts) as streams, ClientSession(*streams) as client:
            await client.initialize()
            self.assertEqual([t.name for t in (await client.list_tools()).tools],["cpu"])
            answer = await client.call_tool("cpu",dict(op="difference",data=dict(values=[37,9])))
            self.assertEqual(answer.structuredContent["result"],28)
            self.assertTrue((await client.call_tool("cpu",dict(op="run",data={}))).isError)
