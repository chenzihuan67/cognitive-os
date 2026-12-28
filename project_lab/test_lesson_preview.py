import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.vision import profile
from project_lab import lesson_preview as preview
from project_lab.project import Project, create, head
from project_lab.test_indexes import Fixed


class Other(Fixed):
    def image(self, im):
        red = im.getpixel((0, 0))[0]
        return [red, 256 - red, 90]


@skipUnless(DEPS, "video decoding")
class Preview(TestCase):
    def live(self):
        return Project(self.root, head(self.root))

    def setUp(self):
        from media_lab.pilot_fixtures import movie
        from PIL import Image

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        self.root = folder / "lab"
        create(self.root)
        self.refs = []
        for red in [244, 204, 14, 55, 185, 225, 31]:
            frames = []
            for j in range(5):
                img = Image.new("RGB", (64, 48), (red, 60, 12))
                img.paste((23, 211, 180), (10 + j, 10, 25 + j, 25))
                frames.append(img)
            path = folder / "public.mp4"
            movie(path, frames, rate=1)
            key = self.live().add([path], "public")
            for n in (0, 4):
                self.live().correct(
                    key, n, 0, "warm-label" if red > 128 else "cold-label"
                )
            self.refs.append([key, 0, 1, 4, 1])
        self.models = [Fixed(), Other(3, "other")]
        self.rebuild()

    def rebuild(self):
        self.owner = self.live()
        for m in self.models:
            self.owner.index(m)
        self.args = [
            "public",
            *[profile(m) for m in self.models],
            self.refs[:4],
            self.refs[4:5],
            self.refs[5:],
        ]

    def run_preview(self, **kw):
        return self.owner.preview_scene_lessons(
            *self.args, allow_full_decode=True, **kw
        )

    def test_rehearsal_does_not_change_state_or_disclose_answer(self):
        start = head(self.root)
        inventory = self.owner.indexes()
        calls = [m.calls for m in self.models]
        result = self.run_preview()
        self.assertEqual(result, self.run_preview(expected_binding=result["binding"]))
        self.assertEqual(start, head(self.root))
        self.assertEqual(self.owner.indexes(), inventory)
        self.assertEqual([m.calls for m in self.models], calls)
        self.assertFalse(result["committed"])
        self.assertEqual(result["model_calls"], 0)
        self.assertFalse(result["regression_detected"])
        self.assertEqual(result["before"]["correct"], 2)
        self.assertEqual(result["after"]["correct"], 2)
        self.assertNotIn("label", json.dumps(result))
        for ref in self.refs:
            self.assertNotIn(ref[0], json.dumps(result))

    def test_roles_scope_cancel_expiry_and_full_read_before_any_payload(self):
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("opened")
        ):
            for flag in (False, None, 1):
                with self.assertRaises(ValueError):
                    self.owner.preview_scene_lessons(*self.args, allow_full_decode=flag)
            for kw in (
                dict(expires=int(time()) - 1),
                dict(cancel=lambda: True),
                dict(strict_frames=1),
            ):
                with self.assertRaises(ValueError):
                    self.run_preview(**kw)
            for idx, bad in [
                (0, "other"),
                (1, self.args[2]),
                (4, self.args[3]),
                (5, self.args[4]),
                (4, []),
            ]:
                args = self.args.copy()
                args[idx] = bad
                with self.assertRaises(ValueError):
                    self.owner.preview_scene_lessons(*args, allow_full_decode=True)

    def test_stale_bindings_rejected_before_asset_read(self):
        old = self.run_preview()["binding"]
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("opened")
        ):
            for kw in (dict(expires=int(time()) + 500), dict(strict_frames=True)):
                with self.assertRaisesRegex(ValueError, "request changed"):
                    self.run_preview(expected_binding=old, **kw)
            self.args[5].reverse()
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.run_preview(expected_binding=old)
            self.args[5].reverse()
        self.owner.drop_index(self.models[0])
        self.owner.index(self.models[0])
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("opened")
        ):
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.run_preview(expected_binding=old)

    def test_cancel_mid_decode_stops_before_next_source(self):
        seen = []

        def read(*args):
            seen.append(1)
            return True

        with patch.object(preview.transitions, "usable", side_effect=read):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                self.run_preview(cancel=lambda: bool(seen))
        self.assertEqual(seen, [1])

    def test_revoke_during_last_source(self):
        count = 0

        def read(*args):
            nonlocal count
            count += 1
            if count == len(self.refs):
                self.live().withdraw(self.refs[4][0])
            return True

        with patch.object(preview.transitions, "usable", side_effect=read):
            with self.assertRaisesRegex(ValueError, "stale"):
                self.run_preview()
        self.assertEqual(count, len(self.refs))

    def test_same_item_mismatches_stop_before_source_access(self):
        observe = preview.scenes._observations
        clean = self.run_preview()

        def corrupt(*args, **kwargs):
            state, rows = observe(*args, **kwargs)
            other = rows[-2]
            name, pair, proof, (asset, units) = rows[-1]
            if change == "labels":
                rows[-2] = (name, *other[1:])
                name = other[0]
            elif change == "positions":
                proof["positions"].reverse()
            elif change == "boolean":
                proof["window"][0] = False
            elif change == "mark":
                proof["displayed_at_mark"][0] = not proof["displayed_at_mark"][0]
            elif change == "span":
                proof["spans"] = proof["spans"][::-1]
            elif change == "asset":
                asset = other[-1][0]
            elif change == "units":
                units = units[::-1]
            elif change == "second_vector":
                pair[1] = other[1][1]
            elif change == "first_vector":
                pair[0] = pair[0].copy()
                pair[0][0] = -pair[0][0]
            rows[-1] = name, pair, proof, (asset, units)
            return state, rows

        for change in (
            "labels",
            "positions",
            "boolean",
            "mark",
            "span",
            "asset",
            "units",
            "second_vector",
            "first_vector",
        ):
            with (
                self.subTest(change=change),
                patch.object(preview.scenes, "_observations", corrupt),
                patch.object(
                    self.owner._view,
                    "asset",
                    side_effect=AssertionError("late media access"),
                ),
                self.assertRaisesRegex(ValueError, "observation"),
            ):
                self.run_preview(expected_binding=clean["binding"])

    def test_one_inventory_read_and_no_unselected_vector_fallback(self):
        sampling = preview.scenes._sampling
        calls = 0

        def changed(*args):
            nonlocal calls
            proof = sampling(*args)
            calls += 1
            if calls == len(self.refs) + 1:
                proof["positions"][0] = 5
            return proof

        with (
            patch.object(
                preview.scenes,
                "observation",
                side_effect=AssertionError("second vector read"),
            ),
            patch.object(
                preview.retrieval, "checked_row", wraps=preview.retrieval.checked_row
            ) as checked,
        ):
            self.run_preview()
            self.assertEqual(checked.call_count, 2 * len(self.refs) * 5 * 2)
            with (
                patch.object(preview.scenes, "_sampling", changed),
                self.assertRaisesRegex(ValueError, "observation"),
            ):
                self.run_preview()
            self.assertEqual(calls, len(self.refs) + 1)

    def test_wrong_observation_order_rejected_before_media_check(self):
        observe = preview.scenes._observations

        def swap(*args, **kwargs):
            state, rows = observe(*args, **kwargs)
            rows[-2:] = rows[-2:][::-1]
            return state, rows

        with (
            patch.object(preview.scenes, "_observations", swap),
            patch.object(preview.transitions, "usable", return_value=True) as use,
            self.assertRaisesRegex(ValueError, "observation order"),
        ):
            self.run_preview()
        use.assert_not_called()

    def test_restore_does_not_revive_preview(self):
        from project_lab.recovery import recover

        old = self.run_preview()["binding"]
        backup = self.root.parent / "copy"
        dest = self.root.parent / "restored"
        self.owner.recovery_copy(backup)
        recover(self.root, head(self.root), backup, destination=dest)
        self.root = dest
        self.rebuild()
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.run_preview(expected_binding=old)
        self.assertNotEqual(old, self.run_preview()["binding"])


