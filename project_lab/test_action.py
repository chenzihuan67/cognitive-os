"""Time, data minimization, contrast, replacement and recovery controls."""

from fractions import Fraction as F
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.pilot_fixtures import movie
from media_lab.test_media import DEPS
from project_lab import action, action_plan, action_score, action_trial, pooled, xclip
from project_lab.__main__ import run
from project_lab.project import Project, head, create


def summaries(a, b, c):
    return {
        k: dict(choice=x, scores=[float(1 - x), float(x)])
        for k, x in zip(("forward", "static", "reverse"), (a, b, c), strict=True)
    }


class Rules(unittest.TestCase):
    def test_variable_rate_and_half_open(self):
        ticks = [0, 12, 20, 31, 46, 49, 61, 68, 82, 93, 100, 125]
        spans = [[a, b, 1, 100] for a, b in zip(ticks, ticks[1:])]
        cover, selected, center = action.indices(spans, (F(0), F(1)))
        self.assertEqual(cover["count"], 10)
        self.assertEqual(selected, [0, 1, 3, 3, 5, 7, 7, 9])
        self.assertEqual(center, 5)
        self.assertEqual(cover["following"], spans[10])
        with self.assertRaises(ValueError):
            action.indices(spans, (F(0), F(126, 100)))
        spans[-1][0] += 1
        with self.assertRaises(ValueError):
            action.indices(spans, (F(0), F(1)))

    def test_controls(self):
        self.assertEqual(
            action.contrast(summaries(0, 1, 0), "direction"), "order_not_demonstrated"
        )
        self.assertEqual(
            action.contrast(summaries(0, 0, 1), "direction"), "static_not_excluded"
        )
        self.assertEqual(action.contrast(summaries(0, 1, 1), "direction"), "inspect")
        self.assertEqual(action.contrast(summaries(1, 0, 1), "impact"), "inspect")

    def test_manifest_and_missing_weights(self):
        self.assertEqual(len(action_trial.plan()), 21)
        self.assertEqual(len(action_plan.sources()), 94)
        self.assertEqual(set(action_plan.LABELS), set(action.CHOICES))
        self.assertEqual(len(xclip.manifest()["files"]), 4)
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            (folder / "config.json").write_text("{}")
            with self.assertRaises(ValueError):
                xclip.XClip(folder)

    def test_oracle_excludes_overlap_short_and_unpaired(self):
        labels = ("a", "b")
        data = [
            dict(label=k, frame_ids=[a, b])
            for k, a, b in [("a", 0, 20), ("b", 20, 48), ("a", 50, 56), ("b", 57, 99)]
        ]
        self.assertIsNone(action_plan.intervals(data, labels))
        data.extend(
            [
                dict(label="a", frame_ids=[120, 130]),
                dict(label="a", frame_ids=[102, 112]),
            ]
        )
        self.assertEqual(
            action_plan.intervals(data, labels), ([(57, 99), (102, 112)], [1, 0])
        )

    def test_score_requires_both_and_keeps_abstentions(self):
        left = dict(comparison=summaries(0, 1, 1), reason="inspect")
        right = dict(comparison=summaries(0, 0, 0), reason="order_not_demonstrated")
        out = action_score.score([left, right], [0, 1], "direction")
        self.assertEqual(
            (out["forward_right"], out["forward_both"], out["inspection_right"]),
            (1, 0, 1),
        )
        out = action_score.score([left, dict(reason="blank")], [0, 1], "direction")
        self.assertEqual(
            (out["questions"], out["compared"], out["held_before_model"]), (2, 1, 1)
        )


class Probe:
    identity = "fixture-v1"

    def __init__(self):
        self.calls = []

    def score(self, frames, prompts):
        self.calls.append(([x.getpixel((10, 10)) for x in frames], prompts))
        frames[0].putpixel((10, 10), (255, 255, 255))
        return [(1.0, -1.0), (0.0, 0.5), (0.0, 1.0)][len(self.calls) - 1]


