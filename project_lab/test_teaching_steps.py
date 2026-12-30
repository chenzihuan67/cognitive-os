from collections import Counter
from math import comb
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from project_lab import teaching_steps as trial


class Steps(TestCase):
    def test_every_single_addition_once(self):
        rows = list(trial.additions(8))
        self.assertEqual(len(rows), 1024)
        self.assertEqual(len(set(rows)), 1024)
        self.assertTrue(all(a & b == a and (b ^ a).bit_count() == 1 for a, b in rows))
        self.assertEqual(
            Counter(a.bit_count() for a, b in rows),
            {k: comb(8, k) * (8 - k) for k in range(8)},
        )
        for width in (True, 0, 9, 1.0):
            with self.assertRaises(ValueError):
                list(trial.additions(width))

    def test_counts_can_hide_loss_and_new_error_in_same_step(self):
        answers = ["0", "1", "2", "3"]
        a = ["0", "2", None, None]
        b = ["1", "1", None, None]
        results = trial.evaluate([[a, a], [b, b]], answers, 1)
        for report in results["rules"].values():
            self.assertEqual(report["initial"], report["final"])
            counts = report["totals"]
            for col in (
                "gained",
                "lost",
                "new_errors",
                "errors_no_longer_returned",
                "hidden_losses",
                "hidden_new_errors",
            ):
                self.assertEqual(counts[col], 1)

    def test_abstention_cost_is_not_a_correction(self):
        answers = ["0", "1", "2", "3"]
        pair = [["0", "0", None, "3"], [None, None, None, "3"]]
        results = trial.evaluate([pair] * 4, answers, 2)
        self.assertEqual(
            results["strict_cost"], {"lost_correct": 4, "removed_wrong": 4}
        )
        self.assertEqual(results["rules"]["strict"]["final"]["correct"], 1)
        self.assertEqual(results["rules"]["strict"]["totals"]["steps"], 4)
        self.assertEqual(results["rules"]["regular"]["totals"]["hidden_losses"], 0)

    def test_partial_or_incoherent_results_are_rejected(self):
        answers = ["0", "1", "2", "3"]
        for pair in (
            (answers, answers),
            [answers, answers[:-1]],
            [answers, answers[::-1]],
            [[None] * 4, answers],
            [[0] * 4, [None] * 4],
            [["x"] * 4, [None] * 4],
        ):
            with self.assertRaises(ValueError):
                trial.evaluate([pair] * 2, answers, 1)
        with self.assertRaises(ValueError):
            trial.evaluate([[answers, answers]] * 3, answers, 2)
        with self.assertRaises(ValueError):
            trial.evaluate([[answers, answers]] * 2, answers[:-1], 1)

    def test_unsealed_result_cannot_open_public_answers(self):
        roles = ([], [], ["a", "b", "c", "d"])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pair = [["0", "1", "2", "3"]] * 2
            for part in range(16):
                trial.pt.checkpoint(
                    folder / f"part-{part}.json", ["token", part], [pair] * 16
                )
            with (
                patch.object(trial, "_inputs", return_value=(roles, {}, {}, "token")),
                patch.object(trial.studio_trial, "_labels") as open_answers,
            ):
                with self.assertRaisesRegex(ValueError, "unsealed"):
                    trial.score(None, folder, None, "bad")
                open_answers.assert_not_called()
                seal = trial.digest(trial.encoded(["token", None, [pair] * 256]))
                open_answers.return_value = (
                    roles,
                    {},
                    dict(zip(roles[2], range(4), strict=True)),
                )
                result = trial.score(None, folder, None, seal)
                self.assertEqual(result["rules"]["strict"]["totals"]["steps"], 1024)
                self.assertEqual(result["strict_cost"]["lost_correct"], 0)

    def test_shard_order_reuse_no_labels_and_partial_recovery(self):
        roles = (["base"], [str(k) for k in range(8)], ["one"])

        def fake(features, refs, cases, labels, arm, strict):
            self.assertNotIn("one", labels)
            return [(str(len(refs) % 4), None)]

        with (
            TemporaryDirectory() as tmp,
            patch.object(trial, "_inputs", return_value=(roles, {}, {}, "t")),
            patch.object(trial.comparison, "suggestions", side_effect=fake) as call,
        ):
            folder = Path(tmp)
            sealed = trial.predict(None, folder, 3)
            self.assertEqual(sealed["sets"], 64)
            self.assertEqual(trial.predict(None, folder, 3), sealed)
            self.assertEqual(call.call_count, 128)
            final = trial.predict(None, folder)
            self.assertEqual(final["sets"], 256)
            self.assertNotEqual(final["seal"], sealed["seal"])
            self.assertEqual(call.call_count, 512)
            (folder / "part-3.json").write_text("{}")
            with self.assertRaises(ValueError):
                trial.predict(None, folder)
            self.assertEqual(call.call_count, 512)


