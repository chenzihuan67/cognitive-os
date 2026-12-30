"""Project-local visual labels require multiple current, distinct approved references."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab import visual


class Encoder:
    identity = "corners-test-only"
    dimension = 2

    def image(self, im):
        x = im.getpixel((0, 0))[0]
        return [x, 256 - x]


@unittest.skipUnless(DEPS, "optional pictures")
class Visual(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve()
        self.root = self.path / "root"
        create(self.root)
        self.model = Encoder()
        self.data = [
            self.tile(i, term)
            for i, term in ((245, "日"), (212, "日"), (4, "夜"), (36, "夜"))
        ]
        self.key = self.tile(229, None)[0]
        self.live().index(self.model)

    def live(self):
        return Project(self.root, head(self.root))

    def tile(self, value, term, scope="study", flat=False):
        from PIL import Image

        im = Image.new("RGB", (32, 32), (value, 0, 0))
        if not flat:
            im.putpixel((8, 8), (0, 255, 255))
        p = self.path / "source.png"
        im.save(p)
        k = self.live().add([p], scope=scope)
        if term:
            self.live().correct(k, 0, 0, term)
        return (k, 0, 1)

    def test_every_query_bound_no_inference_no_write(self):
        version = head(self.root)
        with (
            patch.object(
                self.model, "image", side_effect=AssertionError("no inference")
            ),
            patch("media_lab.vision.Onnx", return_value=self.model),
        ):
            p = self.live()
            result = p.visual_lesson(self.key, 0, self.model, self.data)
            self.assertEqual(result["text"], "日")
            self.assertEqual(len(result["references"]), 4)
            self.assertEqual(result["support"], sorted(self.data[:2]))
            self.assertFalse(result["confirmed"])
            argv = [
                str(self.root),
                "--expected",
                version,
                "visual-lesson",
                "siglip",
                "unused",
                self.key,
                "0",
            ]
            for k, n, r in reversed(self.data):
                argv += ["--from-example", k, str(n), str(r)]
            self.assertEqual(run(argv), result)
        self.assertEqual(head(self.root), version)

    def test_duplicate_unknown_and_blank(self):
        for target, reason in [
            (self.tile(128, None), "weak"),
            (self.tile(185, None, flat=True), "blank"),
        ]:
            self.live().index(self.model)
            result = self.live().visual_lesson(target[0], 0, self.model, self.data)
            self.assertNotIn("text", result)
            self.assertEqual(result["reason"], reason)
        rival = self.tile(246, "夜")
        self.live().index(self.model)
        self.assertEqual(
            self.live().visual_lesson(self.key, 0, self.model, self.data + [rival])[
                "reason"
            ],
            "duplicate",
        )

    def test_bad_scopes_stale_and_conflicting_labels(self):
        other = self.tile(55, "夜", "unrelated")
        self.live().index(self.model)
        for extra in (other, self.data[1], (self.key, 0, 1)):
            with self.assertRaises(ValueError):
                self.live().visual_lesson(self.key, 0, self.model, self.data + [extra])
        self.live().correct(*self.data[0], "夜")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().visual_lesson(self.key, 0, self.model, self.data)
        with self.assertRaisesRegex(ValueError, "two sources"):
            self.live().visual_lesson(
                self.key, 0, self.model, [(self.data[0][0], 0, 2)] + self.data[1:]
            )
        self.live().correct(self.key, 0, 0, "decided")
        with self.assertRaisesRegex(ValueError, "reviewed"):
            self.live().visual_lesson(self.key, 0, self.model, self.data)

    def test_cache_removed_during_decision(self):
        view = self.live()

        def drop(*args):
            view.drop_index(self.model)
            return True

        with (
            patch.object(visual, "_check_image", drop),
            self.assertRaisesRegex(ValueError, "missing"),
        ):
            view.visual_lesson(self.key, 0, self.model, self.data)

    def test_withdrawal_and_reload(self):
        old = self.live()

        def expire(*args):
            old.withdraw(self.data[0][0])
            return True

        with patch.object(visual, "_distinct", expire), self.assertRaises(ValueError):
            old.visual_lesson(self.key, 0, self.model, self.data)
        with self.assertRaises(KeyError):
            self.live().visual_lesson(self.key, 0, self.model, self.data)

    def test_different_model_and_move(self):
        alternate = Encoder()
        alternate.identity = "other"
        with self.assertRaisesRegex(ValueError, "missing"):
            self.live().visual_lesson(self.key, 0, alternate, self.data)
        next_root = self.path / "next"
        p = self.live()
        updated = p.handover(next_root)
        with self.assertRaises(ValueError):
            p.visual_lesson(self.key, 0, self.model, self.data)
        active = Project(next_root, updated)
        with self.assertRaisesRegex(ValueError, "missing"):
            active.visual_lesson(self.key, 0, self.model, self.data)
        active.index(alternate)
        self.assertEqual(
            active.visual_lesson(self.key, 0, alternate, self.data)["text"], "日"
        )

    def test_video_frame_and_same_item_denied(self):
        from project_lab.test_changes import film

        file = self.path / "target.mp4"
        film(file, range(8), [228] * 8, patterned=True)
        key = self.live().add([file], scope="study")
        self.live().index(self.model)
        result = self.live().visual_lesson(key, 0, self.model, self.data)
        self.assertEqual(result["text"], "日")
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.live().visual_lesson(key, 0, self.model, self.data + [(key, 1, 1)])

    def test_relate_and_expire_labels_on_separation(self):
        import media_lab.lessons as lessons

        ids = [k for k, n, r in self.data[:2]]
        p = self.live()
        p.relate(ids)
        with self.assertRaisesRegex(ValueError, "related visual"):
            self.live().visual_lesson(self.key, 0, self.model, self.data)
        v = self.live()._view
        prior = lessons.suggest(
            v, self.model, self.key, 0, self.data, expected=v.expected
        )
        self.assertEqual(prior["status"], "insufficient")
        self.assertEqual(self.live().separate(ids)["visual_expired"], 2)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().visual_lesson(self.key, 0, self.model, self.data)
        fresh = [(k, n, 2 if k in ids else r) for k, n, r in self.data]
        self.assertEqual(
            self.live().visual_lesson(self.key, 0, self.model, fresh)["text"], "日"
        )

    def test_spelling_collision_and_missing_rival(self):
        x = self.tile(33, "Ａ")
        y = self.tile(65, "A")
        self.live().index(self.model)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.live().visual_lesson(self.key, 0, self.model, self.data + [x, y])


class Validation(unittest.TestCase):
    def test_disjoint_inputs(self):
        from project_lab.transfer_trial import config

        self.assertEqual(len(config()["samples"]), 44)

    def test_no_credit_for_abstaining_on_known_class(self):
        from project_lab.transfer_trial import score, LABELS

        case = dict(
            text=LABELS[0], forced=LABELS[1], nearest=None, lesson=None, reason="weak"
        )
        gold = dict(a=LABELS[1], b=LABELS[2])
        result = score(dict(rows=dict(a=case, b=case)), gold)
        self.assertEqual(result["lesson"]["withheld"], 1)
        self.assertEqual(result["lesson"]["correct"], 0)
        self.assertEqual(result["forced"]["outside_withheld"], 0)
        self.assertEqual(result["text_to_forced"], dict(gained=1, lost=0))