class Outcome(TestCase):
    def test_regression_even_if_net_correct_is_unchanged(self):
        def grade(examples, cases, strict, *, trace, checkpoint=None):
            reply = ("A", None) if len(examples) == 2 else ("B", "B")
            trace.append(reply)
            return preview.rehearsal._grade(
                [(x, None) for x in reply], ["A", "B"], {"A", "B"}
            )

        rows = [("A", None, None), ("B", None, None)]
        with patch.object(preview, "_grade", grade):
            report = preview.compare(rows, rows, rows, False)
        self.assertTrue(report["regression_detected"])
        self.assertEqual(report["changes"]["lost"], [0])
        self.assertEqual(report["changes"]["new_errors"], [0])
        self.assertEqual(report["changes"]["gained"], [1])


class Positions(TestCase):
    base = [("a", 0, True), ("b", 1, True)]
    extra = [("a", 2, True), ("b", 3, True)]
    cases = [("a", 4, True), ("a", 5, True), ("b", 6, True)]

    @staticmethod
    def grade(examples, cases, strict, *, trace, checkpoint=None):
        reply = ("a" if len(examples) == 4 else None, None, "b")
        if trace is not None:
            trace.append(reply)
        return preview.rehearsal._grade(
            [(v, None) for v in reply], ["a", "a", "b"], {"a", "b"}
        )

    def test_same_total_both_modes_wrong_question(self):
        effects = preview.rehearsal.effects

        def misplaced(a, b):
            changes = effects(a, b)
            self.assertEqual(changes["gained"], [0])
            changes["gained"] = [1]
            return changes

        with (
            patch.object(preview, "_grade", side_effect=self.grade) as grade,
            patch.object(preview.rehearsal, "effects", misplaced),
        ):
            with self.assertRaisesRegex(ValueError, "trial evidence"):
                preview.paired(
                    self.base,
                    self.extra,
                    self.cases,
                    check_removals=True,
                    check_withheld_errors=True,
                    checkpoint=lambda: None,
                )
            self.assertEqual(grade.call_count, 2)

    def test_single_mode_rejects_misplaced_grade_or_boolean_position(self):
        effects = preview.rehearsal.effects

        def boolean(a, b):
            return dict(effects(a, b), gained=[False])

        def relabel(*args, **kw):
            result = self.grade(*args, **kw)
            result["cases"][:2] = result["cases"][:2][::-1]
            return result

        def wrong_count(*args, **kw):
            result = self.grade(*args, **kw)
            result["counts"]["correct"] = True
            return result

        for fn, change in (
            (self.grade, boolean),
            (relabel, effects),
            (wrong_count, effects),
        ):
            with (
                self.subTest(fn=fn.__name__),
                patch.object(preview, "_grade", fn),
                patch.object(preview.rehearsal, "effects", change),
            ):
                with self.assertRaisesRegex(ValueError, "trial evidence"):
                    preview.compare(self.base, self.extra, self.cases, False)