class JointControl(TestCase):
    answers = ["0", "1", "2", "3"]
    empty = [None] * 4

    def test_swap_hidden_in_both_rules(self):
        from project_lab.joint_control import evaluate

        a, b = ["0", "2", None, None], ["1", "1", None, None]
        r = evaluate([[a, a], [b, b]], self.answers, 1)
        self.assertEqual((r["net_pass"], r["per_case_pass"], r["hidden"]), (1, 0, 1))
        self.assertEqual((r["shared_harm"], r["harmed_cases"]), (1, 1))
        self.assertEqual(r["same_case_gain"], 0)

    def test_both_gain_is_not_same_case_gain(self):
        from project_lab.joint_control import evaluate

        x, y = ["0", None, None, None], ["0", "1", None, None]
        r = evaluate([[x, self.empty], [y, x]], self.answers, 1)
        self.assertEqual(
            (r["any_gain"], r["both_gain"], r["same_case_gain"]), (1, 1, 0)
        )
        r = evaluate([[self.empty, self.empty], [y, x]], self.answers, 1)
        self.assertEqual(r["same_case_gain"], 1)

    def test_incoherent_strict_answer_is_not_an_abstention(self):
        from project_lab.joint_control import evaluate

        with self.assertRaises(ValueError):
            evaluate(
                [[["0", None, None, None], [None, "1", None, None]]] * 2,
                self.answers,
                1,
            )

    def test_removing_wrong_can_be_abstention_without_new_gain(self):
        from project_lab.joint_control import evaluate

        r = evaluate(
            [[["2", None, None, None], self.empty], [self.empty, self.empty]],
            self.answers,
            1,
        )
        self.assertEqual(
            (r["regular_wrong_to_held"], r["strict_wrong_to_held"]), (1, 0)
        )
        self.assertEqual((r["per_case_pass"], r["any_gain"]), (1, 0))


class JointTransfer(TestCase):
    def test_transitions_require_all_groups_safe(self):
        from project_lab import joint_transfer as jt

        def example(before, after):
            return jt._grades([[[x], [x]] for x in (before, after)], ["0"])

        inputs = {k: example(None, None) for k in jt.GROUPS}
        inputs["original"] = example(None, "0")
        inputs["single"] = example(None, "0")
        inputs["transfer"] = example("0", None)
        totals = jt.compare(inputs, 1)["edges"]
        self.assertEqual(
            (
                totals["all_safe"],
                totals["lost_original_pass"],
                totals["shared_gain_repeated"],
            ),
            (0, 1, 0),
        )
        inputs["transfer"] = example(None, None)
        totals = jt.compare(inputs, 1)["edges"]
        self.assertEqual(
            (
                totals["all_safe"],
                totals["original_gain_still_safe"],
                totals["shared_gain_repeated"],
            ),
            (1, 1, 1),
        )
        del inputs["patterns"]
        with self.assertRaises(ValueError):
            jt.compare(inputs, 1)

    def test_phase_or_rule_mismatch_rejected(self):
        from project_lab import joint_transfer as jt

        with self.assertRaises(ValueError):
            jt._grades([[["0"], ["1"]]], ["1"])
        for invalid in ([], ["4"], ["0"] * 33):
            with self.assertRaises(ValueError):
                jt._grades([], invalid)
        with self.assertRaises(ValueError):
            jt.compare({k: [] for k in ("original", *jt.GROUPS)}, 1)


