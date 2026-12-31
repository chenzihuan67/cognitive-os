import unittest

from compute_lab.local import ROOT, compute

WINDOWS_LOG = "ERROR test_alpha\nFAIL test_beta\nWARNING low_vram\nERROR test_gamma"
EXPECTED = {
    "total": 4,
    "counts": {"ERROR": 2, "FAIL": 1, "WARNING": 1},
    "truncated": False,
}


class CPU(unittest.TestCase):
    def test_windows_classification(self):
        self.assertEqual(compute("classify", {"text": WINDOWS_LOG}), EXPECTED)
        result = compute(
            "classify",
            {
                "text": "FAILURE x\nFAILED (errors=1)\nFAIL\tx\nFAIL: x (mod.C)\nWARNING: y"
            },
        )
        self.assertEqual(result["counts"], {"FAIL": 1, "mod": 1, "WARNING": 1})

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
            classified = await client.call_tool(
                "cpu", {"op": "classify", "data": {"text": WINDOWS_LOG}}
            )
            self.assertEqual(classified.structuredContent["result"], EXPECTED)
            group = await client.call_tool(
                "cpu",
                {
                    "op": "bundle",
                    "data": {
                        "tasks": [
                            {"op": "difference", "data": {"values": [37, 9]}},
                            {"op": "classify", "data": {"text": WINDOWS_LOG}},
                        ]
                    },
                },
            )
            self.assertEqual(
                [i["value"] for i in group.structuredContent["result"]["results"]],
                [28, EXPECTED],
            )
            denied = await client.call_tool(
                "cpu",
                {"op": "bundle", "data": {"tasks": [{"op": "tests", "data": {}}]}},
            )
            self.assertTrue(denied.isError)
            self.assertTrue(
                (await client.call_tool("cpu", {"op": "run", "data": {}})).isError
            )


class Pair(unittest.TestCase):
    def setUp(self):
        self.a = {
            "conversation_id": "first",
            "status": "SUCCESS",
            "response": '{"test_file_layout":4,"test_merged_layout":7}',
            "usage": {"total_tokens": 500},
        }
        self.b = {**self.a, "conversation_id": "second", "usage": {"total_tokens": 550}}
        self.notes = {
            "same_account_model_settings": True,
            "no_concurrent_usage": True,
            "A": {"tools": []},
            "B": {"tools": ["cos_cpu/cpu:layout_report"]},
        }

    def test_no_inferred_quota(self):
        from compute_lab.pair import compare, prompts

        self.assertEqual(prompts()["A"].count("ERROR:"), 11)
        self.assertNotIn("test_file_layout", prompts()["B"])
        result = compare(self.a, self.b, self.notes)
        self.assertTrue(result["both_correct"])
        self.assertEqual(result["A_minus_B"]["total_tokens"], -50)
        self.assertIsNone(result["A_minus_B"]["quota_used_pp"])

    def test_wrong_answer_and_reset(self):
        from compute_lab.pair import compare

        self.notes["A"]["remaining_percent"] = [3, 98]
        self.notes["B"]["remaining_percent"] = [98, 96]
        result = compare(self.a, {**self.b, "response": "{}"}, self.notes)
        self.assertFalse(result["both_correct"])
        self.assertIsNone(result["A"]["quota_used_pp"])
        self.assertEqual(result["B"]["quota_used_pp"], 2)

    def test_invalid_pairs(self):
        from compute_lab.pair import compare

        for record in [
            self.a,
            {**self.b, "denied_actions": ["McpTool"]},
            {**self.b, "status": "ERROR"},
        ]:
            with self.assertRaises(ValueError):
                compare(self.a, record, self.notes)
        self.notes["B"]["tools"] = []
        with self.assertRaises(ValueError):
            compare(self.a, self.b, self.notes)

    def test_observed_gap_and_cache(self):
        from compute_lab.pair import compare

        self.notes.update(order="BA")
        self.notes["B"]["remaining_percent"] = [86, 85]
        self.notes["A"]["remaining_percent"] = [84, 84]
        self.b["usage"]["cache_read_tokens"] = 31
        self.a["usage"]["cache_read_tokens"] = 0
        result = compare(self.a, self.b, self.notes)
        self.assertEqual(result["display_gap_pp"], 1)
        self.assertEqual(result["display_delta_A_minus_B_pp"], -1)
        self.assertIsNone(result["A_minus_B"]["quota_used_pp"])
        self.assertFalse(result["quota_attributable"])
        self.assertTrue(result["cache_read_differs"])
        self.assertEqual(result["A_minus_B"]["total_tokens"], -50)

    def test_conflicting_envelope(self):
        from compute_lab.pair import compare

        report = compare(self.a, {**self.b, "structured_output": {}}, self.notes)
        self.assertTrue(report["receipt_conflict"])
        self.assertFalse(report["both_correct"])

    def test_scale(self):
        from compute_lab.pair import expected, offline, prompts

        report = offline()
        self.assertEqual(
            [item["rows"] for item in report["samples"]], [11, 110, 550, 1100]
        )
        self.assertEqual(prompts(550)["A"].count("ERROR:"), 550)
        self.assertIn('"rows":550', prompts(550)["B"])
        self.assertEqual(
            expected(1100), {"test_file_layout": 400, "test_merged_layout": 700}
        )
        for rows in (True, "11", 0, 11.0, 1000000):
            with self.assertRaises(ValueError):
                compute("layout_report", {"rows": rows})
