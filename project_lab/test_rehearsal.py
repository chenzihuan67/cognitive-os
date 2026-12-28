"""Independent held-out cases and current-state checks on both sides of a replacement."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.vision import profile
from project_lab import rehearsal, visual
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.test_indexes import Fixed


class Alternate(Fixed):
    def image(self, im):
        # Change only unobserved red values. A larger/fresher profile need not be better.
        n = im.getpixel((0, 0))[0]
        x = {229: 23, 20: 128, 128: 231}.get(n, n)
        self.calls += 1
        return [x, 256 - x, 0]


class Review(unittest.TestCase):
    def test_net_score_can_hide_loss(self):
        def report(*names):
            return dict(cases=[dict(outcome=name) for name in names])

        a = report("correct", "wrong", "novel_held")
        b = report("wrong", "correct", "novel_wrong")
        self.assertEqual(
            rehearsal.effects(a, b),
            dict(
                lost=[0], gained=[1], new_errors=[0, 2], errors_no_longer_returned=[1]
            ),
        )


@unittest.skipUnless(DEPS, "public picture stack")
class Trial(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name).resolve()
        self.root = self.base / "change"
        create(self.root)
        self.models = [Fixed(), Alternate(3, "alternate")]
        self.ids = [profile(model) for model in self.models]
        self.refs = [
            self.add(n, label)
            for n, label in ((245, "alpha"), (212, "alpha"), (4, "beta"), (36, "beta"))
        ]
        self.cases = [self.add(n, None) for n in (229, 20, 128)]
        for model in self.models:
            self.live().index(model)
        self.original = []
        for model in self.models:
            self.original.append(
                [
                    self.live().visual_lesson(k, n, model, self.refs)
                    for k, n, _ in self.cases
                ]
            )
        for (k, n, _), term in zip(
            self.cases, ("alpha", "beta", "unseen"), strict=True
        ):
            self.live().correct(k, n, 0, term)
        self.owner = self.live()

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, n, term, scope="public", flat=False):
        from PIL import Image

        p = self.base / "sample.png"
        image = Image.new("RGB", (24, 24), (n, 13, 38))
        if not flat:
            image.putpixel((3, 3), (0, 122, 71))
        image.save(p)
        key = self.live().add([p], scope)
        if term is not None:
            self.live().correct(key, 0, 0, term)
        return key, 0, 1

    def compare(self):
        return self.owner.compare_lessons(*self.ids, self.refs, self.cases)

    def test_cli_matches_live_queries_models_missing(self):
        before = self.owner.indexes()
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "compare-lessons",
            *self.ids,
        ]
        for opt, rows in [("--example", self.refs[::-1]), ("--case", self.cases)]:
            for row in rows:
                args.extend([opt, *map(str, row)])
        with patch("media_lab.vision.Onnx", side_effect=AssertionError("no model")):
            item = run(args)
        self.assertEqual(item, self.compare())
        self.assertEqual(before, self.owner.indexes())
        self.assertFalse(item["committed"])
        self.assertEqual(item["model_calls"], 0)
        self.assertEqual(item["novel"], 1)
        self.assertEqual(item["changes"]["lost"], [0, 1])
        self.assertEqual(item["changes"]["new_errors"], [0, 2])
        self.assertEqual(item["baseline"]["counts"]["correct"], 2)
        self.assertEqual(item["candidate"]["counts"]["held"], 1)
        for i, side in enumerate(("baseline", "candidate")):
            for n, r in enumerate(self.original[i]):
                got = item[side]["cases"][n]
                self.assertEqual(r.get("reason"), got["reason"])
                self.assertEqual("held" in got["outcome"], "text" not in r)
        reverse = self.owner.compare_lessons(*self.ids[::-1], self.refs, self.cases)
        self.assertEqual(item["baseline"], reverse["candidate"])
        self.assertEqual(reverse["changes"]["gained"], [0, 1])
        self.assertNotIn("unseen", json.dumps(item))
        self.assertTrue(all(m.calls == 7 for m in self.models))

    def test_current_labels_scopes_related_and_unknown(self):
        for rows in (
            self.refs[:2],
            self.cases[1:],
            self.cases + self.cases,
            [*self.cases[:2], (self.cases[2][0], 0, 2)],
        ):
            with self.assertRaises(ValueError):
                self.owner.compare_lessons(*self.ids, self.refs, rows)
        with self.assertRaises(ValueError):
            self.owner.compare_lessons(self.ids[0], self.ids[0], self.refs, self.cases)
        self.owner.relate([self.refs[0][0], self.cases[-1][0]])
        with self.assertRaises(ValueError):
            self.live().compare_lessons(*self.ids, self.refs, self.cases)
        self.live().separate([self.refs[0][0], self.cases[-1][0]])
        foreign = self.add(93, "alpha", "other")
        for m in self.models:
            self.live().index(m)
        with self.assertRaises(ValueError):
            self.live().compare_lessons(*self.ids, self.refs, [*self.cases, foreign])

    def test_incomplete_and_blank(self):
        self.cases.append(self.add(218, "alpha", flat=True))
        self.owner = self.live()
        self.owner.index(self.models[0])
        with self.assertRaises(ValueError):
            self.compare()
        self.owner.index(self.models[1])
        item = self.compare()
        for side in ("baseline", "candidate"):
            self.assertEqual(
                item[side]["cases"][-1], dict(reason="blank", outcome="held")
            )

    def test_withdrawal_after_first_case_stops_both_profiles(self):
        original = visual._scores

        def stop(*args):
            result = original(*args)
            self.owner.withdraw(self.cases[-1][0])
            return result

        with (
            patch.object(visual, "_scores", side_effect=stop) as vote,
            patch.object(rehearsal, "_grade", wraps=rehearsal._grade) as grade,
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.compare()
        vote.assert_called_once()
        grade.assert_not_called()

    def test_midflight_retirement_and_revision(self):
        original = visual._check_image
        for action in ("retire", "correct"):
            fired = []

            def interrupt(*args):
                if not fired:
                    if action == "retire":
                        old = self.owner.indexes()
                        self.owner.retire_index(
                            **self.owner.plan_retirement(self.ids[0], old["inventory"])
                        )
                    else:
                        self.owner.correct(self.cases[-1][0], 0, 1, "revised")
                    fired.append(True)
                return original(*args)

            with (
                patch.object(visual, "_check_image", side_effect=interrupt) as images,
                patch.object(rehearsal, "_predict", wraps=rehearsal._predict) as scores,
                self.assertRaises(ValueError),
            ):
                self.compare()
            self.assertEqual(images.call_count, 1)
            scores.assert_not_called()
            self.assertTrue(fired)
            if action == "retire":
                self.owner.index(self.models[0])
                self.compare()

    def test_identical_rebuild_cancels_all_inflight_image_reviews(self):
        outside = [self.add(red, "outside") for red in (110, 138)]
        target = self.pending()
        p = self.owner
        calls = dict(
            compare=self.compare,
            agree=lambda: p.agree_lessons(*self.ids, self.refs, [target]),
            guard=lambda: p.guard_lessons(*self.ids, self.refs, outside, [target]),
            effects=lambda: p.lesson_effects(self.ids[0], self.refs, self.cases),
            single=lambda: p.visual_lesson(*target, self.models[0], self.refs),
        )
        old = visual._check_image
        for name, call in calls.items():
            with self.subTest(name=name):
                start = call()
                state = p.indexes()
                changed = False

                def replace(*args):
                    nonlocal changed
                    if not changed:
                        changed = True
                        p.retire_index(
                            **p.plan_retirement(self.ids[0], state["inventory"])
                        )
                        p.index(self.models[0])
                        self.assertEqual(state, p.indexes())
                    return old(*args)

                with (
                    patch.object(visual, "_check_image", side_effect=replace) as reads,
                    self.assertRaisesRegex(ValueError, "changed"),
                ):
                    call()
                self.assertTrue(changed)
                self.assertEqual(reads.call_count, 1)
                fresh = call()
                if "binding" in start:
                    self.assertNotEqual(start.pop("binding"), fresh.pop("binding"))
                self.assertEqual(start, fresh)

    def test_no_replay_after_withdrawal(self):
        self.owner.withdraw(self.refs[-1][0])
        with self.assertRaises(ValueError):
            self.compare()
        with self.assertRaises(KeyError):
            self.live().compare_lessons(*self.ids, self.refs, self.cases)

    def pending(self, red=218, scope="public"):
        k, n, _ = self.add(red, None, scope)
        self.owner = self.live()
        for model in self.models:
            self.owner.index(model)
        return (k, n)

    def test_agreement_only_for_unreviewed_target_and_no_inference(self):
        target = self.pending()
        before = self.owner.indexes()
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "agree-lessons",
            *self.ids,
            "--target",
            target[0],
            "0",
        ]
        for row in self.refs:
            args.extend(["--example", *map(str, row)])
        calls = [m.calls for m in self.models]
        with patch("media_lab.vision.Onnx", side_effect=AssertionError):
            item = run(args)
        self.assertEqual(
            item["results"],
            [
                dict(
                    item=target[0],
                    unit=0,
                    status="suggestion",
                    text="alpha",
                    confirmed=False,
                )
            ],
        )
        self.assertEqual(item["model_calls"], 0)
        self.assertFalse(item["committed"])
        self.assertEqual(before, self.owner.indexes())
        self.assertEqual(calls, [m.calls for m in self.models])
        for ids, queries in [
            (self.ids, [self.cases[0][:2]]),
            (self.ids, [target, target]),
            (self.ids, [target[:1] + (False,)]),
            (self.ids[:1] * 2, [target]),
            (self.ids, [self.refs[0][:2]]),
        ]:
            with self.assertRaises(ValueError):
                self.owner.agree_lessons(*ids, self.refs, queries)
        self.owner.correct(*target, 0, "beta")
        with self.assertRaises(ValueError):
            self.live().agree_lessons(*self.ids, self.refs, [target])

    def test_agreement_blocks_scope_or_inventory_change(self):
        wrong = self.pending(219, "other")
        target = self.pending(220)
        with self.assertRaises(ValueError):
            self.owner.agree_lessons(*self.ids, self.refs, [wrong])
        original = visual._check_image
        fired = []

        def interrupt(*args):
            if not fired:
                self.owner.retire_index(
                    **self.owner.plan_retirement(
                        self.ids[0], self.owner.indexes()["inventory"]
                    )
                )
                fired.append(True)
            return original(*args)

        with (
            patch.object(visual, "_check_image", side_effect=interrupt),
            self.assertRaises(ValueError),
        ):
            self.owner.agree_lessons(*self.ids, self.refs, [target])
        self.assertTrue(fired)
        with self.assertRaises(ValueError):
            self.owner.agree_lessons(*self.ids, self.refs, [target])

    def test_disagreement_and_abstention_hide_both_candidates(self):
        target = self.pending()
        for pair, reason in [
            ([("alpha", None), ("beta", None)], "disagreement"),
            ([("alpha", None), (None, "weak")], "withheld"),
        ]:
            with patch.object(rehearsal, "_predict", side_effect=[[x] for x in pair]):
                report = self.owner.agree_lessons(*self.ids, self.refs, [target])
            self.assertEqual(
                report["results"],
                [
                    dict(
                        item=target[0],
                        unit=0,
                        status="insufficient",
                        reason=reason,
                        confirmed=False,
                    )
                ],
            )