class Stability(TestCase):
    def test_consistency_does_not_imply_correctness(self):
        from project_lab.lesson_stability import census

        matrix = [
            [None, "1", None, "1", "1"],
            [None, "1", "0", "0", "2"],
            [None, "1", None, "2", "2"],
            [None, "1", "0", "0", "2"],
        ]
        pairs = [[row, [None] * 5] for row in matrix]
        frozen = census(pairs, 2, 5)
        self.assertEqual(
            frozen["regular"],
            dict(always_held=1, constant=1, intermittent=1, changed_label=2),
        )
        self.assertEqual(frozen["strict"]["always_held"], 5)
        result = census(pairs, 2, 5, ["0", "0", "0", "0", "2"])
        self.assertEqual(
            result["regular"],
            dict(
                constant_wrong=1,
                both_correct_and_wrong=2,
                gained=3,
                fragile_gain=2,
                gain_lost_to_wrong=1,
            ),
        )
        self.assertFalse(any(result["strict"].values()))

    def test_bad_shapes_and_strict_substitution_fail(self):
        from project_lab.lesson_stability import census

        row = [["0"], [None]]
        for args in (
            ([row], 1, 1),
            ([row] * 2, True, 1),
            ([row] * 2, 1, 0),
            ([row] * 2, 1, 1, [0]),
            ([row] * 2, 1, 1, []),
            ([[["0"], ["1"]]] * 2, 1, 1),
        ):
            with self.assertRaises(ValueError):
                census(*args)

    def test_census_mismatch_precedes_annotation_read(self):
        from project_lab import lesson_stability as lab

        cases = {"original": ["a"]}
        rows = {"original": [[["0"], [None]] for _ in range(256)]}
        with patch.object(lab, "_inputs", return_value=(cases, rows)):
            marker = lab.inspect(None, None, None, None)
            rows["original"][2] = [[None], [None]]
            with patch.object(lab, "read", wraps=lab.read) as opened:
                with self.assertRaisesRegex(ValueError, "unsealed census"):
                    lab.score(
                        None, None, None, None, Path("private-not-read"), marker["seal"]
                    )
                self.assertEqual(
                    [call.args[0] for call in opened.call_args_list],
                    [Path(lab.__file__)],
                )


class CrossSourceVotes(TestCase):
    def test_joint_hold_is_charged_once_and_disagreement_is_not_joint_error(self):
        from project_lab.source_votes import compare

        correct = ("0", None)
        wrong = ("1", None)
        other = ("2", None)
        hold = (None, "insufficient")
        regular = [
            [correct, wrong, wrong, correct, wrong],
            [correct, wrong, other, correct, wrong],
        ]
        strict = [
            [hold, wrong, wrong, correct, hold],
            [hold, hold, other, correct, wrong],
        ]
        row = compare([regular, strict], ["0"] * 5)
        self.assertEqual(row["regular"]["same_wrong"], 2)
        self.assertEqual(row["regular"]["different_wrong"], 1)
        self.assertEqual(row["strict"]["agreement"], dict(correct=1, wrong=0, held=4))
        self.assertEqual(row["withheld_by"]["both"], dict(correct=1, wrong=0))
        self.assertTrue(
            all(
                row["withheld_by"][k] == dict(correct=0, wrong=1)
                for k in trial.video.TAGS
            )
        )

    def test_strict_must_not_relabel_or_unhold_a_vote(self):
        from project_lab.source_votes import compare

        ok = [("0", None)]
        for old in ([("1", None)], [(None, "hold")]):
            with self.assertRaises(ValueError):
                compare([[old, ok], [ok, ok]], ["0"])

    def test_unsealed_comparison_does_not_open_answers(self):
        from project_lab import source_votes as study

        with (
            patch.object(study, "freeze", return_value=("a", {}, {})),
            patch.object(study, "read") as opened,
        ):
            with self.assertRaises(ValueError):
                study.run([], "unused", "b")
            opened.assert_not_called()


