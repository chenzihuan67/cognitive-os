"""Generated MP4 controls for transient owner-side event reviews."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab import decode, vision
from media_lab.pilot_fixtures import movie
from media_lab.test_media import DEPS
from project_lab.project import Project, create, head
from project_lab.test_indexes import Fixed


class Mean:
    calls = 0
    identity = "public-test-red-mean"
    dimension = 2

    def image(self, picture):
        from PIL import ImageStat

        self.calls += 1
        red = ImageStat.Stat(picture).mean[0]
        return [red, 256 - red]


def clip(path, reds, rate=1):
    from PIL import Image

    frames = []
    for i, red in enumerate(reds):
        image = Image.new("RGB", (64, 48), (red, 60, 12))
        image.paste((23, 211, 180), (10 + i % 5, 10, 25 + i % 5, 25))
        frames.append(image)
    movie(path, frames, rate=rate)


def examples(root, scope):
    path = root.parent / "source.mp4"
    refs = []
    for red in (245, 209, 15, 55):
        clip(path, [red] * 5)
        k = Project(root, head(root)).add([path], scope)
        for n in (0, 4):
            Project(root, head(root)).correct(k, n, 0, "high" if red > 128 else "low")
        refs.append((k, 0, 1, 4, 1))
    return refs


@unittest.skipUnless(DEPS, "public video stack")
class Review(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base = Path(d.name).resolve()
        self.root = base / "project"
        create(self.root)
        self.refs = examples(self.root, "demo")
        path = base / "target.mp4"
        clip(path, [226] * 10 + [35] * 10 + [225] * 10 + [36] * 10, 10)
        self.key = self.live().add([path], "demo")
        self.owner = self.live()
        self.first, self.second = Fixed(), Mean()
        for e in (self.first, self.second):
            self.owner.index(e)
            e.calls = 0
        self.events = [(j, j + 1, 1) for j in range(4)]

    def live(self):
        return Project(self.root, head(self.root))

    def ask(self, **options):
        args = dict(
            scope="demo",
            key=self.key,
            events=self.events,
            baseline=self.first,
            candidate=self.second,
            examples=self.refs,
            allow_full_decode=True,
            allow_local_encode=True,
        )
        return self.owner.event_lessons(**dict(args, **options))

    def test_two_grids_distinct_positions_and_shared_encodings(self):
        from fractions import Fraction
        from media_lab.evidence import bounds

        events = [(0, 1, 1), (4, 14, 10), (0, 1, 2), (0, 1, 10)]
        single = self.ask(events=events)
        checked = self.ask(events=events, cross_sample=True)
        self.assertNotEqual(single["binding"], checked["binding"])
        first, overlap, missing, short = checked["results"]
        self.assertEqual(first["text"], "high")
        self.assertEqual(first["spans"], single["results"][0]["spans"])
        self.assertEqual(first["digest"], single["results"][0]["digest"])
        for i, row in enumerate([first, overlap]):
            other = row["alternate"]
            self.assertEqual(set(other), {"status", "digest", "spans"})
            self.assertEqual(len({tuple(s) for s in row["spans"] + other["spans"]}), 10)
            for index, spans in enumerate([other["spans"], row["spans"]]):
                self.assertEqual(
                    [bounds({"span": span})[0] for span in spans],
                    [Fraction(4 * i + j, 10) for j in range(index, 10, 2)],
                )
        self.assertEqual(checked["encoder_calls"], 28)
        self.assertEqual(
            missing,
            dict(
                status="insufficient",
                reason="missing_alternate_frames",
                confirmed=False,
            ),
        )
        self.assertEqual(short["reason"], "repeated_frame")
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("unexpected read")
        ):
            for mode, receipt in ((False, checked), (True, single)):
                with self.assertRaisesRegex(ValueError, "request changed"):
                    self.ask(
                        events=events,
                        cross_sample=mode,
                        expected_binding=receipt["binding"],
                    )
            for bad in (None, 0, 1, "yes"):
                with self.assertRaises(ValueError):
                    self.ask(cross_sample=bad)
            for kw in (
                {"allow_full_decode": False},
                {"allow_local_encode": False},
                {"scope": "another"},
                {"events": [(i, i + 1, 10) for i in range(17)]},
            ):
                with self.assertRaises(ValueError):
                    self.ask(cross_sample=True, **kw)

    def test_two_grids_disagreement_can_only_withhold(self):
        path = self.root.parent / "alternating.mp4"
        clip(path, [35, 226] * 5, 10)
        key = self.live().add([path], "demo")
        self.owner = self.live()
        for encoder in (self.first, self.second):
            self.owner.index(encoder)
        params = dict(key=key, events=self.events[:1])
        self.assertEqual(self.ask(**params)["results"][0]["text"], "high")
        row = self.ask(**params, cross_sample=True)["results"][0]
        self.assertEqual(row["reason"], "sample_sensitive")
        self.assertEqual(row["status"], "insufficient")
        self.assertNotIn("text", row)
        self.assertNotIn("text", row["alternate"])
        self.assertFalse(row["confirmed"])

    def test_two_grids_challenge_and_late_cancellation(self):
        control = self.challenge()
        args = dict(cross_sample=True, events=self.events[:1], challenges=[control])
        result = self.ask(**args)
        row = result["results"][0]
        self.assertEqual(row["reason"], "review_conflict")
        self.assertNotIn("text", row)
        self.assertNotIn("text", row["alternate"])
        self.assertEqual(self.ask(**args, expected_binding=result["binding"]), result)
        self.first.calls = self.second.calls = 0
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.ask(**args, cancel=lambda: self.first.calls >= 9)
        self.assertEqual((self.first.calls, self.second.calls), (9, 8))

    def test_retiring_on_first_event_picture_stops_both_sampling_grids(self):
        from project_lab import event_frames

        changed = []

        def retire():
            if movie.called and not changed:
                self.live().drop_index(self.second)
                changed.append(True)
            return False

        with (
            patch.object(decode, "video", wraps=decode.video) as movie,
            patch.object(event_frames, "_rgb", wraps=event_frames._rgb) as pixels,
            self.assertRaisesRegex(ValueError, "retired"),
        ):
            self.ask(cross_sample=True, cancel=retire)
        self.assertTrue(changed)
        pixels.assert_not_called()
        self.assertEqual((self.first.calls, self.second.calls), (0, 0))

    def test_last_encoder_cancellation_stops_before_decoder_tail(self):
        replay = decode.frames

        def until_last(asset, blob, units):
            for n, image in replay(asset, blob, units):
                yield n, image
                if len(units) == 10 and n == 9:
                    self.fail("continued decoding after cancellation")

        with (
            patch.object(decode, "frames", until_last),
            self.assertRaisesRegex(ValueError, "cancelled"),
        ):
            self.ask(
                cross_sample=True,
                events=self.events[:1],
                cancel=lambda: self.second.calls >= 10,
            )
        self.assertEqual((self.first.calls, self.second.calls), (10, 10))

    def test_two_grids_retire_restore_and_rebuild(self):
        from project_lab.recovery import recover

        options = dict(cross_sample=True, events=self.events[:1])
        initial = self.ask(**options)
        model = Fixed(3, "event-swap")
        self.owner.index(model)
        swapped = self.ask(**options, baseline=model)
        self.assertEqual(swapped["results"], initial["results"])
        self.assertNotEqual(initial["binding"], swapped["binding"])
        self.owner.retire_index(
            **self.owner.plan_retirement(
                vision.profile(model), self.owner.indexes()["inventory"]
            )
        )
        self.owner.index(model)
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.ask(**options, baseline=model, expected_binding=swapped["binding"])
        before = self.ask(**options)
        backup = self.root.parent / "backup"
        dest = self.root.parent / "new"
        self.owner.recovery_copy(backup)
        recover(self.root, head(self.root), backup, destination=dest)
        self.root = dest
        self.owner = self.live()
        for enc in (self.first, self.second, model):
            self.owner.index(enc)
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("unexpected read")
        ):
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.ask(**options, expected_binding=before["binding"])
        self.assertEqual(self.ask(**options)["results"], initial["results"])
        self.owner.withdraw(self.refs[0][0])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.ask(**options)

    def test_two_grids_expiry_and_alternate_replay(self):
        from project_lab import coverage

        options = dict(cross_sample=True, events=self.events[:1])
        replay = decode.frames

        def tamper(asset, blob, units):
            for i, picture in replay(asset, blob, units):
                if len(units) == 10 and i == 0:
                    picture.putpixel((1, 1), (1, 2, 3))
                yield i, picture

        with (
            patch.object(decode, "frames", side_effect=tamper),
            self.assertRaisesRegex(ValueError, "pixels changed"),
        ):
            self.ask(**options)
        self.first.calls = self.second.calls = 0

        def expire():
            return 10**9 if self.second.calls < 9 else 2 * 10**9

        with (
            patch.object(coverage, "time_ns", side_effect=expire),
            patch.object(coverage, "monotonic_ns", return_value=0),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.ask(**options, expires=2)
        self.assertEqual((self.first.calls, self.second.calls), (9, 9))

    def test_timed_changes_shared_frames_and_no_learning(self):
        state = self.owner.indexes()
        events = self.events + [(0, 1, 10), (1, 3, 20), (0, 2, 1), (4, 14, 10)]
        r = self.ask(events=events)
        answers = r["results"]
        self.assertEqual([x["text"] for x in answers[:4]], ["high", "low"] * 2)
        self.assertEqual(
            [x["reason"] for x in answers[4:6]], ["repeated_frame", "partial_frame"]
        )
        self.assertTrue(
            all(x["status"] == "insufficient" and "text" not in x for x in answers[4:])
        )
        self.assertTrue(all(x["confirmed"] is False for x in answers))
        self.assertFalse(r["committed"])
        unique = {tuple(s) for x in answers for s in x.get("spans", [])}
        # [0,2) overlaps, but all its PTS differ. [0.4,1.4) reuses five.
        self.assertEqual(len(unique), 25)
        self.assertEqual(sum(len(x.get("spans", [])) for x in answers), 30)
        self.assertEqual(r["encoder_calls"], 2 * len(unique))
        self.assertEqual(self.first.calls, self.second.calls)
        self.assertEqual(self.first.calls, len(unique))
        self.assertEqual(r, self.ask(events=events, expected_binding=r["binding"]))
        self.assertEqual(state, self.owner.indexes())

    def test_no_partial_frames_or_implicit_access(self):
        r = self.ask(events=[(0, 1, 10), (1, 3, 20)])
        self.assertEqual(r["encoder_calls"], 0)
        self.assertTrue(
            all(set(a) == {"status", "reason", "confirmed"} for a in r["results"])
        )
        old = self.owner.event_frames(
            "demo", self.key, self.events, allow_full_decode=True
        )
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("payload")
        ):
            for options in [
                dict(allow_full_decode=False),
                dict(allow_local_encode=1),
                dict(scope="other"),
                dict(events=[(0, 5, 1)]),
                dict(events=[(j, j + 1, 10) for j in range(33)]),
                dict(candidate=self.first),
                dict(expected_binding=old["binding"]),
                dict(examples=[*self.refs[:3], (self.key, 0, 1, 4, 1)]),
                dict(events=[(0, 1, 1)], expected_binding=r["binding"]),
            ]:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    self.ask(**options)
        self.assertEqual(self.first.calls + self.second.calls, 0)

    def test_padded_or_rotated_features_are_not_independent_evidence(self):
        class Rotated(Fixed):
            def image(self, picture):
                a, b = super().image(picture)
                return [-b, a]

        for duplicate in (Fixed(3, "padded"), Rotated(2, "rotated")):
            self.owner.index(duplicate)
            duplicate.calls = 0
            with (
                patch.object(
                    self.owner._view, "asset", side_effect=AssertionError("payload")
                ),
                self.assertRaisesRegex(ValueError, "equivalent example features"),
            ):
                self.ask(candidate=duplicate)
            self.assertEqual((self.first.calls, duplicate.calls), (0, 0))

    def test_retirement_replacement_recovery_and_transfer(self):
        from project_lab.recovery import recover

        model = Fixed(3, "padded-corner")
        self.owner.index(model)
        r = self.ask()
        replacement = self.ask(baseline=model)
        self.assertEqual(replacement["results"], r["results"])

        def reject(owner, binding):
            with patch.object(
                owner._view, "asset", side_effect=AssertionError("payload")
            ):
                with self.assertRaisesRegex(ValueError, "request changed"):
                    self.ask(expected_binding=binding)

        reject(self.owner, replacement["binding"])
        state = self.owner.indexes()
        self.owner.retire_index(
            **self.owner.plan_retirement(
                vision.profile(self.second), state["inventory"]
            )
        )
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.ask()
        self.owner.index(self.second)
        self.assertEqual(state, self.owner.indexes())
        reject(self.owner, r["binding"])
        old = self.ask()
        for method in ("move", "restore"):
            source = self.root
            self.root = source.parent / method
            if method == "move":
                self.owner.handover(self.root)
            else:
                backup = source.parent / "backup"
                self.owner.recovery_copy(backup)
                recover(source, head(source), backup, destination=self.root)
            self.owner = self.live()
            for e in (self.first, self.second, model):
                self.owner.index(e)
            self.assertEqual(state, self.owner.indexes())
            for replay in [r, old]:
                reject(self.owner, replay["binding"])
            fresh = self.ask()
            self.assertEqual(fresh["results"], r["results"])
            old = fresh

    def test_expiry_between_local_encoders_and_shared_replay_clock(self):
        with (
            patch("project_lab.coverage.time_ns", return_value=100 * 10**9) as wall,
            patch("project_lab.coverage.monotonic_ns", return_value=0),
        ):
            raw = self.first.image

            def delayed(im):
                wall.return_value = 101 * 10**9
                return raw(im)

            with (
                patch.object(self.first, "image", side_effect=delayed),
                self.assertRaisesRegex(ValueError, "expired"),
            ):
                self.ask(expires=101)
            self.assertEqual((self.first.calls, self.second.calls), (1, 0))
            wall.return_value = 99 * 10**9
            with patch.object(
                self.owner._view, "asset", side_effect=AssertionError("payload")
            ):
                with self.assertRaisesRegex(ValueError, "expired"):
                    self.owner.event_frames(
                        "demo",
                        self.key,
                        self.events,
                        allow_full_decode=True,
                        expires=101,
                    )
            bound = self.ask(events=self.events[:1], expires=102)
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.ask(events=self.events[:1], expected_binding=bound["binding"])

    def test_withdraw_after_first_event_classifier_stops_scoring(self):
        from project_lab import scenes

        original = scenes.classifier
        built = []

        def withdraw(*args, **kw):
            result = original(*args, **kw)
            if not built:
                self.live().withdraw(self.refs[0][0])
            built.append(True)
            return result

        with (
            patch.object(scenes, "classifier", side_effect=withdraw),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.ask(cross_sample=True)
        self.assertEqual(len(built), 1)

    def test_changed_or_retired_while_encoding(self):
        def drop(im):
            self.owner.drop_index(self.second)
            self.owner.index(Mean())
            return [1, 0]

        with (
            patch.object(self.first, "image", side_effect=drop),
            self.assertRaisesRegex(ValueError, "retired"),
        ):
            self.ask()
        self.assertEqual(self.second.calls, 0)

        def replace(im):
            self.first.identity = "changed"
            return [1, 0]

        with (
            patch.object(self.first, "image", side_effect=replace),
            self.assertRaisesRegex(ValueError, "encoder changed"),
        ):
            self.ask()

    def test_stop_between_encoders_and_withdraw_example(self):
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.ask(cancel=lambda: self.first.calls > 0)
        self.assertEqual((self.first.calls, self.second.calls), (1, 0))

        def withdraw(im):
            self.owner.withdraw(self.refs[0][0])
            return [1, 0]

        with (
            patch.object(self.first, "image", side_effect=withdraw),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.ask()
        self.assertEqual(self.second.calls, 0)
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.ask()

    def test_replay_pixels_and_bad_features(self):
        replay = decode.frames

        def altered(asset, blob, units):
            for n, im in replay(asset, blob, units):
                if len(units) > 5:
                    im.putpixel((1, 1), (0, 255, 255))
                yield n, im

        with (
            patch.object(decode, "frames", side_effect=altered),
            self.assertRaisesRegex(ValueError, "pixels"),
        ):
            self.ask()
        with (
            patch.object(self.second, "image", return_value=[1, 2, float("nan")]),
            self.assertRaisesRegex(ValueError, "embedding"),
        ):
            self.ask()

    def test_one_reviewed_target_and_linked_source(self):
        self.owner.correct(self.key, 0, 0, "owner")
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "already reviewed"):
            self.ask()
        self.assertEqual(self.ask(events=self.events[1:])["results"][0]["text"], "low")
        self.owner.relate([self.key, self.refs[0][0]])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "related sources"):
            self.ask(events=self.events[1:])

    def test_blank_and_conflicting_encoders_cannot_return_label(self):
        from PIL import Image

        # Top left and overall colour disagree, then the second window is flat.
        picture = Image.new("RGB", (64, 48), (35, 60, 12))
        picture.paste((226, 60, 12), (0, 0, 16, 16))
        path = self.root.parent / "other.mp4"
        movie(
            path,
            [picture] * 10 + [Image.new("RGB", (64, 48), (226, 60, 12))] * 10,
            rate=10,
        )
        key = self.owner.add([path], "demo")
        self.owner = self.live()
        for encoder in (self.first, Mean()):
            self.owner.index(encoder)
        r = self.ask(key=key, events=self.events[:2], candidate=Mean())
        first, second = r["results"]
        self.assertEqual(first["reason"], "disagreement")
        self.assertEqual(second["blocked_by"], ["blank", "blank"])
        self.assertTrue(all("text" not in x for x in (first, second)))

    def challenge(self, red=225, label="low", scope="demo", *, blank=False):
        from PIL import Image

        path = self.root.parent / "challenge.mp4"
        if blank:
            movie(path, [Image.new("RGB", (64, 48), (red, 60, 12))] * 5, rate=1)
        else:
            clip(path, [red] * 5)
        k = self.live().add([path], scope)
        for i in (0, 4):
            self.live().correct(k, i, 0, label)
        self.owner = self.live()
        for e in (self.first, self.second):
            self.owner.index(e)
            e.calls = 0
        return (k, 0, 1, 4, 1)

    def test_conflict_only_withholds_and_cannot_be_replayed_without_challenge(self):
        ref = self.challenge()
        normal = self.ask(events=self.events[:2])
        guarded = self.ask(challenges=[ref], events=self.events[:2])
        self.assertEqual(guarded["challenges"], [ref])
        self.assertEqual(guarded["references"], normal["references"])
        self.assertEqual(normal["encoder_calls"], guarded["encoder_calls"])
        self.assertNotEqual(normal["binding"], guarded["binding"])
        self.assertEqual(normal["results"][0]["text"], "high")
        held, kept = guarded["results"]
        self.assertEqual(held["reason"], "review_conflict")
        self.assertNotIn("text", held)
        self.assertEqual(kept, normal["results"][1])
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("payload")
        ):
            for ctrl, binding in [
                (None, guarded["binding"]),
                ([ref], normal["binding"]),
            ]:
                with self.assertRaisesRegex(ValueError, "request changed"):
                    self.ask(
                        challenges=ctrl,
                        events=self.events[:2],
                        expected_binding=binding,
                    )
        self.owner.correct(ref[0], 0, 1, "high")
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "stale endpoints"):
            self.ask(challenges=[ref])
        self.owner.correct(ref[0], 4, 1, "high")
        self.owner = self.live()
        changed = [(ref[0], 0, 2, 4, 2)]
        self.assertEqual(
            self.ask(challenges=changed, events=self.events[:1])["results"][0]["text"],
            "high",
        )
        self.owner.withdraw(ref[0])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "missing source"):
            self.ask(challenges=changed)

    def test_independent_challenges_must_be_visible_and_current(self):
        other = self.challenge(31, "high", "second")
        ref = self.challenge(216, blank=True)
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("payload")
        ):
            for ctrl in [
                [],
                [other],
                [self.refs[1]],
                [ref, ref],
                [(self.key, 0, 1, 4, 1)],
            ]:
                with self.assertRaises(ValueError):
                    self.ask(challenges=ctrl)
        with self.assertRaisesRegex(ValueError, "unusable challenge"):
            self.ask(challenges=[ref], events=self.events[:1])
        self.assertEqual(self.first.calls + self.second.calls, 0)
        self.owner.relate([ref[0], self.key])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "related sources"):
            self.ask(challenges=[ref])

    def test_withdraw_challenge_during_encoding(self):
        ref = self.challenge()

        def withdraw(im):
            self.owner.withdraw(ref[0])
            return [1, 0]

        with (
            patch.object(self.first, "image", side_effect=withdraw),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.ask(challenges=[ref], events=self.events[:1])
        self.assertEqual(self.second.calls, 0)


@unittest.skipUnless(DEPS, "public video stack")
class ChallengeDecisions(unittest.TestCase):
    def test_one_view_can_veto_but_no_control_can_vote(self):
        from project_lab.event_review import _veto

        yes = dict(status="suggestion", text="high")
        held = dict(status="insufficient", reason="withheld")
        a = [[1.0, 0.0]] * 5
        b = [[0.0, 1.0]] * 5
        support = [("high", (a, a), True), ("low", (b, b), True)]
        for rival in ((a, b), (b, a)):
            veto = _veto(support, [("low", rival, True)])
            self.assertEqual(
                veto(yes, (a, a)), dict(status="insufficient", reason="review_conflict")
            )
            self.assertEqual(veto(held, (b, b)), held)
        self.assertEqual(_veto(support, [("high", (a, a), True)])(yes, (a, a)), yes)