@unittest.skipUnless(DEPS, "optional public video decoder")
class Window(unittest.TestCase):
    def setUp(self):
        from PIL import Image, ImageDraw

        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()
        self.root = self.base / "project"
        create(self.root)
        self.path = self.base / "a.mp4"
        frames = []
        for n in range(24):
            frame = Image.new("RGB", (160, 96), (8 * n, 10, 20))
            ImageDraw.Draw(frame).rectangle([55 + n, 40, 95 + n, 90], fill="green")
            frames.append(frame)
        self.frames = frames
        movie(self.path, frames)
        self.key = self.project().add([self.path])

    def project(self):
        return Project(self.root, head(self.root))

    def test_sequence_static_reverse_and_no_commit(self):
        old = head(self.root)
        m = Probe()
        row = self.project().action(self.key, 0, 2000, "direction", lambda: m)
        self.assertEqual((row["receipt"], row["reason"]), (old, "inspect"))
        self.assertEqual((row["verified"], row["committed"]), (False, False))
        self.assertEqual(row["coverage"]["count"], 16)
        self.assertEqual(head(self.root), old)
        first, mid, last = [x[0] for x in m.calls]
        self.assertEqual(first, last[::-1])
        self.assertEqual(len(set(mid)), 1)
        self.assertNotIn(mid[0], first)
        self.assertEqual(len(set(first)), 8)

    def test_single_clip_checks_stop_on_first_revoked_picture(self):
        from media_lab import camera, changes
        from project_lab import points, regions, brackets

        k = self.key
        for module, review in (
            (action, lambda p: p.action(k, 0, 2000, "direction", Probe)),
            (points, lambda p: p.point(k, 0, 250000, 250000)),
            (
                brackets,
                lambda p: p.bracket(k, [0, 250000, 250000], [6, 350000, 350000]),
            ),
            (regions, lambda p: p.regions(k, 0, 2000)),
            (camera, lambda p: p.camera(k)),
            (changes, lambda p: p.changes(k)),
        ):
            with self.subTest(module=module.__name__):
                owner = self.project()
                video = module.video
                seen = []
                closed = []

                def paused(*args, **kwargs):
                    try:
                        for row in video(*args, **kwargs):
                            seen.append(1)
                            if len(seen) == 1:
                                owner.trash(k)
                            yield row
                    finally:
                        closed.append(1)

                with (
                    patch.object(module, "video", paused),
                    self.assertRaisesRegex(ValueError, "stale"),
                ):
                    review(owner)
                self.assertEqual((len(seen), len(closed)), (1, 1))
                self.project().restore(k)

    def test_first_score_withdrawal_cancels_static_and_reverse(self):
        owner = self.project()
        probe = Probe()
        score = probe.score

        def revoke(*args):
            result = score(*args)
            if len(probe.calls) == 1:
                owner.withdraw(self.key)
            return result

        with (
            patch.object(probe, "score", revoke),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            owner.action(self.key, 0, 2000, "direction", lambda: probe)
        self.assertEqual(len(probe.calls), 1)

    def test_encoder_change_cannot_mix_control_scores(self):
        probe = Probe()
        score = probe.score

        def replace(*args):
            result = score(*args)
            probe.identity = "other"
            return result

        with (
            patch.object(probe, "score", replace),
            self.assertRaisesRegex(ValueError, "changed review encoder"),
        ):
            self.project().action(self.key, 0, 2000, "contact", lambda: probe)
        self.assertEqual(len(probe.calls), 1)

    def test_rejects_stale_trash_and_other_project(self):
        probe = Probe()

        def changed():
            self.project().trash(self.key)
            return probe

        with self.assertRaises(ValueError):
            self.project().action(self.key, 0, 2000, "contact", changed)
        self.assertFalse(probe.calls)
        with self.assertRaises(KeyError):
            self.project().action(self.key, 0, 2000, "contact", Probe)
        other = self.base / "other"
        with self.assertRaises(KeyError):
            Project(other, create(other)).action(self.key, 0, 2000, "contact", Probe)
        self.project().restore(self.key)
        out = self.project().action(self.key, 0, 2000, "contact", Probe)
        self.assertFalse(out["verified"])

    def test_rejects_windows_before_model(self):
        def forbidden():
            raise AssertionError("unexpected model call")

        for pair in [(0, False), (-1, 1000), (200, 200), (0, 3001), (0, 120001)]:
            with self.assertRaises(ValueError):
                self.project().action(self.key, *pair, "direction", forbidden)
        self.assertEqual(
            self.project().action(self.key, 1, 215, "direction", forbidden)["reason"],
            "few_distinct_frames",
        )
        for i, case in enumerate(("blank", "still")):
            from PIL import Image

            f = self.frames[2] if i else Image.new("RGB", (160, 96), "black")
            movie(self.path, [f] * 16)
            key = self.project().add([self.path])
            self.assertEqual(
                self.project().action(key, 0, 2000, "impact", forbidden)["reason"], case
            )

    def test_malformed_output_and_replacement(self):
        old = head(self.root)
        for output in [(1.0, float("nan")), (True, 0.0), (1.0,), [0.0, 1.0]]:
            m = Probe()
            m.score = lambda *_: output
            with self.assertRaises(ValueError):
                self.project().action(self.key, 0, 1300, "contact", lambda: m)
        m = Probe()
        m.identity = "replacement"
        m.score = lambda *_: (1.0, 1.0)
        result = self.project().action(self.key, 0, 1500, "contact", lambda: m)
        self.assertEqual((result["encoder"], result["reason"]), ("replacement", "tie"))
        self.assertEqual(head(self.root), old)

    def test_cli_explicit_encoder(self):
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "action",
            self.key,
            "0",
            "2400",
            "direction",
            "--xclip",
            str(self.base),
        ]
        with (
            patch.object(xclip, "confine") as protect,
            patch.object(xclip, "XClip", return_value=Probe()) as load,
        ):
            result = run(args)
            protect.assert_called_once()
            load.assert_called_once_with(self.base)
        self.assertEqual(result["encoder"], "fixture-v1")

    def test_order_invariant_adapter_avoids_duplicate_work(self):
        class Image:
            identity = "pooled-test"
            dimension = 2
            calls = 0

            def image(self, im):
                self.calls += 1
                return [1, im.getpixel((10, 10))[0]]

            def text(self, q):
                return [1, q.count("object")]

        model = Image()
        result = self.project().action(
            self.key, 0, 2000, "impact", lambda: pooled.Pooled(model)
        )
        methods = result["comparison"]
        self.assertEqual(methods["forward"], methods["reverse"])
        self.assertEqual(model.calls, 9)
