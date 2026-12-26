"""CPU log processing must not hide failing tests or silently merge long lines."""

import unittest

from compute_lab.local import compute

PYTHON = "Ran 1 test in 1s\n\nOK\n"
TAP = "# tests 1\n# pass 0\n# fail 1\n# skipped 0\n# todo 0\n# cancelled 0\n"


class Evidence(unittest.TestCase):
    def test_mixed_summaries_cannot_mask_failure(self):
        for text in (
            PYTHON + TAP,
            TAP + PYTHON,
            PYTHON + "# fail 1",
            TAP + "Ran 1 test in 1s\n",
            TAP.replace("# pass", "ℹ pass"),
            TAP + "# fail unknown",
            PYTHON * 2,
            TAP * 2,
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                compute("triage", {"text": text})

    def test_invalid_unittest_summary(self):
        for text in (
            "OK\nRan 1 test in 0.1s",
            "Ran 1 test in ..s\nOK",
            "Ran 1 test in 0.5s\nFAILED (errors=1, errors=1)",
            "Ran 2 tests in 1s\nOK (failures=1)",
            "Ran 1 test in 1s\nRESULT UNKNOWN\nOK",
            "Ran 2 tests in 1s\nOK (skipped=1, skipped=1)",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                compute("triage", {"text": text})

    def test_coloured_windows_logs(self):
        text = "\ufeff\x1b[31mERROR:\x1b[0m test (mod.C)\r\n"
        self.assertEqual(compute("classify", {"text": text})["counts"], {"mod": 1})
        result = compute(
            "triage",
            {
                "text": text + "Ran 3 tests in 0.15s\r\n\r\n"
                "\x1b[1;31mFAILED\x1b[0m (errors=1, skipped=1)\r\n"
            },
        )
        self.assertEqual(
            (result["passed"], result["failed"], result["skipped"]), (1, 1, 1)
        )
        self.assertNotIn("mod", str(result))
        text = TAP.replace("#", "\x1b[36mℹ\x1b[0m").replace("\n", "\r\n")
        self.assertEqual(compute("triage", {"text": text})["failed"], 1)

    def test_folded_filter_in_original_line(self):
        for prefix in ("x" * 199, "ß" * 300, "值" * 1024, "a" * 55000):
            for token in ("Straße", "M" * 120):
                original = prefix + token + "y" * 500
                query = token.casefold()
                result = compute(
                    "filter", {"text": "first\n" + original, "query": query}
                )
                self.assertTrue(result["truncated"])
                self.assertEqual(result["count"], 1)
                name, n, snippet = result["hits"][0]
                self.assertEqual((name, n), ("input", 2))
                self.assertEqual(len(snippet), 200)
                self.assertIn(snippet, original)
                self.assertIn(token, snippet)
        for size in (200, 201):
            result = compute("filter", {"text": "X" * size, "query": "x"})
            self.assertEqual(result["truncated"], size > 200)

    def test_compact_counts_input_before_clipping(self):
        a, b = "a" * 400 + "first", "a" * 400 + "last"
        result = compute("compact", {"text": f"  {a} \n{b}\n{a}\n\n"})
        self.assertTrue(result["truncated"])
        self.assertEqual(result["unique"], 2)
        first, last = result["sample"]
        self.assertTrue(first.endswith("first") and last.endswith("last"))
        self.assertEqual(len(first), 240)
        result = compute("compact", {"text": "\n".join(str(i) for i in range(10000))})
        self.assertEqual((result["unique"], len(result["sample"])), (10000, 16))
        self.assertTrue(result["truncated"])
