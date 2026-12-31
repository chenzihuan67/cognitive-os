"""A9 verification: qualified file_parsers research capability bridged into task_core.Core.

Compares task_core document_domain output against direct file_parsers.worker_extract
on real non-sensitive repository documentation (docs/architecture.md) and a CSV sample.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import file_parsers
from cognitive_os.task_core import Core, document_domain
from init_instance import initialize

REPO_ROOT = Path(__file__).resolve().parents[1]


class A9ResearchDomainBridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a9_instance")
        self.core = Core(self.config, document_domain.OWNER, slots=1)
        self.core.workflow(
            document_domain.OWNER, document_domain.FLOW,
            document_domain.PROJECT, document_domain.GOAL,
        )
        self.until = int(time.time()) + 1200

    def test_markdown_and_csv_match_direct_worker_extract_and_require_independent_review(self):
        # 1) Real non-sensitive repository Markdown sample: docs/architecture.md
        md_bytes = (REPO_ROOT / "docs" / "architecture.md").read_bytes()
        expected_md = file_parsers.worker_extract("md", md_bytes)
        self.assertGreater(len(expected_md), 5)

        sub = document_domain.submit(
            self.core, "a9" * 16, kind="md", content_bytes=md_bytes, deadline=self.until)
        self.assertEqual(sub["state"], "waiting_authorization")
        with self.assertRaises(PermissionError):
            document_domain.execute(self.core, sub["task"])

        document_domain.authorize(
            self.core, sub["task"], fingerprint=sub["fingerprint"],
            pin=sub["pin"], until=self.until, confirmed=True,
        )
        reviewed = document_domain.execute(self.core, sub["task"])
        self.assertEqual(reviewed["state"], "review")
        self.assertEqual(reviewed["units"], expected_md)

        # Wrong expected unit count refused; matching independent review accepts.
        with self.assertRaises(ValueError):
            document_domain.review(
                self.core, sub["task"], attempt=reviewed["attempt"],
                artifact_digest=reviewed["artifact_digest"],
                expected_units=len(expected_md) + 1, accept=True, confirmed=True,
            )
        accepted = document_domain.review(
            self.core, sub["task"], attempt=reviewed["attempt"],
            artifact_digest=reviewed["artifact_digest"],
            expected_units=len(expected_md), accept=True, confirmed=True,
        )
        self.assertEqual(accepted["state"], "accepted")

        # 2) Deterministic CSV sample matches direct worker_extract.
        csv_bytes = b"item,qty\napple,3\npear,7\n"
        expected_csv = file_parsers.worker_extract("csv", csv_bytes)
        sub2 = document_domain.submit(
            self.core, "b9" * 16, kind="csv", content_bytes=csv_bytes, deadline=self.until)
        document_domain.authorize(
            self.core, sub2["task"], fingerprint=sub2["fingerprint"],
            pin=sub2["pin"], until=self.until, confirmed=True,
        )
        done2 = document_domain.execute(self.core, sub2["task"])
        self.assertEqual(done2["units"], expected_csv)

    def test_unqualified_formats_rejected(self):
        for bad_kind in ("pdf", "docx", "xlsx", "exe"):
            with self.assertRaises(ValueError):
                document_domain.submit(
                    self.core, "c9" * 16, kind=bad_kind, content_bytes=b"abc", deadline=self.until)


if __name__ == "__main__":
    unittest.main()