class OmissionAudit(TestCase):
    def test_count_each_case_once_and_keep_held_separate_from_corrected(self):
        from project_lab import omission_review as audit

        rows = [
            ["0", None, None, "1", "1"],
            ["0", "0", None, "1", "2"],
            [None, "1", "1", None, "1"],
            ["1", "1", "1", "0", "2"],
        ]
        scores = audit._counts([[x, [None] * 5] for x in rows], ["0"] * 5)
        self.assertEqual(
            scores["regular"],
            dict(
                full_correct=2,
                full_held=1,
                full_wrong=2,
                fragile_gain=1,
                retained_correct_at_risk=1,
                correct_to_wrong=2,
                held_to_wrong=1,
                wrong_after_every_omission=1,
                wrong_once_held=1,
                wrong_once_corrected=1,
            ),
        )
        self.assertEqual(scores["strict"]["full_held"], 5)
        self.assertEqual(sum(scores["strict"].values()), 5)

    def test_omissions_are_frozen_before_labels(self):
        from project_lab import omission_review as audit

        matrix = [[["0"], [None]] for _ in range(256)]
        matrix[127] = [["1"], ["1"]]
        picked = audit._slices(matrix, 1)
        self.assertEqual(len(picked), 10)
        self.assertIs(picked[-1], matrix[127])
        self.assertEqual(len({id(x) for x in picked}), 10)
        with patch.object(
            audit.lab,
            "_inputs",
            return_value=({"original": ["k"]}, {"original": matrix}),
        ):
            marker = audit.audit(None, None, None, None)
            self.assertNotIn("groups", marker)
            matrix[254] = [["1"], [None]]
            with patch.object(audit, "read", wraps=audit.read) as opened:
                with self.assertRaisesRegex(ValueError, "unsealed omissions"):
                    audit.audit(
                        None,
                        None,
                        None,
                        None,
                        answers=Path("not-read"),
                        seal=marker["seal"],
                    )
                self.assertEqual(
                    [call.args[0] for call in opened.call_args_list],
                    [Path(audit.__file__)],
                )
        matrix[254] = [[None], ["0"]]
        with self.assertRaises(ValueError):
            audit._slices(matrix, 1)


