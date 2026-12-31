from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import transitions, transition_trial as trial, state_score, state_media
from project_lab.ephemeral import Grid
from project_lab.__main__ import run
from project_lab.project import create, Project, head


class Plan(unittest.TestCase):
    def test_disjoint_held_out(self):
        from project_lab.action_plan import sources

        data = state_media.plan()
        self.assertTrue(set(data).isdisjoint(sources()))
        self.assertEqual(len({v["sha"] for v in data.values()}), 54)
        self.assertTrue(
            {v["sha"] for v in data.values()}.isdisjoint(
                {v[1] for v in sources().values()}
            )
        )
        self.assertEqual(set(data), set(state_score.split()))
        for x in data.values():
            self.assertEqual(set(x), {"sha", "frames", "windows"})
            (a, b), (c, d) = x["windows"]
            self.assertTrue(0 <= a < b < c < d < x["frames"])

    def test_score_unknown_does_not_shrink_denominator(self):
        v = state_score.report([((0, 1), [None, 1]), ((1, 0), [1, 1])])
        self.assertEqual(
            v, dict(questions=4, pairs=2, correct=2, wrong=1, withheld=1, both=0)
        )


@unittest.skipUnless(DEPS, "optional video stack")
class Changes(unittest.TestCase):
    def test_opposite_concurrent_ephemeral(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(
                pool.map(lambda tag: trial.exercise(tag, Grid()), (b"first", b"second"))
            )
        self.assertEqual(rows, [trial.expected(True), trial.expected(False)])

    def test_sign_check_on_known_support(self):
        from project_lab.state_sensitivity import assess

        refs = [([1, 0, n], [0, 1, n * n]) for n in (0.1, 0.25, 0.42, 0.59)]
        q = ([1, 0, 0], [0, 1, 0])
        v = assess(refs, [q, q[::-1]])
        self.assertEqual(
            (v["correct"], v["paired"], v["source_orientations"]), (1, 0, 16)
        )
        with self.assertRaises(ValueError):
            assess(refs, [q, (q[0], q[0])])

    def test_zero_gap_duplication_and_disagreement(self):
        q = ([1, 0, 0], [0, 1, 0])
        refs = [([1, 0, n], [0, 1, n * n]) for n in (0.2, 0.5, 0.75)]
        self.assertEqual(transitions.compare(q, refs)[:2], (0, None))
        self.assertEqual(transitions.compare(q[::-1], refs)[:2], (1, None))
        self.assertEqual(
            transitions.compare(([1, 0, 0],) * 2, refs)[:2], (None, "unchanged")
        )
        self.assertEqual(transitions.compare(q, refs[:2] + [q])[1], "repeated_change")
        self.assertEqual(
            transitions.compare(q, refs[:2] + [refs[2][::-1]])[1], "disagreement"
        )
        with self.assertRaises(ValueError):
            transitions.compare(q, refs[:2])

    def test_feature_codec_and_no_network(self):
        import numpy as np

        self.assertTrue(
            np.allclose(
                state_media.restore(state_media.array([3, 4], 2), 2), [0.6, 0.8]
            )
        )
        with self.assertRaises(ValueError):
            state_media.restore(state_media.array([3, 4], 2), 3)
        raw = trial.clip(1)
        row, images = state_media.endpoints(
            raw, {"windows": [[0, 1], [2, 3]], "frames": 4}
        )
        self.assertTrue(row["mismatch"])
        self.assertFalse(images)


@unittest.skipUnless(DEPS, "optional video stack")
class Owner(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name).resolve()
        self.root = self.folder / "work"
        create(self.root)
        self.model = Grid()
        self.refs = []
        for n in (0, 1, 3):
            self.refs.append(self.add(n))
        self.query = self.add(2, example=False)[0]
        self.live().index(self.model)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, n, *, scope="study", example=True):
        path = self.folder / "item.mp4"
        path.write_bytes(trial.clip(n))
        key = self.live().add([path], scope)
        if example:
            self.live().correct(key, 0, 0, "条纹")
            self.live().correct(key, 1, 0, "圆形")
        return (key, 0, 1, 1, 1)

    def result(self):
        return self.live().transition(self.query, 0, 1, self.model, self.refs)

    def test_cli_same_project_no_inference(self):
        before = head(self.root)
        args = [
            str(self.root),
            "--expected",
            before,
            "transition",
            "siglip",
            str(self.folder),
            self.query,
            "0",
            "1",
        ]
        for ref in self.refs:
            args.extend(["--pair", *map(str, ref)])
        with patch("media_lab.vision.Onnx", return_value=self.model):
            output = run(args)
            preview = run([*args, "--preview"])
        self.assertEqual(
            preview.pop("without"),
            [
                dict(
                    omitted=r[0], effect="lost", status="insufficient", reason="sources"
                )
                for r in sorted(self.refs)
            ],
        )
        self.assertEqual(output, preview)
        self.assertEqual((output["before"], output["after"]), ("条纹", "圆形"))
        self.assertFalse(output["confirmed"] or output["committed"])
        self.assertEqual(head(self.root), before)
        self.assertEqual(self.model.calls, 8)
        self.assertEqual(self.result(), output)

    def test_independent_previews_match_replay(self):
        self.refs.append(self.add(5))
        self.live().index(self.model)
        before = head(self.root)
        preview = self.live().transition(
            self.query, 0, 1, self.model, self.refs, preview=True
        )
        self.assertEqual(len(preview["without"]), 4)
        for row in preview["without"]:
            removed = row.pop("omitted")
            effect = row.pop("effect")
            refs = [r for r in self.refs if r[0] != removed]
            alt = self.live().transition(self.query, 0, 1, self.model, refs)
            self.assertEqual(row, {k: alt[k] for k in row})
            self.assertEqual(effect, "same")
        self.assertEqual(before, head(self.root))
        self.assertEqual(self.model.calls, 10)

    def test_blank_source_or_target(self):
        self.refs.append(self.add(5))
        self.live().index(self.model)
        for n in [0, 3]:
            with patch.object(
                transitions, "usable", side_effect=[i != n for i in range(5)]
            ):
                out = self.live().transition(
                    self.query, 0, 1, self.model, self.refs, preview=True
                )
            self.assertEqual(out["reason"], "blank")
            self.assertNotIn("before", out)
            self.assertEqual(
                [r["effect"] for r in out["without"]],
                ["new" if i == n else "held" for i in range(1, 5)],
            )

    def test_related_sources_and_scopes(self):
        k, b = self.refs[0][0], self.refs[1][0]
        self.live().relate([k, b])
        with self.assertRaises(ValueError):
            self.result()
        self.live().separate([k, b])
        self.refs[0] = self.add(4, scope="another")
        self.live().index(self.model)
        with self.assertRaises(ValueError):
            self.result()

    def test_stop_after_direction_or_final_omission_before_return(self):
        decide = transitions._decision
        owner = self.live()
        for preview, stop in ((False, 1), (True, 1), (True, 4)):
            with self.subTest(preview=preview, stop=stop):

                def interrupt(*args):
                    row = decide(*args)
                    if calls.call_count == stop:
                        if stop == 4:
                            owner.withdraw(self.query)
                        else:
                            owner.drop_index(self.model)
                    return row

                with (
                    patch.object(
                        transitions, "_decision", side_effect=interrupt
                    ) as calls,
                    self.assertRaisesRegex(ValueError, "stale|changed"),
                ):
                    owner.transition(
                        self.query, 0, 1, self.model, self.refs, preview=preview
                    )
                self.assertEqual(calls.call_count, stop)
                if stop != 4:
                    owner.index(self.model)

    def test_rebuilt_identical_transition_index_during_replay(self):
        previous = self.result()
        before = self.live().indexes()
        original = transitions.usable
        rebuilt = False

        def replace(*args):
            nonlocal rebuilt
            if not rebuilt:
                rebuilt = True
                self.live().drop_index(self.model)
                self.live().index(self.model)
                self.assertEqual(self.live().indexes(), before)
            return original(*args)

        with (
            patch.object(transitions, "usable", side_effect=replace) as replays,
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            self.result()
        replays.assert_called_once()
        self.assertTrue(rebuilt)
        self.assertEqual(previous, self.result())

    def test_revision_and_scope_during_replay(self):
        k = self.refs[0][0]
        old = transitions.usable
        once = []

        def change(*a):
            if not once:
                self.live().correct(k, 1, 1, "新标签")
                once.append(True)
            return old(*a)

        with (
            patch.object(transitions, "usable", side_effect=change),
            self.assertRaises(ValueError),
        ):
            self.result()
        with self.assertRaises(ValueError):
            self.result()
        self.refs[0] = (k, 0, 1, 1, 2)
        with self.assertRaises(ValueError):
            self.result()

    def test_wrong_order_duplicate_self_and_profile(self):
        for first, last, refs in (
            (1, 0, self.refs),
            (0, 0, self.refs),
            (0, 1, [self.refs[0]] * 3),
            (0, 1, [*self.refs, (self.query, 0, 1, 1, 1)]),
        ):
            with self.assertRaises(ValueError):
                self.live().transition(self.query, first, last, self.model, refs)
        with patch.object(self.model, "identity", "new"):
            with self.assertRaises(ValueError):
                self.result()
        self.live().correct(self.query, 0, 0, "完成")
        with self.assertRaises(ValueError):
            self.result()

    def test_trash_restore_requires_new_index(self):
        k = self.refs[1][0]
        self.live().trash(k)
        with self.assertRaises(KeyError):
            self.result()
        self.live().restore(k)
        with self.assertRaises(ValueError):
            self.result()
        self.live().index(self.model)
        self.assertEqual(self.result()["after"], "圆形")
        self.live().withdraw(k)
        with self.assertRaises(KeyError):
            self.result()
