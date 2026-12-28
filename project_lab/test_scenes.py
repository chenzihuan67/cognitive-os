"""Five real decoded frames still count as one independent source."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.vision import profile
from project_lab import scenes, video_trial
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.test_indexes import Fixed


class Recipe(unittest.TestCase):
    def test_existing_extraction_fingerprint_and_opt_in(self):
        from media_lab.decode import profile as recipe
        from media_lab.portable import digest, encoded

        assets = [dict(kind="mp4")]
        with patch("importlib.metadata.version", return_value="same"):
            old = "media-extract/2:" + digest(encoded([[("av", "same")], None]))
            self.assertEqual(recipe(assets), old)
            self.assertEqual(recipe(assets, scene_marks=False), old)
            self.assertNotEqual(recipe(assets, scene_marks=True), old)
            for bad in (0, 1, None, "false"):
                with self.assertRaises(ValueError):
                    recipe(assets, scene_marks=bad)
            with self.assertRaises(ValueError):
                recipe([dict(kind="png")], scene_marks=True)

    def test_extra_frames_do_not_turn_one_speech_engine_into_two(self):
        from media_lab.library import Library
        from media_lab.speech_review import review
        from media_lab.decode import unit

        with tempfile.TemporaryDirectory() as d:
            base = Path(d).resolve()
            path = base / "stub.mp4"
            path.write_bytes(b"stub")
            db = Library.create(base / "db")
            words = [unit("speech", "sample", [0, 10, 1, 10])]
            with (
                patch("importlib.metadata.version", return_value="same"),
                patch("media_lab.decode.extract", return_value=words),
                patch("media_lab.speech_review.transcribe", return_value=words),
            ):
                k = db.add([path], speech=base, scene_marks=True)
                self.assertFalse(review(db, k, base, "tiny")["distinct_profile"])
                self.assertTrue(review(db, k, base, "base")["distinct_profile"])


@unittest.skipUnless(DEPS, "public movie stack")
class MarkedImport(unittest.TestCase):
    def movie(self, folder, n=70):
        from PIL import Image
        from media_lab.pilot_fixtures import movie

        path = folder / "trial.mp4"
        movie(
            path,
            [
                Image.new("RGB", (64, 48), (20 if i < 26 else 190, 30, 41))
                for i in range(n)
            ],
            rate=10,
        )
        return path

    def test_full_window_hits_and_existing_samples_retained(self):
        from media_lab.decode import video
        from project_lab.perception_trial import select

        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            path = self.movie(root)
            raw = path.read_bytes()
            sparse = [s for s, _ in video(raw)]
            project = root / "lab"
            cmd = [
                str(project),
                "--expected",
                create(project),
                "add",
                str(path),
                "--scene-marks",
            ]
            with patch("media_lab.decode.video", wraps=video) as decode:
                k = run(cmd)["item"]
                self.assertEqual(decode.call_count, 1)
            owner = Project(project, head(project))
            with owner._view.transaction() as (_, doc):
                units = doc["items"][k]["units"]
            stored = [u["span"] for u in units]
            self.assertTrue(all(s in stored for s in sparse))
            self.assertLessEqual(len(stored), len(sparse) + 5)
            proof = scenes._sampling(units, 0, len(units) - 1)
            self.assertEqual(proof["displayed_at_mark"], [True] * 5)
            self.assertEqual(
                [s[0] for s in proof["spans"]], [n for n, _ in select(raw)]
            )
            with patch("media_lab.decode.video", side_effect=AssertionError):
                self.assertEqual(owner.add([path], scene_marks=True), k)
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    owner.add([path])

    def test_short_failure_no_commit_and_default_remains_separate(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            p = self.movie(root, 4)
            mark = create(root / "project")
            owner = Project(root / "project", mark)
            with self.assertRaisesRegex(ValueError, "share a frame"):
                owner.add([p], scene_marks=True)
            self.assertEqual(head(root / "project"), mark)
            owner.add([p])
            current = head(root / "project")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                Project(root / "project", current).add([p], scene_marks=True)
            self.assertEqual(head(root / "project"), current)

    def test_missing_ticks_and_truncated_stream_rejected(self):
        from contextlib import nullcontext
        from fractions import Fraction
        from types import SimpleNamespace as NS
        from media_lab.decode import video
        import numpy as np

        tick = Fraction(1, 10)

        def mock_video(pts, duration):
            stream = NS(
                start_time=0,
                duration=duration,
                time_base=tick,
                frames=len(pts),
                codec_context=NS(name="mpeg4", width=64, height=48),
            )

            class Streams(list):
                video = [stream]

            small = NS(to_ndarray=lambda: np.zeros((36, 64), dtype="uint8"))
            samples = [
                NS(
                    pts=t,
                    duration=1,
                    time_base=tick,
                    rotation=0,
                    width=64,
                    height=48,
                    reformat=lambda **kw: small,
                )
                for t in pts
            ]
            return nullcontext(
                NS(streams=Streams([stream]), decode=lambda s: iter(samples))
            )

        for frames, duration in [
            (range(1, 11), 11),
            ([0, 1, 2, 4, 5, 6, 7, 8, 9], 10),
            (range(10), 11),
        ]:
            with (
                patch(
                    "media_lab.decode.opened", return_value=mock_video(frames, duration)
                ),
                self.assertRaisesRegex(ValueError, "scene clock"),
            ):
                list(video(b"0000ftyp", scene_marks=True))
        for conflicting in [dict(targets={1}), dict(continuous=True)]:
            with self.assertRaisesRegex(ValueError, "incompatible"):
                list(video(b"0000ftyp", scene_marks=True, **conflicting))


class Window(unittest.TestCase):
    def test_different_durations_and_missing_clocks(self):
        units = [dict(channel="frame", span=[i, i + 1, 1, 10]) for i in range(10)]
        self.assertEqual(scenes.slots(units, 0, 9), [1, 3, 5, 7, 9])
        units[-1]["span"][1] = 100
        self.assertEqual(scenes.slots(units, 0, 9), [5, 6, 7, 8, 9])
        units[4] = units[3]
        with self.assertRaises(ValueError):
            scenes.slots(units, 0, 9)
        with self.assertRaises(ValueError):
            scenes.slots(units, 0, 3)

    def test_repeated_pts_in_another_timebase(self):
        units = [dict(channel="frame", span=[i, i + 1, 1, 10]) for i in range(5)]
        units[-1]["span"] = [3, 4, 1, 5]
        with self.assertRaisesRegex(ValueError, "mixed clocks"):
            scenes.slots(units, 0, 4)

    @unittest.skipUnless(DEPS, "public movie stack")
    def test_half_open_boundary_matches_full_video_trial(self):
        from PIL import Image
        from media_lab.pilot_fixtures import movie
        from media_lab.decode import video
        from project_lab.perception_trial import select

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock.mp4"
            movie(
                path,
                [Image.new("RGB", (64, 48), (i * 20, 100, 50)) for i in range(10)],
                rate=10,
            )
            blob = path.read_bytes()
        units = [
            dict(channel="frame", span=span) for span, _ in video(blob, continuous=True)
        ]
        chosen = [units[i]["span"][0] for i in scenes.slots(units, 0, 9)]
        self.assertEqual(chosen, [pts for pts, _ in select(blob)])

    def test_same_frames_distinct_sparse_windows(self):
        units = [
            dict(channel="frame", span=[i, i + 1, 1, 10])
            for i in [0, 1, 10, 20, 30, 40, 50, 60, 69]
        ]
        a, b = [scenes._sampling(units, n, 8) for n in (0, 1)]
        self.assertEqual(a["positions"], b["positions"])
        self.assertEqual(a["displayed_at_mark"], [False] * 5)
        self.assertEqual(a["window"], [0, 8])
        self.assertEqual(b["window"], [1, 8])
        self.assertNotEqual(a["window_spans"], b["window_spans"])

    def test_long_frame_cannot_count_as_three_independent_observations(self):
        pts = [0, 5, 6, 7, 8, 9]
        units = [
            dict(channel="frame", span=[a, b, 1, 10]) for a, b in zip(pts, pts[1:])
        ]
        proof = scenes._sampling(units, 0, 4)
        self.assertEqual(proof["positions"], list(range(5)))
        self.assertEqual(proof["displayed_at_mark"], [True, False, False, False, True])

    def test_alternate_never_moves_beyond_scope_or_reuses_frames(self):
        units = [dict(channel="frame", span=[n, n + 1, 1, 16]) for n in range(20)]
        a = scenes._sampling(units, 5, 14)
        b = scenes._alternate(units, a)
        self.assertEqual(sorted(a["positions"] + b["positions"]), list(range(5, 15)))
        self.assertIsNone(scenes._alternate(units, scenes._sampling(units, 5, 13)))
        # Ten observations may still leave a fifth with no alternative.
        units[-1]["span"] = [100, 101, 1, 16]
        self.assertIsNone(scenes._alternate(units, scenes._sampling(units, 0, 19)))

    def test_alt_cannot_release_a_withheld_primary(self):
        decision = dict(status="insufficient", reason="withheld")
        self.assertEqual(
            scenes._cross_vote(decision, dict(status="suggestion", text="A")), decision
        )
        self.assertNotIn(
            "text", scenes._cross_vote(dict(status="suggestion", text="A"), decision)
        )

    def test_manifest_membership(self):
        pool = video_trial.plan()
        self.assertEqual(len(pool["teach"]), 23)
        self.assertEqual(len(pool["held"]), 22)
        self.assertEqual(len(pool["media"]), 37)
        self.assertFalse(set(pool["media"]) & set(pool["held"]))


@unittest.skipUnless(DEPS, "video decoding")
class Decisions(unittest.TestCase):
    def test_one_source_and_time_veto(self):
        import numpy as np

        def clip(angle):
            theta = np.deg2rad(angle)
            return np.tile([np.cos(theta), np.sin(theta)], (5, 1))

        pos = [
            (term, clip(a), True)
            for term, a in [("a", 0), ("a", 12), ("b", 80), ("b", 96)]
        ]
        steady = clip(6)
        mixed = steady.copy()
        mixed[:2] = clip(90)[:2]
        tests = [
            (steady, True),
            (clip(12), True),
            (steady, False),
            (mixed, True),
            (clip(47), True),
            (clip(46), True),
        ]
        out = scenes.predict(pos, tests)
        self.assertEqual(
            out[:4],
            [
                ("a", None),
                (None, "duplicate"),
                (None, "blank"),
                (None, "time_sensitive"),
            ],
        )
        self.assertEqual(out[4], (None, "tie"))
        self.assertEqual(out[5], (None, "source_sensitive"))
        with self.assertRaises(ValueError):
            scenes.predict(pos[:3], tests)
        with self.assertRaises(ValueError):
            scenes.predict(pos, [(steady[:4], True)])

    def test_evidence_survives_two_vetoes_without_exposing_a_guess(self):
        import numpy as np

        def clip(angle):
            t = np.deg2rad(angle)
            return np.tile([np.cos(t), np.sin(t)], (5, 1))

        refs = [
            (k, clip(a), True) for k, a in [("a", 0), ("a", 12), ("b", 80), ("b", 96)]
        ]
        m = clip(16)
        m[:2] = clip(90)[:2]
        queries = [(m, True), (clip(47), True), (m, False)]
        both, tie, blank = scenes._checks(refs, queries)
        positions = [4, 6, 9, 15, 22]
        self.assertEqual(
            both.trace(positions),
            dict(
                changed_source_indexes=[1, 3],
                withheld_source_indexes=[],
                dissenting_positions=[4, 6],
            ),
        )
        self.assertEqual(both.decision(), (None, "source_sensitive"))
        self.assertIsNone(tie.trace(positions))
        self.assertIsNone(blank.trace(positions))
        self.assertEqual(
            [x.decision() for x in (both, tie, blank)], scenes.predict(refs, queries)
        )
        (ambiguous,) = scenes._checks(refs, [(clip(44), True)])
        self.assertEqual(ambiguous.changed, (3,))
        self.assertEqual(ambiguous.withheld, (1,))
        self.assertEqual(ambiguous.decision(), (None, "source_sensitive"))
        for i in range(len(refs)):
            row = clip(16)
            row[:2] = clip(90)[:2]
            support = [
                (name, samples[0])
                for j, (name, samples, _) in enumerate(refs)
                if j != i
            ]
            choice = scenes.classifier(support)(scenes.unit(row.mean(axis=0)))
            self.assertEqual(choice != both.winner, i in both.changed)

    def test_strict_frames_can_hold_a_stable_pooled_winner(self):
        import numpy as np

        def clip(angles):
            a = np.deg2rad(angles)
            return np.stack([np.cos(a), np.sin(a)], axis=1)

        refs = [
            (name, clip([angle] * 5), True)
            for name, angle in (("a", 0), ("a", 12), ("b", 80), ("b", 96))
        ]
        # Pooled class never changes. Two individual frames stop supporting it
        # when either of two different examples is removed.
        target = clip([15, 15, 15, 45, 45])
        (original,) = scenes._checks(refs, [(target, True)])
        (strict,) = scenes._checks(refs, [(target, True)], strict_frames=True)
        self.assertEqual(original.decision(), ("a", None))
        self.assertEqual(strict.decision(), (None, "frame_source_sensitive"))
        self.assertEqual(strict.changed, ())
        self.assertEqual(strict.dissent, ())
        self.assertEqual(strict.trace(range(5))["fragile_source_indexes"], [1, 3])
        self.assertNotIn("fragile_source_indexes", original.trace(range(5)))
        for invalid in (None, 1, "yes"):
            with self.assertRaises(ValueError):
                scenes._checks(refs, [(target, True)], strict_frames=invalid)

    def test_stop_between_pooled_source_and_frame_checks(self):
        import numpy as np

        def clip(angle):
            theta = np.deg2rad(angle)
            return np.tile([np.cos(theta), np.sin(theta)], (5, 1))

        refs = [
            (name, clip(a), True)
            for name, a in (("a", 0), ("a", 12), ("b", 80), ("b", 96))
        ]
        target = [(clip(6), True)]
        build = scenes.classifier

        def observe(*args, **kw):
            choose = build(*args, **kw)

            def vote(q):
                seen.append(choose(q))
                return seen[-1]

            return vote

        def checkpoint():
            if len(seen) >= boundary:
                raise ValueError("trial ended")

        with patch.object(scenes, "classifier", observe):
            # Pooled vote, four sources, five frames, then strict witnesses.
            for boundary in (1, 5, 10):
                seen = []
                with (
                    self.subTest(after=boundary),
                    self.assertRaisesRegex(ValueError, "trial ended"),
                ):
                    scenes._checks(
                        refs, target, strict_frames=True, checkpoint=checkpoint
                    )
                self.assertEqual(len(seen), boundary)

    def test_mean_degeneracy_and_plateau(self):
        import numpy as np

        angles = np.arange(5) * 2 * np.pi / 5
        cycle = np.stack([np.cos(angles), np.sin(angles)], axis=1)
        self.assertEqual(
            scenes.predict(
                [("a", cycle, True)] * 2 + [("b", cycle, True)] * 2, [(cycle, True)]
            ),
            [(None, "degenerate")],
        )
        self.assertIsNone(
            scenes.classifier([("a", np.ones(3)), ("b", np.ones(3))])(np.ones(3))
        )


@unittest.skipUnless(DEPS, "video decoding")
class ProjectScenes(unittest.TestCase):
    def setUp(self):
        from media_lab.pilot_fixtures import movie
        from PIL import Image

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base = Path(d.name).resolve()
        root = base / "library"
        create(root)
        self.root = root
        self.refs = []
        for i, red in enumerate([245, 209, 15, 55, 226]):
            images = []
            for j in range(5):
                im = Image.new("RGB", (64, 48), (red, 60, 12))
                im.paste((23, 211, 180), (10 + j, 10, 25 + j, 25))
                images.append(im)
            p = base / "clip.mp4"
            movie(p, images, rate=1)
            k = self.live().add([p], "demo")
            if i < 4:
                for n in (0, 4):
                    self.live().correct(k, n, 0, "A" if i < 2 else "B")
                self.refs.append([k, 0, 1, 4, 1])
            else:
                self.target = (k, 0, 4)
        self.owner = self.live()
        self.profiles = []
        for model in [Fixed(), Fixed(3, "second")]:
            self.owner.index(model)
            self.profiles.append(profile(model))

    def live(self):
        return Project(self.root, head(self.root))

    def ask(self, scope="demo", **kw):
        return self.owner.scene_lessons(
            scope, *self.profiles, self.refs, [self.target], **kw
        )

    def test_cross_sample_no_promotion_or_inherited_grant(self):
        before = self.ask()
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.ask(cross_sample=True, expected_binding=before["binding"])
        second = self.ask(cross_sample=True)
        self.assertNotEqual(before["binding"], second["binding"])
        answer = second["results"][0]
        self.assertEqual(answer["reason"], "missing_alternate_frames")
        self.assertIsNone(answer["alternate"])
        self.assertNotIn("text", answer)
        with self.assertRaises(ValueError):
            self.ask(cross_sample=1)
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.ask(expected_binding=second["binding"])

    def test_disjoint_check_keeps_or_suppresses_without_second_decode(self):
        from media_lab import decode
        from media_lab.pilot_fixtures import movie
        from PIL import Image

        targets = []
        for other in [226, 35]:
            path = self.root.parent / "ten.mp4"
            pictures = []
            for i in range(10):
                image = Image.new("RGB", (64, 48), (226 if i % 2 else other, 60, 12))
                image.paste((23, 211, 180), (10 + i, 10, 25 + i, 25))
                pictures.append(image)
            movie(path, pictures, rate=1)
            key = self.live().add([path], "demo")
            targets.append((key, 0, 9))
        self.owner = self.live()
        for model in [Fixed(), Fixed(3, "second")]:
            self.owner.index(model)
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "scene-lessons",
            "demo",
            *self.profiles,
        ]
        for ref in self.refs:
            args.extend(["--example", *map(str, ref)])
        for target in targets:
            args.extend(["--target", *map(str, target)])
        primary = run(args)
        self.assertEqual([r["text"] for r in primary["results"]], ["A", "A"])
        with patch.object(decode, "frames", wraps=decode.frames) as frames:
            checked = run(args + ["--cross-sample", "--strict-frames"])
        self.assertEqual(frames.call_count, 6)
        self.assertEqual(checked["model_calls"], 0)
        self.assertFalse(checked["committed"])
        a, b = checked["results"]
        self.assertEqual(a["text"], "A")
        self.assertEqual(b["reason"], "sample_sensitive")
        self.assertNotIn("text", b)
        for row in (a, b):
            self.assertFalse(row["confirmed"])
            self.assertEqual(row["positions"], [1, 3, 5, 7, 9])
            self.assertEqual(row["alternate"]["positions"], [0, 2, 4, 6, 8])
        with self.assertRaisesRegex(ValueError, "request changed"):
            run(args + ["--cross-sample", "--binding", checked["binding"]])
        self.assertEqual(
            checked,
            run(
                args
                + ["--cross-sample", "--strict-frames", "--binding", checked["binding"]]
            ),
        )

    def test_cli_replay_scope_order_and_no_model(self):
        before = self.owner.indexes()
        result = self.ask()
        (row,) = result["results"]
        self.assertEqual(row["text"], "A")
        self.assertFalse(
            row["confirmed"] or result["committed"] or result["model_calls"]
        )
        self.assertEqual(row["positions"], list(range(5)))
        self.assertEqual(row["window"], [0, 4])
        self.assertEqual(row["displayed_at_mark"], [True] * 5)
        self.assertTrue(row["center_agreement"])
        self.assertTrue(all(s["window"] == [0, 4] for s in result["sources"]))
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "scene-lessons",
            "demo",
            *self.profiles,
            "--target",
            *map(str, self.target),
            "--binding",
            result["binding"],
        ]
        for r in reversed(self.refs):
            args += ["--example", *map(str, r)]
        with patch("media_lab.vision.Onnx", side_effect=AssertionError):
            self.assertEqual(result, run(args))
        self.assertEqual(self.owner.indexes(), before)
        with self.assertRaises(ValueError):
            self.ask("other")
        with self.assertRaises(ValueError):
            self.ask(expected_binding="0" * 64)
        self.profiles.reverse()
        with self.assertRaises(ValueError):
            self.ask(expected_binding=result["binding"])

    def test_strict_frames_has_a_separate_binding_and_no_model(self):
        old = self.ask()
        with patch("media_lab.vision.Onnx", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.ask(strict_frames=True, expected_binding=old["binding"])
            new = self.ask(strict_frames=True)
            self.assertNotEqual(old["binding"], new["binding"])
            self.assertEqual(new["model_calls"], 0)
            self.assertFalse(new["committed"])
            args = [
                str(self.root),
                "--expected",
                head(self.root),
                "scene-lessons",
                "demo",
                *self.profiles,
                "--target",
                *map(str, self.target),
                "--binding",
                new["binding"],
                "--strict-frames",
            ]
            for ref in self.refs:
                args += ["--example", *map(str, ref)]
            self.assertEqual(run(args), new)
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.ask(expected_binding=new["binding"])
            for trace in new["results"][0]["review"]:
                self.assertIn("fragile_source_indexes", trace)

    def test_unchanged_scene_vectors_after_handover(self):
        self._transfer_check(restore=False)

    def test_unchanged_scene_vectors_after_recovery(self):
        self._transfer_check(restore=True)

    def _transfer_check(self, *, restore):
        from project_lab.recovery import recover

        def both():
            return [self.ask(strict_frames=k) for k in (False, True)]

        def rebuild():
            self.owner.drop_index(Fixed())
            self.owner.index(Fixed())

        state = self.owner.indexes()
        initial = both()
        rebuild()
        later = both()
        self.assertNotEqual(initial[0]["binding"], later[0]["binding"])
        target = self.root.parent / "successor"
        if restore:
            backup = self.root.parent / "copy"
            self.owner.recovery_copy(backup)
            recover(self.root, head(self.root), backup, destination=target)
        else:
            self.owner.handover(target)
        self.root = target
        self.owner = self.live()
        for encoder in (Fixed(), Fixed(3, "second")):
            self.owner.index(encoder)
        for before in (initial, later):
            self.assertEqual(state, self.owner.indexes())
            with patch.object(
                self.owner._view, "asset", side_effect=AssertionError("payload")
            ):
                for strict, old in zip((False, True), before, strict=True):
                    with self.assertRaisesRegex(ValueError, "request changed"):
                        self.ask(strict_frames=strict, expected_binding=old["binding"])
            fresh = both()
            self.owner = self.live()
            for strict, old, new in zip((False, True), before, fresh, strict=True):
                self.assertEqual(old["results"], new["results"])
                self.assertNotEqual(old["binding"], new["binding"])
                self.assertEqual(
                    self.ask(strict_frames=strict, expected_binding=new["binding"]), new
                )
            rebuild()

    def test_withdrawal_stops_later_picture_checks(self):
        original = scenes.transitions.usable
        checked = []

        def remove(*args):
            result = original(*args)
            if not checked:
                self.live().withdraw(self.target[0])
            checked.append(result)
            return result

        with (
            patch.object(scenes.transitions, "usable", side_effect=remove),
            patch.object(scenes, "_checks", wraps=scenes._checks) as scores,
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.ask()
        self.assertEqual(len(checked), 1)
        scores.assert_not_called()

    def test_unchanged_material_cannot_outlive_retirement_during_scoring(self):
        original = scenes.classifier
        built = []

        def retire(*args, **kwargs):
            result = original(*args, **kwargs)
            if not built:
                self.live().drop_index(Fixed())
            built.append(True)
            return result

        with (
            patch.object(scenes, "classifier", side_effect=retire),
            self.assertRaisesRegex(ValueError, "retired during review"),
        ):
            self.ask(strict_frames=True)
        self.assertEqual(len(built), 1)

    def test_stale_after_identical_replacement_during_review(self):
        inventory = self.owner.indexes()
        request = self.ask()["binding"]
        real = scenes.transitions.usable
        seen = []

        def rebuild(*args):
            if not seen:
                seen.append(True)
                self.live().drop_index(Fixed())
                self.live().index(Fixed())
            return real(*args)

        with (
            patch.object(scenes.transitions, "usable", side_effect=rebuild),
            self.assertRaisesRegex(ValueError, "retired during review"),
        ):
            self.ask(expected_binding=request)
        self.assertEqual(self.owner.indexes(), inventory)
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.ask(expected_binding=request)
        self.assertNotEqual(request, self.ask()["binding"])

    def test_indexed_explanations_are_limited_to_the_returned_evidence(self):
        left = scenes._Check("internal", "source_sensitive", (0, 2), (1, 4))
        right = scenes._Check("other", None, (), ())
        with patch.object(scenes, "_checks", side_effect=[[left], [right]]):
            out = self.ask()
        (row,) = out["results"]
        self.assertEqual(row["status"], "insufficient")
        self.assertFalse(row["center_agreement"])
        self.assertNotIn("text", row)
        self.assertNotIn("internal", str(out))
        self.assertNotIn("other", str(out))
        self.assertEqual(
            row["review"],
            [
                dict(
                    changed_source_indexes=[0, 2],
                    withheld_source_indexes=[],
                    dissenting_positions=[1, 4],
                ),
                dict(
                    changed_source_indexes=[],
                    withheld_source_indexes=[],
                    dissenting_positions=[],
                ),
            ],
        )
        self.assertEqual(
            [s["item"] for s in out["sources"]], sorted(r[0] for r in self.refs)
        )

    def test_same_video_or_conflicting_review(self):
        key = self.refs[0][0]
        with self.assertRaises(ValueError):
            self.owner.scene_lessons("demo", *self.profiles, self.refs, [(key, 0, 4)])
        self.owner.correct(key, 2, 0, "conflicting")
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.ask()

    def test_revocation_during_decode(self):
        old = scenes.transitions.usable

        def change(*a):
            if not getattr(self, "revoked", False):
                self.owner.withdraw(self.refs[0][0])
                self.revoked = True
            return old(*a)

        with (
            patch.object(scenes.transitions, "usable", side_effect=change),
            self.assertRaises(ValueError),
        ):
            self.ask()

    def test_one_pass_and_bad_inventory(self):
        from media_lab import decode

        with patch.object(decode, "frames", wraps=decode.frames) as frames:
            self.ask()
        self.assertEqual(frames.call_count, 5)
        with patch.object(scenes.indexes, "inspect", return_value={}):
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                self.ask()

    def test_revised_window_or_linked_origin(self):
        self.owner.relate([self.refs[0][0], self.target[0]])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "related sources"):
            self.ask()


@unittest.skipUnless(DEPS, "video stack")
class Record(unittest.TestCase):
    def test_prediction_checkpoint_and_replacement_counts(self):
        import numpy as np
        from project_lab import perception_trial as pt
        from media_lab.portable import digest

        def make(i):
            rng = np.random.default_rng(i)
            vectors = {}
            for tag, n in (("siglip", 768), ("openclip32", 512)):
                sample = rng.normal(size=(5, n))
                sample /= np.linalg.norm(sample, axis=1, keepdims=True)
                vectors[tag] = sample.astype("<f4").tobytes().hex()
            return dict(vectors=vectors, pts=[1, 4, 7, 9, 15], flat=False)

        with (
            patch.object(pt, "fingerprint", return_value="synthetic"),
            tempfile.TemporaryDirectory() as td,
        ):
            root = Path(td).resolve()
            p = root / "x.mp4"
            p.write_bytes(b"fake")
            sha = digest(p.read_bytes())
            pt.checkpoint(
                root / (sha + ".json"), [video_trial.cache_id(), sha], make(0)
            )
            rows = {"x": (p, sha, [1, 4, 7, 9, 15])}
            with patch.object(video_trial, "Onnx", side_effect=AssertionError):
                self.assertEqual(video_trial.measure(root, rows, root)["reused"], 1)
            with self.assertRaises(ValueError):
                video_trial.measure(root, {"x": (p, sha, [1, 3, 7, 9, 15])}, root)
        text = {"siglip": np.eye(4, 768), "openclip32": np.eye(4, 512)}
        guessed = video_trial.replay(
            [(i % 2, make(i)) for i in range(4)], [make(6)], text
        )
        self.assertEqual(set(guessed), {"agreement", "siglip", "openclip32"})
        self.assertEqual(set(guessed["agreement"]), set(video_trial.METHODS))
        label = {
            name: {k: v[0] for k, v in rows.items()} for name, rows in guessed.items()
        }
        summary = video_trial.totals({"x": label}, {"x": 3}, {0, 1})
        self.assertEqual(
            summary["agreement"]["stable"]["novel_held"]
            + summary["agreement"]["stable"]["novel_wrong"],
            1,
        )