class ScopeObserved(TestCase):
    def test_pair_correction_is_not_clip_clearance(self):
        from project_lab import scope_observed as audit

        rows = [
            {
                ("looks_after", "witnessed"),
                ("looks_before", "looks_before"),
                ("interior_gap", "interior_gap"),
            },
            {("missing_separate", "separate")},
            {("looks_before", "witnessed")},
        ]
        self.assertEqual(
            audit.by_clip(rows),
            {
                "clips": 3,
                "error_before": 2,
                "error_after": 1,
                "error_cleared": 1,
                "witness_and_error": 1,
                "held_before": 2,
                "held_after": 1,
                "hold_cleared": 1,
                "corrected_pair_present": 2,
                "corrected_but_still_wrong": 1,
            },
        )
        with self.assertRaises(ValueError):
            audit.by_clip([set()])

    def test_same_question_totals_but_different_joint_omissions(self):
        from project_lab import scope_observed as audit

        truth = ["1"] * 4
        full = [["0", "0", "1", None], [None] * 4]

        def trial_row(a, b):
            row = [a, b, "0", "0"]
            return [row, row]

        together = [trial_row("0", "0"), trial_row(None, None)]
        apart = [trial_row("0", None), trial_row(None, "0")]
        self.assertEqual(audit._returns(full, together, truth), (2, 2, [2, 0]))
        self.assertEqual(audit._returns(full, apart, truth), (2, 2, [1, 1]))
        with self.assertRaisesRegex(ValueError, "strict added"):
            audit._returns(full, [[[None] * 4, ["0"] * 4]], truth)

    def test_unknown_label_is_not_a_wrong_answer(self):
        from project_lab import scope_observed as audit

        scene = audit.omissions.lab.transfer.lab.scene
        with self.assertRaisesRegex(ValueError, "invalid answer"):
            audit._truth(scene, {"a": {"mc_question": []}}, ["a"])

    def test_unsealed_observer_cannot_score_or_open_labels(self):
        from project_lab import scope_observed as audit

        with patch.object(audit.replay.study, "run") as run:
            with self.assertRaisesRegex(ValueError, "unsealed timing"):
                audit.timing(None, None, "unknown")
            run.assert_not_called()
        cases = {"one": ["a"]}
        matrix = [[["0"], [None]]] * 256
        method = audit.digest(
            audit.read(Path(audit.omissions.__file__)).replace(b"\r\n", b"\n")
        )
        selection = {"one": audit.omissions._slices(matrix, 1)}
        frozen = audit.digest(
            audit.encoded(
                [
                    "public-omissions/1",
                    method,
                    audit.omissions.lab.PREDICTIONS,
                    cases,
                    selection,
                ]
            )
        )
        with (
            patch.object(
                audit.omissions.lab, "_inputs", return_value=(cases, {"one": matrix})
            ),
            patch.object(audit, "STUDY", frozen),
            patch.object(audit, "read", wraps=audit.read) as opened,
        ):
            with self.assertRaisesRegex(ValueError, "unsealed omissions"):
                audit.learning(
                    None, None, None, None, seal="bad", answers=Path("not-read")
                )
            self.assertEqual(
                [c.args[0] for c in opened.call_args_list],
                [
                    Path(audit.omissions.__file__),
                    Path(audit.__file__),
                    Path(audit.omissions.lab.transfer.lab.scene.__file__),
                    Path(
                        audit.omissions.lab.transfer.lab.scene.perception_score.__file__
                    ),
                ],
            )


class HarmReplay(TestCase):
    def test_distinguish_coincident_and_separate_regressions(self):
        from project_lab.harm_replay import _combine

        both = [["0"], ["0"]]
        held = [[None], [None]]
        # First question is correct in both modes. Withholding a regular
        # answer forces strict to withhold too. On the second, strict alone
        # errs in one trial by returning a formerly withheld regular error.
        first = [held, both, held, both] + [both] * 6
        wrong = [["1"], [None]]
        second = [held, wrong, wrong, [["1"], ["1"]]] + [wrong] * 6
        totals = _combine([(["0"], first), (["0"], second)])
        self.assertEqual(totals["trials_by_affected_questions"], {0: 6, 1: 2})
        self.assertEqual(totals["questions_by_affected_trials"], {1: 2})
        self.assertEqual(totals["omission"]["same_trial"], 1)
        self.assertEqual(totals["omission"]["strict_only"], 1)
        self.assertEqual(totals["either_stage"], 2)
        self.assertEqual(totals["both_stages"], 1)

    def test_mixed_losses_count_distinct_questions(self):
        from project_lab.harm_replay import _compare

        full = [["0", "1", None], ["0", None, None]]
        trials = [
            [["1", None, "1"], [None, None, None]],
            [[None, "1", "1"], [None, "1", "1"]],
        ]
        totals, affected = _compare(full, trials, ["0"] * 3)
        self.assertEqual(affected, [{0, 2}, {0, 1, 2}])
        self.assertEqual(totals["distinct"], 3)
        self.assertEqual(totals["correct_to_wrong"], 1)
        self.assertEqual(totals["correct_to_held"], 1)
        self.assertEqual(totals["held_to_wrong"], 2)
        self.assertEqual(totals["both"], 2)
        with self.assertRaises(ValueError):
            _compare(full, [[[None] * 3, ["0"] * 3]], ["0"] * 3)

    def test_wrong_seal_prevents_any_scoring(self):
        from project_lab import harm_replay as report

        with patch.object(report.omissions.lab, "_inputs") as load:
            with self.assertRaisesRegex(ValueError, "unsealed harm replay"):
                report.study(
                    None, None, None, None, seal="bad", answers=Path("not-read")
                )
            load.assert_not_called()
