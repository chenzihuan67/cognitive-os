"""No remote data, model downloads or corrections in these probes."""

import json
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from media_lab.test_media import DEPS
from media_lab import windows_accept
from project_lab import (
    guard,
    open_trial,
    receipt_app,
    report_check,
    test_rehearsal as demo,
)
from project_lab.__main__ import run
from project_lab.test_qualification import synthetic


class Local(unittest.TestCase):
    def test_pinned_disjoint_samples(self):
        items = open_trial.catalog()
        groups, tests = open_trial.split(items)
        refs = sum(groups.values(), [])
        self.assertEqual((len(groups), len(refs), len(tests)), (6, 24, 72))
        self.assertFalse(set(refs) & set(tests))
        self.assertEqual(set(refs + tests), set(items))

    def test_measurement_used_for_entry(self):
        h = dict(rtx3090="detected", total_mib=24576, free_mib=14000, gpu_utilization=2)
        for k, v in [
            ("free_mib", 24577),
            ("gpu_utilization", -1),
            ("total_mib", 8192),
            ("gpu_utilization", True),
        ]:
            self.assertFalse(windows_accept.available(lambda: {**h, k: v}))
        read = iter([dict(h, gpu_utilization=90), h])
        # The busy sample is synthetic and must not look like a real hardware wait.
        with redirect_stderr(StringIO()) as log:
            sampled = windows_accept.quiet_sample(
                lambda: next(read), 20, sleep=lambda t: None, now=lambda: 1
            )
        self.assertEqual(sampled, h)
        self.assertEqual(log.getvalue().count("GPU busy."), 1)

    def test_contradictions(self):
        for field, wrong in [
            ("vision.projects.gpu.unique_inputs", 1),
            ("vision.projects.gpu.sampled_frames", 32),
            ("vision.adapter", 31),
            ("vision.model", "other"),
            ("vision.status", "unconfirmed"),
            ("vision.gpu.status", "unconfirmed"),
            ("vision.projects.gpu.status", "unconfirmed"),
            ("status", "unconfirmed"),
            ("hardware.free_mib", 99999),
            ("hardware.gpu_utilization", 101),
            ("tests.total", 98),
            ("windows_acl_isolation", "verified"),
            ("vision.gpu.free_mib_live", 99000),
            ("vision.gpu.infer_ms", -1),
            ("vision.cpu.load_ms", True),
            ("private_authorized", True),
            ("gpu_admission", "measured"),
        ]:
            with self.subTest(field=field):
                doc = synthetic()
                obj = doc
                *path, key = field.split(".")
                for k in path:
                    obj = obj[k]
                obj[key] = wrong
                with self.assertRaises(ValueError):
                    report_check.check(doc, doc["manifest"])

    def test_isolated_reader(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            first, second = [root / (k + ".pyz") for k in ("reader", "copy")]
            receipt_app.build(first)
            receipt_app.build(second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with ZipFile(first) as z:
                self.assertNotIn("media_lab/vision_receipt.py", z.namelist())
            with self.assertRaises(FileExistsError):
                receipt_app.build(first)
            f = root / "media-result-12345678.json"
            doc = synthetic()
            doc["debug"] = "DO_NOT_RELAY"
            for item, code in [
                (doc, 0),
                (dict(doc, tests={}), 2),
                (dict(doc, manifest="0" * 64), 2),
                ({}, 2),
            ]:
                content = json.dumps(item).encode()
                f.write_bytes(content)
                result = subprocess.run(
                    [sys.executable, "-I", "-B", "-S", str(first), str(f)],
                    cwd=root,
                    capture_output=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertFalse(result.stderr)
                self.assertNotIn(b"DO_NOT_RELAY", result.stdout)
                self.assertEqual(f.read_bytes(), content)
            self.assertEqual(set(root.iterdir()), {f, first, second})


@unittest.skipUnless(DEPS, "public picture stack")
class Reviewed(unittest.TestCase):
    setUp = demo.Trial.setUp
    live = demo.Trial.live
    add = demo.Trial.add
    pending = demo.Trial.pending

    def test_proposal_and_withdrawal(self):
        neg = [self.add(n, "outside") for n in (110, 138)]
        target = self.pending()
        before = self.owner.indexes()
        args = [
            str(self.root),
            "--expected",
            before["receipt"],
            "guard-lessons",
            *self.ids,
            "--target",
            target[0],
            "0",
        ]
        for name, rows in [("--example", self.refs[::-1]), ("--negative", neg)]:
            for row in rows:
                args.extend([name, *map(str, row)])
        with patch("media_lab.vision.Onnx", side_effect=AssertionError):
            proposal = run(args)
        self.assertEqual(proposal["results"][0]["text"], "alpha")
        self.assertFalse(proposal["results"][0]["confirmed"])
        self.assertEqual(proposal["model_calls"], 0)
        self.assertEqual(self.owner.indexes(), before)
        self.owner.withdraw(neg[0][0])
        for owner in (self.owner, self.live()):
            with self.assertRaises((ValueError, KeyError)):
                owner.guard_lessons(*self.ids, self.refs, neg, [target])

    def test_conflicting_sources_and_changed_inventory(self):
        neg = [self.add(n, "outside") for n in (110, 138)]
        clash = self.add(70, "alpha")
        target = self.pending(135)

        def suggest(rows):
            return self.owner.guard_lessons(*self.ids, self.refs, rows, [target])

        for rows in (
            neg[:1],
            neg + [clash],
            neg + [self.refs[0]],
            neg + [(target[0], 0, 1)],
        ):
            with self.assertRaises(ValueError):
                suggest(rows)
        with patch.object(guard.indexes, "inspect", return_value={}):
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                suggest(neg)
        result = suggest(neg)["results"][0]
        self.assertNotIn("text", result)
        self.assertEqual(result["blocked_by"], ["counterexample"] * 2)

    def test_negative_labels_need_not_agree_and_role_cannot_change(self):
        neg = [self.add(110, "train"), self.add(138, "bike")]
        target = self.pending(135)

        def ask(rows, outside):
            return self.owner.guard_lessons(*self.ids, rows, outside, [target])

        stable = ask(self.refs, neg)
        self.assertNotIn("text", stable["results"][0])
        rows = [list(r) for r in self.refs]
        outside = [list(r) for r in neg]
        real = guard.visual._check_image

        def mutate(*a):
            if outside:
                rows.extend(outside)
                outside.clear()
            return real(*a)

        with patch.object(guard.visual, "_check_image", side_effect=mutate):
            self.assertEqual(ask(rows, outside), stable)
        self.assertEqual(ask(self.refs[::-1], neg[::-1])["binding"], stable["binding"])
        self.assertEqual(len(stable["references"]), 4)
        self.assertEqual(len(stable["counterexamples"]), 2)

    def test_retiring_during_resume_is_not_complete(self):
        model = self.models[0]

        def retire():
            self.owner.retire_index(
                **self.owner.plan_retirement(
                    self.ids[0], self.owner.indexes()["inventory"]
                )
            )

        retire()
        self.assertEqual(self.owner.index(model, limit=1)["stop"], "limit")
        real = model.image

        def change(im):
            if not getattr(model, "removed", False):
                retire()
                model.removed = True
            return real(im)

        with patch.object(model, "image", side_effect=change):
            with self.assertRaisesRegex(ValueError, "index changed"):
                self.owner.index(model)
        self.assertNotIn(self.ids[0], self.owner.indexes()["profiles"])
        self.assertEqual(
            self.owner.index(model)["encoded"], len(self.refs + self.cases)
        )