class TrialEvidence(TestCase):
    def _exercise(self, base, added, cases):
        def score(gain, error):
            return preview.paired(
                base,
                added,
                cases,
                check_removals=gain,
                check_withheld_errors=error,
                checkpoint=lambda: None,
            )

        report = score(True, True)
        self.assertEqual(
            report["withheld_errors"], dict(returned_errors=1, affected_omissions=1)
        )
        for mode in ("regular", "strict"):
            self.assertEqual(
                report["removals"][mode], dict(fragile_gain=1, gain_lost_to_wrong=0)
            )
        for name, false_report, key in (
            ("_lost_gains", dict(fragile_gain=0, gain_lost_to_wrong=0), "removals"),
            (
                "_withheld_errors",
                dict(returned_errors=0, affected_omissions=0),
                "withheld_errors",
            ),
        ):
            with patch.object(preview, name, return_value=false_report) as summary:
                gain = key == "removals"
                self.assertNotIn(key, score(not gain, gain))
                summary.assert_not_called()
                for both in (False, True):
                    with self.subTest(stat=key, both=both):
                        with self.assertRaisesRegex(ValueError, "trial evidence"):
                            score(both or gain, both or not gain)

    def test_planned_two_omissions(self):
        def grade(examples, tests, strict, *, trace, checkpoint=None):
            reply = (None, None)
            if len(examples) == 4:
                reply = ("a", None if strict else "a")
            elif len(examples) == 3 and examples[-1][1] == 3:
                reply = ("a", "a")
            trace.append(reply)
            return preview.rehearsal._grade(
                [(v, None) for v in reply], ["a", "b"], {"a", "b"}
            )

        rows = [(name, i, True) for i, name in enumerate("ababab")]
        with patch.object(preview, "_grade", grade):
            self._exercise(rows[:2], rows[2:4], rows[4:])

    @skipUnless(DEPS, "numeric fixtures")
    def test_synthetic_predictions_without_replacing_the_classifier(self):
        import numpy as np

        def row(k, angles):
            matrices = []
            for scale in (1, 1.001):
                r = np.deg2rad(np.broadcast_to(angles, (5,)) * scale)
                matrices.append(np.column_stack([np.cos(r), np.sin(r)]))
            return k, tuple(matrices), True

        self._exercise(
            list(map(row, "aabb", [-25, 20, 203, 210])),
            list(map(row, "ab", [70, 151])),
            [row("a", 91.5), row("b", [73, 73, 73, 95, 95])],
        )
