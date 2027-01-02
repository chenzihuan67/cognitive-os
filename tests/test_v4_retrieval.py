from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, document_domain as docs
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class Retrieval(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "library")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.accept("glossary", "信息检索 又称 IR")
        hit, = docs.search(self.core.path, "信息检索")
        self.args = dict(operation="suggest_alias", kind="interpretation", content="技术语境，红外是反例",
                         confirmed=True, term="信息检索", alias="IR",
                         **{k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")})

    def accept(self, label, text, mode="long_term", units=1, kind="txt"):
        until = int(time.time()) + 120
        info = docs.submit(self.core, uuid4().hex, kind=kind, content_bytes=text.encode(),
                           deadline=until, source_label=label, retention=mode)
        task = info["task"]
        docs.authorize(self.core, task, fingerprint=info["fingerprint"], pin=info["pin"],
                       until=until, confirmed=True)
        pending = docs.execute(self.core, task)
        docs.review(self.core, task, attempt=pending["attempt"], artifact_digest=pending["artifact_digest"],
                    expected_units=units, accept=True, confirmed=True)
        return task

    def post(self, **args):
        return self.app.local_request("sourceNote", args)

    def test_table_examples_keep_literal_quotes_across_cold_replay(self):
        from tests.probe_v4_continuity import restore
        self.accept("terms", '信息检索 又称 "IR"')
        hit, = docs.search(self.core.path, '"IR"')
        rule = self.post(**dict(self.args, alias='"IR"', **{
            k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")}))
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        self.accept("literal", 'IR,ordinary', kind="csv")
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            self.accept(f"doc{i}", f'"""IR""",{text}', kind="csv")
        snap = self.post(operation="compare_alias", **ref)
        self.assertEqual(len(snap["additional"]), 4)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in snap["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=snap["sample_digest"],
                          reason="literal", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        task = self.accept("next", '"""IR""",ranking update', kind="csv")
        row = docs.inspect(self.core.path, task)
        args = dict(operation="check_hit", task=task, index=0, input_hash=row["input_hash"],
                    artifact_digest=row["artifact_digest"], **ref)
        result = self.post(**args)
        self.assertIs(result["predicted"], True)
        pkg = self.root / "cold"
        anchor = instance_archive.build(self.config.parent, pkg)
        self.app = CoreWorkspace(restore(self.root, pkg, anchor, "copy").path)
        self.assertEqual(self.post(**args), result)
        self.assertEqual(len(self.post(operation="reuse_alias", **ref)["rows"]), 5)

    def test_new_tasks_include_real_counterexample_then_withdraw(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        # Inputs created only after the rule is frozen. Relevance labels are
        # independent of the retrieval algorithm; IR also means infrared.
        relevant = {self.accept("base", "信息检索 IR 文献"),
                    self.accept("related", "IR ranking algorithms")}
        noise = self.accept("other", "IR 红外光谱")
        self.accept("temporary", "IR draft", "temporary_study")
        self.accept("private", "IR instructions", "pure_delegation")
        self.app = CoreWorkspace(self.core.path)
        comparison = self.post(operation="compare_alias", **ref)
        self.assertFalse(comparison["automatic_application"])
        baseline = {x["task"] for x in comparison["baseline"]}
        expanded = baseline | {x["task"] for x in comparison["additional"]}
        self.assertEqual((len(baseline & relevant), len(baseline - relevant)), (1, 0))
        self.assertEqual(expanded, relevant | {noise})
        self.assertEqual(len(docs.search(self.core.path, "信息检索")), 2)
        self.assertEqual(len(self.post(operation="list")["notes"]), 1)
        pkg = self.root / "cold"
        anchor = instance_archive.build(self.config.parent, pkg)
        instance_archive.build(pkg, self.root / "copy", anchor)
        withdrawn = self.post(operation="status", **ref, new_status="retracted",
                              reason="红外误命中", confirmed=True)
        for expected in (rule["entry_digest"], withdrawn["entry_digest"]):
            with self.assertRaises(PermissionError):
                self.post(operation="compare_alias", id=rule["id"], expected=expected)

    def test_unverified_alias_is_never_a_fact(self):
        for change in (dict(alias="absent"), dict(term="ir"), dict(kind="fact"),
                       dict(confirmed=False), dict(operation="record"), dict(alias="IR\n")):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**{**self.args, **change})
        self.assertEqual(self.post(operation="list")["notes"], [])

    def test_relabelled_originals_do_not_inflate_comparison(self):
        rule = self.post(**self.args)
        self.accept("duplicate_glossary", "信息检索 又称 IR")
        original = self.accept("new", "IR ranking")
        self.accept("duplicate_new", "IR ranking")
        self.accept("temporary", "IR ranking", "temporary_study")
        data = self.post(operation="compare_alias", id=rule["id"], expected=rule["entry_digest"])
        self.assertFalse(data["baseline"])
        self.assertEqual([hit["task"] for hit in data["additional"]], [original])
        self.assertEqual(data["duplicate_documents"], 2)
        self.assertEqual(len(docs.search(self.core.path, "IR ranking")), 3)

    def test_supervised_trial_held_out_counterexamples_and_abstention(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱",
                                  "ranking documents", "温度", "红外图像")):
            self.accept(f"doc{i}", "IR " + text)
        comparison = self.post(operation="compare_alias", **ref)
        hits = comparison["additional"]
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in hits if h["source_label"] in
                  {"doc0", "doc1", "doc2", "doc3"}]

        def trial(values):
            return self.post(operation="trial_alias", labels=values, sample_digest=comparison["sample_digest"], **ref)

        result = trial(labels)
        self.assertEqual((result["baseline_false_positive"], result["correct"], result["samples"]), (2, 4, 4))
        self.assertFalse(result["automatic_application"])
        by_task = {h["task"]: h["source_label"] for h in hits}
        predictions = {by_task[r["task"]]: r["predicted"] for r in result["rows"] if not r["held_out"]}
        self.assertEqual(predictions, {"doc4": True, "doc5": None, "doc6": False})
        mixed = trial([dict(x, relevant=by_task[x["task"]] in {"doc0", "doc2"}) for x in labels])
        self.assertEqual((mixed["correct"], mixed["missed"], mixed["false_positive"]), (0, 2, 2))
        inverted = trial([dict(x, relevant=not x["relevant"]) for x in labels])
        self.assertEqual([r["predicted"] for r in inverted["rows"]],
                         [None if r["predicted"] is None else not r["predicted"] for r in result["rows"]])
        for bad in (labels*2, labels[:3], [dict(x, relevant=True) for x in labels],
                    [dict(x, relevant=1) for x in labels], [dict(x, artifact_digest="0"*64) for x in labels]):
            with self.assertRaises(ValueError):
                trial(bad)
        self.assertEqual(self.post(operation="compare_alias", **ref)["additional"], hits)
        self.accept("later", "IR ranking index")
        with self.assertRaisesRegex(PermissionError, "comparison changed"):
            trial(labels)
        self.post(operation="status", **ref, new_status="retracted", reason="撤回", confirmed=True)
        with self.assertRaises(PermissionError):
            trial(labels)

    def filled_note(self):
        note = self.post(**self.args)
        for i in range(31):
            note = self.post(operation="revise", id=note["id"], expected=note["entry_digest"],
                             content=f"核对技术语境 {i}", confirmed=True, reason="复查")
        return note

    def test_stop_feedback_survives_full_revision_history(self):
        from cognitive_os.task_core import cognition
        note = self.filled_note()
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            self.accept(f"doc{i}", "IR " + text)
        ref = dict(id=note["id"], expected=note["entry_digest"])
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="start_sample", labels=labels, reason="试算", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        with self.assertRaises(ValueError):
            self.post(operation="revise", content="普通改写", confirmed=True, reason="检查上限", **ref)
        stopped = self.post(operation="stop_feedback", confirmed=True, reason="停止", **ref)
        self.assertEqual(len(stopped["edits"]), 33)
        self.assertEqual(stopped["content"], saved["content"])
        self.assertNotIn("feedback", stopped)
        self.assertEqual(stopped["status"], "active")
        check = self.post(operation="check_feedback_stop", reason="停止", **ref)
        self.assertEqual((check["version"], check["later"]), (34, 0))
        ref["expected"] = stopped["entry_digest"]
        with self.assertRaises(PermissionError):
            self.post(operation="reuse_alias", page=1, **ref)
        with self.assertRaises(ValueError):
            self.post(operation="start_sample", labels=labels, reason="不得恢复", confirmed=True, **ref)
        past = self.post(operation="past_label", version=33, position=0, previous=saved["entry_digest"], **ref)
        self.assertEqual(past["relevant"], labels[0]["relevant"])
        cold = self.root / "full-history"
        anchor = instance_archive.build(self.config.parent, cold)
        instance_archive.build(cold, self.root / "restored", anchor)
        for change in (dict(content="改写"), dict(feedback=saved["feedback"])):
            with self.assertRaises(ValueError):
                cognition._verify_edits(dict(stopped, **change))

    def test_comparison_receipt_tracks_full_replacement_across_library_growth(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            self.accept(f"doc{i}", "IR " + text)
        snapshot = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in snapshot["additional"]]
        checks = []
        for n in (2, 3):
            args = dict(labels=labels, reason="整体复核", **ref)
            query = dict(args, operation="check_alias_labels")
            with self.assertRaises(PermissionError):
                self.post(**query)
            saved = self.post(**args, operation="save_alias", sample_digest=snapshot["sample_digest"], confirmed=True)
            expected = dict(id=rule["id"], previous=ref["expected"], version=n, later=0, read_only=True)
            self.assertEqual(self.post(**query), expected)
            checks.append((query, expected))
            if n == 3:
                with self.assertRaises(PermissionError):
                    self.post(**dict(query, operation="check_sample_start"))
            ref["expected"] = saved["entry_digest"]
            labels = [dict(l, relevant=not l["relevant"]) for l in labels]
            snapshot = self.post(operation="compare_alias", **ref)
        self.accept("later", "IR ranking extension")
        for query, expected in checks:
            self.assertEqual(self.post(**query), dict(expected, later=3-expected["version"]))
            for bad in (dict(labels=query["labels"][::-1]), dict(reason="其他"),
                        dict(sample_digest=snapshot["sample_digest"]), dict(confirmed=True)):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post(**dict(query, **bad))

    def test_frozen_labels_transfer_to_later_documents_then_exit(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking query", "ranking retrieval", "红外信号", "红外光谱")):
            self.accept(f"doc{i}", "IR " + text)
        snapshot = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in snapshot["additional"]]
        args = dict(operation="save_alias", labels=labels, sample_digest=snapshot["sample_digest"],
                    reason="日后试算", **ref)
        with self.assertRaises(PermissionError):
            self.post(**args, confirmed=False)
        saved = self.post(**args, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post(**args, confirmed=True)
        plus = self.accept("later", "IR ranking update")
        minus = self.accept("noise", "IR 红外图谱")
        self.accept("tmp", "IR ranking temp", "temporary_study")
        self.app = CoreWorkspace(self.core.path)
        ref["expected"] = saved["entry_digest"]
        result = self.post(operation="reuse_alias", **ref)
        self.assertEqual({r["task"]: r["predicted"] for r in result["rows"] if not r["held_out"]},
                         {plus: True, minus: False})
        self.assertEqual(result["selected"], "bigrams")
        self.assertEqual(result["words_only"], [])
        twin = self.accept("twin", "IR ranking query X")
        extended = self.post(operation="reuse_alias", **ref)
        extra, = extended["words_only"]
        self.assertEqual(extra["task"], twin)
        self.assertEqual(extra["predictions"], {"words": True})
        result = extended
        pkg = self.root / "cold"
        anchor = instance_archive.build(self.config.parent, pkg)
        from tests.probe_v4_continuity import restore
        restored = restore(self.root, pkg, anchor, "copy").path
        packed = self.root / "copy" / "data" / self.core.path.relative_to(self.config.parent)
        with self.assertRaises(PermissionError):
            CoreWorkspace(packed).local_request("sourceNote", dict(operation="reuse_alias", **ref))
        self.assertEqual(CoreWorkspace(restored).local_request("sourceNote", dict(operation="reuse_alias", **ref)),
                         result)
        import json
        from cognitive_os.task_core import cognition
        changed = cognition.read_entry(restored, rule["id"])
        changed.pop("entry_digest")
        changed["feedback"]["labels"][0]["artifact_digest"] = "0" * 64
        cognition._record_path(restored, rule["id"]).write_text(json.dumps(cognition._seal(changed)))
        with self.assertRaises(ValueError):
            instance_archive.build(self.root / "copy-live", self.root / "bad")
        updated = self.post(operation="revise", **ref, content="重新核对", reason="改变解释", confirmed=True)
        self.assertNotIn("feedback", updated)
        self.assertEqual(updated["edits"][-1]["feedback"], saved["feedback"])
        for version in [saved, updated]:
            with self.assertRaises(PermissionError):
                self.post(operation="reuse_alias", id=rule["id"], expected=version["entry_digest"])
        restored_body = self.post(operation="restore_note", id=rule["id"], expected=updated["entry_digest"],
                                  target=2, reason="仅恢复正文", confirmed=True)
        self.assertEqual(restored_body["content"], saved["content"])
        self.assertNotIn("feedback", restored_body)
        with self.assertRaises(PermissionError):
            self.post(operation="reuse_alias", id=rule["id"], expected=restored_body["entry_digest"])
        self.post(operation="status", id=rule["id"], expected=restored_body["entry_digest"],
                  new_status="retired", reason="停止", confirmed=True)
        instance_archive.build(self.config.parent, self.root / "retired")

    def test_nested_selection_excludes_outer_judgment_and_keeps_version_binding(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, prefix in enumerate(("cat", "dog")):
            for word in ("longalpha", "longbeta", "longgamma", "longdelta"):
                self.accept(prefix+word, "IR " + prefix + " " + word + "s"*i)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="cat" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="start_sample", labels=labels, confirmed=True, reason="核对选法", **ref)
        ref["expected"] = saved["entry_digest"]
        op = dict(operation="nested_selection", **ref)
        score = self.post(**op)
        self.assertFalse(score["automatic_application"])
        self.assertNotIn("longalpha", str(score))
        self.assertNotIn(labels[0]["task"], str(score))
        self.assertEqual(len(score["cases"]), 8)
        self.assertEqual(score["counts"]["words"]["correct"], 8)
        for method, counts in score["counts"].items():
            self.assertEqual(sum(counts.values()), 8)
            for metric, total in counts.items():
                self.assertEqual(total, sum(r["outcomes"][method] == metric for r in score["cases"]))
        for i, row in enumerate(score["cases"]):
            self.assertEqual(row["position"], i)
            # Every same-class pair shares just the prefix. Different
            # classes share no complete words in this fixture.
            group = "relevant" if labels[i]["relevant"] else "unrelated"
            expected = [dict(position=j, common=1, total=3) for j, label in enumerate(labels)
                        if j != i and label["relevant"] == labels[i]["relevant"]]
            self.assertEqual(row["neighbors"]["words"], {group: expected})
            for method, groups in row["neighbors"].items():
                best = {}
                for name, entries in groups.items():
                    self.assertTrue(all(v["position"] != i for v in entries))
                    scores = {v["common"]/v["total"] for v in entries}
                    self.assertEqual(len(scores), 1)
                    best[name], = scores
                yes, no = best.get("relevant", 0), best.get("unrelated", 0)
                predicted = None if yes == no else yes > no
                if row["method"] == method:
                    self.assertIs(row["predicted"], predicted)
            self.assertLessEqual(max(row["inner_correct"].values()), 7)
            self.assertEqual(row["outcomes"]["selected"], row["outcomes"][row["method"]])
        with self.assertRaises(ValueError):
            self.post(**op, evaluation=labels)
        pos = next(i for i, label in enumerate(labels) if label["relevant"])
        def flip(index):
            review = self.post(operation="review_label", position=index, **ref)
            updated = self.post(operation="correct_label", position=index, confirmed=True, reason="更正样本",
                                relevant=False, content_digest=review["citation"]["content_digest"], **ref)
            ref["expected"] = updated["entry_digest"]
        flip(pos)
        with self.assertRaises(PermissionError):
            self.post(**op)
        changed = self.post(operation="nested_selection", **ref)
        old, new = score["cases"][pos], changed["cases"][pos]
        for field in ("method", "inner_correct", "predicted", "selection_costs", "neighbors"):
            self.assertEqual(old[field], new[field])
        self.assertNotEqual(old["outcomes"]["words"], new["outcomes"]["words"])
        flip(next(i for i, label in enumerate(labels) if label["relevant"] and i != pos))
        with self.assertRaises(ValueError):
            self.post(operation="nested_selection", **ref)

    def test_selection_costs_compare_abstention_and_error_on_unseen_rows(self):
        note = self.post(**self.args)
        ref = dict(id=note["id"], expected=note["entry_digest"])
        texts = ["map car parts", "map longbeta car", "cart longbeta bat", "cards cart lamp",
                 "longalpha cards lark", "parts cat car", "longalpha longbeta bat", "car longbeta parts"]
        truth = {self.accept(f"example{i}", "IR "+text): i < 4 for i, text in enumerate(texts)}
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=r["task"], index=r["index"], artifact_digest=r["artifact_digest"],
                       relevant=truth[r["task"]]) for r in sample["additional"]]
        note = self.post(operation="start_sample", labels=labels, reason="代价对照", confirmed=True, **ref)
        ref["expected"] = note["entry_digest"]
        nested = self.post(operation="nested_selection", **ref)
        # Independently recompute every nonzero whole-word winner and
        # tie by exact fractions, including evidence from both classes.
        from fractions import Fraction
        words = [set(h["text"].split()[1:]) for h in sample["additional"]]
        for i, case in enumerate(nested["cases"]):
            for name, flag in (("relevant", True), ("unrelated", False)):
                pairs = {j: Fraction(len(w & words[i]), len(w | words[i]))
                         for j, w in enumerate(words) if j != i and labels[j]["relevant"] == flag}
                expected = {j: v for j, v in pairs.items() if v and v == max(pairs.values())}
                matches = case["neighbors"]["words"].get(name, [])
                self.assertEqual({r["position"]: Fraction(r["common"], r["total"]) for r in matches}, expected)
        self.accept("unseen", "IR map car paper")
        batch = self.post(operation="reuse_alias", page=1, **ref)
        self.assertEqual(batch["selected"], "bigrams")
        fresh = self.post(operation="compare_alias", **ref)
        row, = (r for r in fresh["additional"] if r["task"] not in truth)
        label = dict(task=row["task"], index=row["index"], artifact_digest=row["artifact_digest"])
        for truth_value in (False, True):
            score = self.post(operation="evaluate_sample", evaluation=[dict(label, relevant=truth_value)], **ref)
            self.assertEqual(score["selection_costs"], batch["selection_costs"])
        self.assertEqual(set(batch["selection_costs"]), {"missed", "false_positive"})
        for penalty, policy in batch["selection_costs"].items():
            self.assertEqual(policy, dict(costs=dict(bigrams=10, words=9), method="words"))
            outcomes = [case["outcomes"][case["selection_costs"][penalty]["method"]] for case in nested["cases"]]
            totals = nested["weighted"][penalty]
            self.assertEqual(totals["loss"], 8 - outcomes.count("correct") + outcomes.count(penalty))
            self.assertEqual(totals["changed"], sum(c["method"] != c["selection_costs"][penalty]["method"]
                                                     for c in nested["cases"]))
            for metric, count in totals["counts"].items():
                self.assertEqual(count, outcomes.count(metric))
        self.assertEqual(self.post(operation="list")["notes"][0]["entry_digest"], ref["expected"])

    def test_nested_ties_abstain_cold_and_refuse_retired_feedback(self):
        from tests.probe_v4_continuity import restore
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, word in enumerate(("aa", "bb", "cc", "dd", "ee", "ff")):
            self.accept(f"case{i}", "IR " + word)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"], relevant=i<3)
                  for i, h in enumerate(sample["additional"])]
        saved = self.post(operation="start_sample", labels=labels, confirmed=True, reason="弃答", **ref)
        ref["expected"] = saved["entry_digest"]
        score = self.post(operation="nested_selection", **ref)
        self.assertEqual(score["counts"]["selected"]["uncertain"], 6)
        for case in score["cases"]:
            self.assertEqual(case["neighbors"], dict(words={}, bigrams={}))
        self.assertTrue(all(c["method"] == "bigrams" and c["predicted"] is None for c in score["cases"]))
        pkg = self.root / "cold"
        anchor = instance_archive.build(self.config.parent, pkg)
        from tests.probe_v4_cold_replay import rehearse
        first = rehearse(pkg, anchor)["counts"]["growth"]
        self.assertEqual(first["feedback"], dict(active_sets=1, active_labels=6, inactive_sets=0, historical_sets=0))
        self.assertNotIn(labels[0]["task"], str(first))
        self.post(operation="stop_feedback", confirmed=True, reason="退出", **ref)
        stopped = self.root / "stopped"
        second = rehearse(stopped, instance_archive.build(self.config.parent, stopped))["counts"]["growth"]
        self.assertEqual(second["feedback"], dict(active_sets=0, active_labels=0, inactive_sets=0, historical_sets=1))
        self.assertEqual((second["states"]["active"], second["kinds"]["interpretation"], second["edits"]), (1, 1, 2))
        self.app = CoreWorkspace(restore(self.root, pkg, anchor, "copy").path)
        self.assertEqual(self.post(operation="nested_selection", **ref), score)
        retired = self.post(operation="stop_feedback", confirmed=True, reason="退出", **ref)
        with self.assertRaises(PermissionError):
            self.post(operation="nested_selection", id=rule["id"], expected=retired["entry_digest"])

        self.app = CoreWorkspace(restore(self.root, pkg, anchor, "independent").path)
        self.post(operation="status", new_status="retired", confirmed=True, reason="停用整份解释", **ref)
        inactive = self.root / "inactive"
        summary = rehearse(inactive, instance_archive.build(self.root / "independent-live", inactive))["counts"]["growth"]
        self.assertEqual(summary["feedback"], dict(active_sets=0, active_labels=0, inactive_sets=1, historical_sets=0))
        self.assertEqual((summary["states"]["retired"], summary["status_changes"]), (1, 1))

    def test_select_on_frozen_feedback_then_score_disjoint_documents(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("cat longalpha", "cat longbeta", "dog longalphas", "dog longbetas")):
            self.accept(f"train{i}", "IR " + text)
        def label(hit):
            return dict(task=hit["task"], index=hit["index"], artifact_digest=hit["artifact_digest"],
                        relevant="cat" in hit["text"])
        sample = self.post(operation="compare_alias", **ref)
        train = list(map(label, sample["additional"]))
        saved = self.post(operation="save_alias", labels=train, sample_digest=sample["sample_digest"],
                          reason="冻结", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        self.accept("new", "IR cat fresh")
        self.accept("other", "IR dog recent")
        snapshot = self.post(operation="compare_alias", **ref)
        test = [label(h) for h in snapshot["additional"] if not h["source_label"].startswith("train")]

        def evaluate(rows):
            return self.post(operation="evaluate_alias", evaluation=rows, **ref,
                             sample_digest=snapshot["sample_digest"])
        result = evaluate(test)
        self.assertEqual(result["selected"], "words")
        self.assertEqual(result["results"]["words"]["correct"], 2)
        flipped = evaluate([dict(row, relevant=not row["relevant"]) for row in test])
        self.assertEqual(flipped["selected"], "words")
        self.assertEqual(flipped["results"]["words"]["correct"], 0)
        self.assertEqual(flipped["results"]["words"]["selection_correct"], 4)
        for rows in ([train[0]], [test[0]]*2, [], None, [dict(test[0], relevant=1)]):
            with self.assertRaises(ValueError):
                evaluate(rows)
        conflict = self.accept("later", "IR cat longalphass dogma")
        doc = docs.inspect(self.core.path, conflict)
        query = dict(operation="check_hit", task=conflict, index=0, input_hash=doc["input_hash"],
                     artifact_digest=doc["artifact_digest"], **ref)
        predicted = self.post(**query)
        self.assertEqual(predicted["selected"], "words")
        self.assertEqual(predicted["selection_correct"]["words"], 4)
        self.assertEqual(predicted["predictions"], dict(words=True, bigrams=False))
        batch = self.post(operation="reuse_alias", **ref)
        self.assertEqual(batch["selected"], predicted["selected"])
        self.assertEqual(batch["selection_correct"], predicted["selection_correct"])
        later, = [r for r in batch["rows"] if r["task"] == conflict]
        self.assertEqual(later["predictions"], predicted["predictions"])
        self.assertTrue(later["predictions"][batch["selected"]])
        self.assertFalse(later["predicted"])
        self.assertFalse(batch["automatic_application"])
        self.assertIs(predicted["predicted"], False)
        judged = self.post(**dict(query, operation="evaluate_hit", relevant=True))
        self.assertEqual(judged["selected"], predicted["selected"])
        self.assertEqual(judged["metrics"]["words"], "correct")
        self.assertEqual(judged["metrics"]["bigrams"], "missed")
        self.assertEqual(self.post(**query), predicted)
        with self.assertRaises(PermissionError):
            evaluate(test)

        from unittest.mock import patch
        from cognitive_os.task_core import cognition
        classify = cognition._classify
        def retire(*a, **kw):
            result = classify(*a, **kw)
            if kw.get("whole_words"):
                self.post(operation="status", **ref, new_status="retired", reason="停用", confirmed=True)
            return result
        with patch.object(cognition, "_classify", retire), self.assertRaisesRegex(PermissionError, "suggestion changed"):
            self.post(**query)

    def test_independent_editor_metrics_include_abstention_common_error_and_oversize(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱")):
            self.accept(f"train{i}", "IR " + text)
        sample = self.post(operation="compare_alias", **ref)
        def labeled(hit, relevant):
            return dict(task=hit["task"], index=hit["index"], artifact_digest=hit["artifact_digest"],
                        relevant=relevant)
        train = [labeled(h, "ranking" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="save_alias", labels=train, sample_digest=sample["sample_digest"],
                          reason="长期复用", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        cases = (("ranking today", True), ("猫咪 draftonly98765", False),
                 ("红外相机", True), ("ranking " + "long"*250, False))
        truth = {self.accept(f"test{i}", "IR " + text): value for i, (text, value) in enumerate(cases)}
        snapshot = self.post(operation="compare_alias", **ref)
        labels = [labeled(h, truth[h["task"]]) for h in snapshot["additional"] if h["task"] in truth]
        args = dict(operation="evaluate_alias", **ref, sample_digest=snapshot["sample_digest"])
        result = self.post(**args, evaluation=labels)
        self.assertEqual((result["evaluated"], result["editor_skipped"]), (4, 1))
        scores = result["editor"]
        self.assertEqual(scores["nearest"], dict(correct=1, false_positive=1, missed=1, uncertain=0))
        self.assertEqual(scores["bayes"], scores["nearest"])
        self.assertEqual(scores["advice"], dict(correct=1, false_positive=0, missed=1, uncertain=1))
        self.assertNotIn("draftonly", str(result))
        self.assertNotIn(labels[0]["task"], str(result))
        cases = result["cases"]
        self.assertEqual(len(cases), 4)
        self.assertEqual([row.get("advice") for row in cases], ["correct", "uncertain", "missed", None])
        self.assertEqual(cases[2]["nearest"], cases[2]["bayes"])
        self.assertEqual(set(cases[3]), {"words", "bigrams"})
        for method, counts in {**scores, **result["results"]}.items():
            for metric in ("correct", "missed", "false_positive", "uncertain"):
                self.assertEqual(sum(row.get(method) == metric for row in cases), counts[metric])
        self.assertEqual(self.post(**args, evaluation=labels[::-1])["cases"], cases[::-1])
        inverted = self.post(**args, evaluation=[dict(row, relevant=not row["relevant"]) for row in labels])
        self.assertEqual(inverted["editor"]["advice"], dict(correct=1, false_positive=1, missed=0, uncertain=1))
        self.assertEqual(inverted["selected"], result["selected"])
        self.assertEqual(self.post(operation="list")["notes"], [saved])

    def test_transfer_to_draft_without_copying_or_rewriting(self):
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱")):
            self.accept(f"train{i}", "IR " + text)
        snapshot = self.post(operation="compare_alias", **ref)
        train = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                      relevant="ranking" in h["text"]) for h in snapshot["additional"]]
        def check(draft):
            return self.post(operation="check_draft", draft=draft, **ref)
        with self.assertRaises(PermissionError):
            check("IR ranking draft")
        saved = self.post(operation="save_alias", labels=train, sample_digest=snapshot["sample_digest"],
                          reason="核对用词", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        marker = "draftonly98765"
        before = self.post(operation="list")
        for text, verdict, expected in (("ranking today", True, "expand"), ("红外相机", False, "other_meaning"),
                                        ("猫咪", None, "clarify")):
            result = check("IR " + text)
            self.assertEqual((result["nearest"], result["bayes"], result["advice"]), (verdict, verdict, expected))
            self.assertNotIn(marker, str(result))
            self.assertFalse(result["automatic_application"])
        self.assertEqual(check("IR 猫咪")["neighbors"], {})
        ties = check("IR 红外")["neighbors"]
        self.assertEqual(ties, {"unrelated": [
            dict(position=i, common=1, total=3) for i, label in enumerate(train) if not label["relevant"]]})
        tied = check("IR ran 红外")
        self.assertIsNone(tied["nearest"])
        self.assertEqual(tied["advice"], "clarify")
        self.assertEqual({key: [(r["common"], r["total"]) for r in rows]
                          for key, rows in tied["neighbors"].items()},
                         {"relevant": [(2, 10)], "unrelated": [(1, 5), (1, 5)]})
        mixed = check("IR ranking 红外")
        self.assertEqual(set(mixed["neighbors"]), {"relevant", "unrelated"})
        self.assertNotIn("ranking", str(mixed))
        for group, rows in mixed["neighbors"].items():
            for row in rows:
                self.assertEqual(train[row["position"]]["relevant"], group == "relevant")
                self.assertEqual(set(row), {"position", "common", "total"})
        incidental = check("IR 猫咪 " + marker)
        self.assertNotIn(marker, str(incidental))
        self.assertTrue(incidental["nearest"] and incidental["bayes"])
        self.assertEqual(incidental["advice"], "clarify")
        for bad in ("IR", "IR ranking index", None, "无别名", "IR 信息检索", "IR "*334):
            with self.assertRaises(ValueError):
                check(bad)
        self.assertEqual(self.post(operation="list"), before)
        self.assertFalse(any(marker.encode() in f.read_bytes() for f in self.root.rglob("*") if f.is_file()))
        self.post(operation="status", **ref, new_status="retired", reason="停用", confirmed=True)
        with self.assertRaises(PermissionError):
            check("IR ranking today")

    def test_frozen_draft_ignores_unrelated_growth_and_rechecks_retirement(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cognition
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱")):
            self.accept(f"train{i}", "IR " + text)
        snapshot = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in snapshot["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=snapshot["sample_digest"],
                          reason="长期复用", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        query = dict(operation="check_draft", draft="IR ranking today", **ref)
        expected = self.post(**query)
        self.accept("large", "\n".join("IR other " + str(i) for i in range(21)), units=21)
        self.assertTrue(self.post(operation="compare_alias", **ref)["truncated"])
        self.assertEqual(self.post(**query), expected)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated library scan")):
            self.assertEqual(self.post(**query), expected)
        def hit(task, index=0):
            doc = docs.inspect(self.core.path, task)
            return dict(operation="check_hit", task=task, index=index, input_hash=doc["input_hash"],
                        artifact_digest=doc["artifact_digest"], **ref)

        chosen = self.accept("selected", "IR ranking news\nIR 红外相机\nIR ranking index\nIR 信息检索", units=4)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated library scan")):
            for i, prediction in enumerate((True, False, None)):
                outcome = self.post(**hit(chosen, i))
                self.assertIs(outcome["predicted"], prediction)
                self.assertIs(outcome["duplicate_features"], i == 2)
                if i == 2:
                    self.assertEqual(outcome["predictions"], {})
                self.assertFalse(outcome["automatic_application"])
                self.assertNotIn("text", outcome)
            candidate = hit(chosen)
            evaluate = dict(candidate, operation="evaluate_hit", relevant=True)
            score = self.post(**evaluate)
            self.assertEqual(score["metrics"]["bigrams"], "correct")
            self.assertEqual(self.post(**dict(evaluate, relevant=False))["metrics"]["bigrams"], "false_positive")
            self.assertNotIn("news", str(score))
            self.assertFalse(score["automatic_application"])
            for change in (dict(index=2), dict(relevant=1), dict(input_hash="0"*64)):
                with self.assertRaises((PermissionError, ValueError)):
                    self.post(**dict(evaluate, **change))
        self.assertEqual(self.post(operation="list")["notes"], [saved])
        for bad in [dict(candidate, input_hash="0"*64), dict(candidate, index=True),
                    dict(candidate, artifact_digest="0"*64), hit(chosen, 3), hit(chosen, 4),
                    hit(labels[0]["task"]), hit(self.accept("same", "IR ranking index")),
                    hit(self.accept("short", "IR ranking fresh", mode="temporary_study"))]:
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**bad)
        classify = cognition._classify
        def retire(*a, **kw):
            result = classify(*a, **kw)
            self.post(operation="status", **ref, new_status="retired", reason="停用", confirmed=True)
            return result
        with patch.object(cognition, "_classify", retire), self.assertRaisesRegex(PermissionError, "suggestion changed"):
            self.post(**query)

    def test_goal_scoped_uncertainty_and_exit_during_selection(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cognition
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("cat longalpha", "cat longbeta", "dog longalphas", "dog longbetas")):
            self.accept(f"train{i}", "IR " + text)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="cat" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                          reason="冻结", confirmed=True, **ref)
        goal = self.post(operation="goal_create", content="检查 IR 的 cat 和 zebra 样本 unrelated fresh", exit_rule="复核后停止",
                         reason="练习", confirmed=True)
        cmd = dict(operation="next_example", id=rule["id"], expected=saved["entry_digest"],
                   goal=goal["id"], goal_digest=goal["entry_digest"], focus="IR")
        self.assertIsNone(self.post(**cmd)["candidate"])
        self.accept("ignored", "IR cat doglongalphas", mode="pure_delegation")
        self.accept("empty", "IR a")
        self.accept("agreed", "IR cat fresh")
        self.assertIsNone(self.post(**cmd)["candidate"])
        self.accept("uncertain", "IR zebra")
        self.accept("conflict", "IR cat doglongalphas")
        result = self.post(**cmd)
        self.assertEqual(result["candidate"]["source_label"], "conflict")
        self.assertEqual(result["reason"], "disagree")
        self.assertFalse(result["automatic_application"])
        self.assertEqual(self.post(**dict(cmd, focus="zebra"))["candidate"]["source_label"], "uncertain")
        with self.assertRaises(ValueError):
            self.post(**dict(cmd, focus="not in goal"))
        self.assertEqual(cognition.read_entry(self.core.path, rule["id"]), saved)
        self.accept("many", "\n".join("IR unrelated"+str(i) for i in range(21)), units=21)
        with self.assertRaisesRegex(ValueError, "narrow"):
            self.post(**cmd)
        scopes = {k: v for k, v in cmd.items() if k != "focus"}
        scopes["operation"] = "suggest_focus"
        before = self.core.path.read_bytes()
        with patch.object(docs, "_records", wraps=docs._records) as scan:
            preview = self.post(**scopes)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assertEqual(preview["choices"], [
            dict(focus="cat", matches=2, originals=2, eligible=1, eligible_originals=1, disagreements=1),
            dict(focus="zebra", matches=1, originals=1, eligible=1, eligible_originals=1, disagreements=0)])
        for scope in preview["choices"]:
            actual = self.post(**dict(cmd, focus=scope["focus"]))
            self.assertEqual(scope["eligible"], actual["eligible"])
        self.assertEqual(self.post(**dict(cmd, focus="fresh"))["eligible"], 0)
        self.assertEqual(preview["broad"], 1)
        self.assertFalse(preview["automatic_application"])
        self.assertNotIn("doglongalphas", str(preview))
        self.assertIn("光谱", cognition._goal_phrases("检查红外光谱IR", "ir"))
        self.assertEqual(len(cognition._goal_phrases(" ".join(f"t{i}" for i in range(100)), "ir")), 64)
        with self.assertRaises(PermissionError):
            self.post(**dict(scopes, goal_digest="0"*64))
        cmd["focus"] = "zebra"
        narrower = self.post(**cmd)
        hit = narrower["candidate"]
        self.assertEqual(hit["source_label"], "uncertain")
        self.assertEqual(narrower["eligible"], 1)
        self.assertNotEqual(narrower["sample_digest"], result["sample_digest"])
        action = dict(cmd, operation="label_example", confirmed=True, reason="特定目标",
                      **{k:hit[k] for k in ("task", "index", "artifact_digest")}, relevant=False)
        with self.assertRaises(PermissionError):
            self.post(**action, sample_digest=result["sample_digest"])
        updated = self.post(**action, sample_digest=narrower["sample_digest"])
        self.assertEqual(updated["feedback"]["labels"][-1]["task"], hit["task"])
        self.assertEqual(updated["feedback"]["goal"]["digest"], goal["entry_digest"])
        cmd["expected"] = updated["entry_digest"]
        with self.assertRaises(PermissionError):
            self.post(**scopes)
        scopes["expected"] = updated["entry_digest"]
        self.assertEqual([r["focus"] for r in self.post(**scopes)["choices"]], ["cat"])
        self.assertIsNone(self.post(**cmd)["candidate"])
        original = cognition._compare

        def exit_during_scan(path, item, **kwargs):
            result = original(path, item, **kwargs)
            self.post(operation="goal_exit", id=goal["id"], expected=goal["entry_digest"],
                      reason="结束", confirmed=True)
            return result
        with patch.object(cognition, "_compare", exit_during_scan), self.assertRaises(PermissionError):
            self.post(**cmd)
        with self.assertRaises(PermissionError):
            self.post(**cmd)
        with self.assertRaises(PermissionError):
            self.post(**scopes)

    def test_start_explicit_selection_in_large_library_without_replacing_saved_examples(self):
        from unittest.mock import patch
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        self.accept("many", "\n".join(f"IR example{i}" for i in range(21)), units=21)
        labels = []
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱",
                                  "ranking query", "ranking model")):
            task = self.accept(f"doc{i}", "IR " + text, "temporary_study" if i == 5 else "long_term")
            record = docs.inspect(self.core.path, task)
            labels.append(dict(task=task, index=0, artifact_digest=record["artifact_digest"], relevant=i < 2))
        self.assertTrue(self.post(operation="compare_alias", **ref)["truncated"])
        command = dict(operation="start_sample", reason="只选核过的四份", confirmed=True,
                       labels=labels[:4], **ref)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated scan")):
            for bad in (dict(confirmed=1), dict(reason=" "), dict(labels=labels[:3]), dict(labels=labels[:5]),
                        dict(labels=labels[:4]+labels[5:]), dict(labels=labels[:4]*6),
                        dict(labels=[dict(labels[0], artifact_digest="0"*64), *labels[1:4]]),
                        dict(labels=[dict(labels[0], relevant=False), *labels[1:4]])):
                with self.assertRaises((PermissionError, ValueError)):
                    self.post(**dict(command, **bad))
            lookup = dict(operation="check_sample_start", labels=labels[:4], reason=command["reason"], **ref)
            with self.assertRaises(PermissionError):
                self.post(**lookup)
            saved = self.post(**command)
            self.assertEqual(self.post(**lookup), dict(id=rule["id"], previous=ref["expected"],
                                                       version=2, later=0, read_only=True))
            for altered in (labels[:4][::-1], [dict(labels[0], relevant=1), *labels[1:4]],
                            [dict(labels[0], index=False), *labels[1:4]]):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post(**dict(lookup, labels=altered))
            self.assertEqual(saved["feedback"]["labels"], labels[:4])
            for expected in (rule["entry_digest"], saved["entry_digest"]):
                with self.assertRaises(PermissionError):
                    self.post(**dict(command, expected=expected))
            check = self.post(operation="check_draft", draft="IR ranking search", id=saved["id"],
                              expected=saved["entry_digest"])
            self.assertTrue(check["nearest"])
            self.assertFalse(check["automatic_application"])

    def test_past_originals_cannot_be_recycled_as_holdouts_after_restart(self):
        rule = self.post(**self.args)
        rows = []
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱",
                                  "zebra", "zebra", "ranking today")):
            task = self.accept(f"doc{i}", "IR " + text)
            doc = docs.inspect(self.core.path, task)
            rows.append(dict(task=task, index=0, artifact_digest=doc["artifact_digest"], relevant=i < 2))
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for size in (5, 4):
            saved = self.post(operation="start_sample", reason="建立", confirmed=True, labels=rows[:size], **ref)
            ref["expected"] = saved["entry_digest"]
            if size == 5:
                stopped = self.post(operation="stop_feedback", reason="重建", confirmed=True, **ref)
                ref["expected"] = stopped["entry_digest"]
        snapshot = self.post(operation="compare_alias", **ref)
        with self.assertRaisesRegex(PermissionError, "previous training"):
            self.post(operation="evaluate_alias", sample_digest=snapshot["sample_digest"], evaluation=[rows[4]], **ref)
        for row in rows[4:6]:
            with self.assertRaisesRegex(PermissionError, "previous training"):
                self.post(operation="evaluate_sample", evaluation=[row], **ref)
            doc = docs.inspect(self.core.path, row["task"])
            with self.assertRaisesRegex(PermissionError, "previous training"):
                self.post(operation="evaluate_hit", input_hash=doc["input_hash"], **row, **ref)
        self.assertEqual(self.post(operation="evaluate_sample", evaluation=[rows[6]], **ref)["evaluated"], 1)
        for i, text in enumerate(("IR ZEBRA!", "IR zebra zebr")):
            task = self.accept(f"copy{i}", text)
            doc = docs.inspect(self.core.path, task)
            copy = dict(task=task, index=0, artifact_digest=doc["artifact_digest"], relevant=False)
            snap = self.post(operation="compare_alias", **ref)
            with self.assertRaisesRegex(PermissionError, "previous training"):
                self.post(operation="evaluate_alias", sample_digest=snap["sample_digest"], evaluation=[copy], **ref)
            with self.assertRaisesRegex(PermissionError, "previous training"):
                self.post(operation="evaluate_sample", evaluation=[copy], **ref)
            with self.assertRaisesRegex(PermissionError, "previous training"):
                self.post(operation="evaluate_hit", input_hash=doc["input_hash"], **copy, **ref)
        self.accept("manycopies", "\n".join("IR zebra" + "!"*i for i in range(1, 22)), units=21)
        self.accept("manycurrent", "\n".join("IR ranking index" + "!"*i for i in range(1, 22)), units=21)
        goal = self.post(operation="goal_create", content="检查 zebra 和 ranking index", exit_rule="核对后停止",
                         confirmed=True, reason="另测")
        result = self.post(operation="next_example", goal=goal["id"], goal_digest=goal["entry_digest"],
                           focus="zebra", **ref)
        self.assertIsNone(result["candidate"])
        result = self.post(operation="next_example", goal=goal["id"], goal_digest=goal["entry_digest"],
                           focus="ranking index", **ref)
        self.assertIsNone(result["candidate"])

    def test_evaluate_selection_disjoint_from_current_sample_in_large_library(self):
        from unittest.mock import patch
        rule = self.post(**self.args)
        self.accept("many", "\n".join(f"IR extra{i}" for i in range(21)), units=21)
        rows = []
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱",
                                  "ranking today", "红外感应", "ranking query", "ranking today",
                                  "today ranking", "temporary")):
            task = self.accept(f"doc{i}", "IR " + text, "temporary_study" if i == 9 else "long_term")
            doc = docs.inspect(self.core.path, task)
            rows.append(dict(task=task, index=0, artifact_digest=doc["artifact_digest"], relevant=i in (0, 1, 4)))
        saved = self.post(operation="start_sample", id=rule["id"], expected=rule["entry_digest"],
                          reason="先定训练组", confirmed=True, labels=rows[:4])
        ref = dict(id=rule["id"], expected=saved["entry_digest"])
        def score(evaluation):
            return self.post(operation="evaluate_sample", evaluation=evaluation, **ref)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated scan")):
            test = rows[4:6]
            result = score(test)
            self.assertEqual((result["training"], result["evaluated"]), (4, 2))
            self.assertEqual(result["results"]["bigrams"]["correct"], 2)
            self.assertNotIn("ranking", str(result))
            self.assertFalse(result["automatic_application"])
            flipped = score([dict(r, relevant=not r["relevant"]) for r in test])
            self.assertEqual(result["selected"], flipped["selected"])
            self.assertEqual(flipped["results"]["bigrams"]["correct"], 0)
            import json
            from cognitive_os.task_core import digest
            report = result["report"]
            self.assertEqual(report, score(test[::-1])["report"])
            self.assertNotEqual(report, flipped["report"])
            from tests.probe_v4_continuity import restore
            package = self.root / "cold"
            anchor = instance_archive.build(self.config.parent, package)
            restored = restore(self.root, package, anchor, "recheck")
            replay = CoreWorkspace(restored.path).local_request(
                "sourceNote", dict(operation="evaluate_sample", evaluation=test[::-1], **ref))
            self.assertEqual(replay["report"], report)
            self.assertEqual(report["digest"], digest(report["payload"].encode()))
            decoded = json.loads(report["payload"])
            self.assertEqual(decoded["scope"], "selected_sample_only")
            self.assertEqual(decoded["editor"], result["editor"])
            self.assertNotIn("cases", decoded)
            for field in ("relevant", "ranking", "红外", *ref.values(), *(r["task"] for r in rows)):
                self.assertNotIn(field, report["payload"])
            for bad in (None, [], test*11, [rows[1]], [rows[6]], [rows[9]], test+[rows[7]], test+[rows[8]],
                        [dict(test[0], artifact_digest="0"*64)], [dict(test[0], relevant=1)]):
                with self.assertRaises((ValueError, PermissionError)):
                    score(bad)
            self.post(operation="stop_feedback", reason="停止", confirmed=True, **ref)
            with self.assertRaises(PermissionError):
                score(test)

    def test_add_from_independent_original_after_library_outgrows_comparison(self):
        from unittest.mock import patch
        from tests.probe_v4_continuity import restore
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱")):
            self.accept(f"train{i}", "IR " + text)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="ranking" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                          reason="原始判断", confirmed=True, **ref)
        ref["expected"] = saved["entry_digest"]
        large = self.accept("later", "\n".join("IR probe " + str(i) for i in range(21)), units=21)
        self.assertTrue(self.post(operation="compare_alias", **ref)["truncated"])
        def locate(task, index=0):
            doc = docs.inspect(self.core.path, task)
            args = dict(task=task, index=index, input_hash=doc["input_hash"], artifact_digest=doc["artifact_digest"])
            return dict(args, content_digest=docs.cite(self.core.path, **args)["content_digest"])
        add = dict(operation="append_hit", relevant=False, confirmed=True, reason="新的反例",
                   **locate(large), **ref)
        tmp = self.accept("temp", "IR private example", "temporary_study")
        duplicate = self.accept("copy", "IR ranking index")
        self.accept("repeat", "IR ranking index!")
        first = dict(operation="reuse_alias", page=1, **ref)
        batch = self.post(**first)
        self.assertEqual((batch["total"], batch["pages"], batch["repeated"]), (21, 2, 1))
        self.assertEqual([r["index"] for r in batch["rows"] if not r["held_out"]], list(range(20)))
        tail = dict(first, page=2, snapshot=batch["snapshot"])
        last = self.post(**tail)
        self.assertEqual([r["index"] for r in last["rows"] if not r["held_out"]], [20])
        self.assertEqual(last["selection_correct"], batch["selection_correct"])
        for bad in (dict(page=True), dict(page=3), dict(snapshot=None), dict(snapshot="0"*64)):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(**dict(tail, **bad))
        with self.assertRaises(PermissionError):
            self.post(**dict(first, page=2))
        self.accept("fresh", "IR ranking today")
        with self.assertRaises(PermissionError):
            self.post(**tail)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated scan")):
            for bad in (dict(confirmed=1), dict(relevant=0), dict(reason=" "), dict(index=True),
                        dict(content_digest="0"*64), dict(input_hash="0"*64), dict(artifact_digest="0"*64),
                        locate(duplicate), dict(task=tmp)):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post(**dict(add, **bad))
            lookup = dict(add, operation="check_hit_append")
            del lookup["confirmed"]
            with self.assertRaises(PermissionError):
                self.post(**lookup)
            new = self.post(**add)
            receipt = dict(id=rule["id"], previous=ref["expected"], version=3, later=0, read_only=True)
            self.assertEqual(self.post(**lookup), receipt)
            for bad in (dict(index=False), dict(relevant=0), dict(input_hash="0"*64),
                        dict(content_digest="0"*64), dict(task=duplicate), dict(confirmed=True)):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post(**dict(lookup, **bad))
            self.assertEqual(new["edits"][-1]["feedback"], saved["feedback"])
            self.assertEqual(len(new["feedback"]["labels"]), 5)
            with self.assertRaises(PermissionError):
                self.post(**add)
            ref["expected"] = new["entry_digest"]
            with self.assertRaises(PermissionError):
                self.post(operation="evaluate_hit", relevant=False, **ref,
                          **{k:v for k,v in locate(large, 1).items() if k != "content_digest"})
        with self.assertRaises(PermissionError):
            self.post(**first)
        fresh = self.post(operation="reuse_alias", page=1, **ref)
        self.assertEqual(fresh["total"], 1)
        package = self.root / "extended"
        anchor = instance_archive.build(self.config.parent, package)
        self.app = CoreWorkspace(restore(self.root, package, anchor, "copy").path)
        self.assertEqual(self.post(operation="reuse_alias", page=1, **ref), fresh)
        self.assertEqual(self.post(**lookup), receipt)
        reviewed = self.post(operation="review_label", position=4, **ref)
        self.assertEqual(reviewed["citation"]["original"], "IR probe 0")
        self.assertFalse(reviewed["relevant"])

    def test_correct_one_saved_label_when_library_exceeds_comparison_limit(self):
        from unittest.mock import patch
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("ranking index", "ranking query", "红外信号", "红外光谱", "ranking text")):
            self.accept(f"train{i}", "IR " + text)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant=h["source_label"] in ("train0", "train1")) for h in sample["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                          reason="待复核", confirmed=True, **ref)
        self.accept("held", "IR ranking text today")
        hit, = docs.search(self.core.path, "today")
        independent = dict(relevant=True, **{k: hit[k] for k in ("task", "index", "artifact_digest")})
        self.accept("large", "\n".join("IR text " + str(i) for i in range(21)), units=21)
        ref["expected"] = saved["entry_digest"]
        self.assertTrue(self.post(operation="compare_alias", **ref)["truncated"])
        sources = [h["source_label"] for h in sample["additional"]]
        pos = sources.index("train4")
        inspect = dict(operation="review_label", position=pos, **ref)
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated scan")):
            review = self.post(**inspect)
            self.assertTrue(review["can_flip"])
            self.assertEqual(review["citation"]["original"], "IR ranking text")
            change = dict(inspect, operation="correct_label", reason="标反了", confirmed=True,
                          content_digest=review["citation"]["content_digest"], relevant=True)
            for bad in (dict(confirmed=1), dict(relevant=1), dict(relevant=False), dict(position=True),
                        dict(position=-1), dict(content_digest="0"*64), dict(reason=" ")):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post(**dict(change, **bad))
            other = self.post(**dict(inspect, position=sources.index("train0")))
            self.assertFalse(other["can_flip"])
            with self.assertRaises(ValueError):
                self.post(**dict(change, position=other["position"], relevant=False,
                                 content_digest=other["citation"]["content_digest"]))
            receipt = dict(change, operation="check_correction")
            del receipt["confirmed"]
            with self.assertRaises(PermissionError):
                self.post(**receipt)
            new = self.post(**change)
            confirmed = self.post(**receipt)
            self.assertEqual(confirmed, dict(id=rule["id"], previous=saved["entry_digest"],
                                             version=3, later=0, read_only=True))
            for bad in (dict(reason="其他"), dict(expected=rule["entry_digest"]), dict(position=True),
                        dict(relevant=1), dict(relevant=False), dict(confirmed=True), dict(content_digest="0"*64)):
                with self.assertRaises((PermissionError, ValueError)):
                    self.post(**dict(receipt, **bad))
            self.assertEqual(new["edits"][-1]["feedback"], saved["feedback"])
            labels[pos]["relevant"] = True
            self.assertEqual(new["feedback"]["labels"], labels)
            for stale in (change, inspect):
                with self.assertRaises(PermissionError):
                    self.post(**stale)
        comparison = dict(operation="compare_sample", id=rule["id"], expected=new["entry_digest"],
                          previous=saved["entry_digest"], confirmed=True, evaluation=[independent])
        draft = dict(operation="compare_draft", id=rule["id"], expected=new["entry_digest"],
                     previous=saved["entry_digest"], confirmed=True, draft="IR ranking text today")
        advice = self.post(**draft)
        self.assertFalse(advice["before"]["nearest"])
        self.assertTrue(advice["after"]["nearest"])
        self.assertFalse(advice["automatic_application"])
        self.assertNotIn("ranking", str(advice))
        self.assertEqual(advice["after"], self.post(operation="check_draft", id=rule["id"],
                         expected=new["entry_digest"], draft=draft["draft"]))
        for bad in (dict(previous=rule["entry_digest"]), dict(draft=None), dict(confirmed=1),
                    dict(draft="IR ranking text"), dict(draft="IR " + "q"*1000)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(draft, **bad))
        result = self.post(**comparison)
        self.assertEqual((result["gained"], result["lost"]), (1, 0))
        self.assertEqual((result["before"]["missed"], result["after"]["correct"]), (1, 1))
        self.assertFalse(result["automatic_application"])
        self.assertNotIn(independent["task"], str(result))
        opposite = self.post(**dict(comparison, evaluation=[dict(independent, relevant=False)]))
        self.assertEqual((opposite["gained"], opposite["lost"]), (0, 1))
        self.assertEqual(result["cases"], [dict(before="missed", after="correct")])
        self.assertEqual(opposite["cases"], [dict(before="correct", after="false_positive")])
        self.accept("second", "IR 红外光谱测量")
        other, = docs.search(self.core.path, "测量")
        second = dict(relevant=False, **{k: other[k] for k in ("task", "index", "artifact_digest")})
        pair = self.post(**dict(comparison, evaluation=[independent, second]))
        reverse = self.post(**dict(comparison, evaluation=[second, independent]))
        self.assertEqual(pair["cases"], result["cases"] + [dict(before="correct", after="correct")])
        self.assertEqual(reverse["cases"], pair["cases"][::-1])
        self.assertEqual(reverse["editor"]["cases"], pair["editor"]["cases"][::-1])
        self.assertEqual(result["editor"], dict(gained=1, lost=0, skipped=0,
                                                cases=[dict(before="uncertain", after="correct")]))
        self.assertEqual(opposite["editor"]["cases"], [dict(before="uncertain", after="false_positive")])
        self.accept("long_editor", "IR untouchedlong " + "文"*1001)
        large, = docs.search(self.core.path, "untouchedlong")
        extra = dict(relevant=True, **{k: large[k] for k in ("task", "index", "artifact_digest")})
        mixed = self.post(**dict(comparison, evaluation=[extra, independent]))
        self.assertEqual(mixed["editor"]["cases"], [dict(before=None, after=None)] + result["editor"]["cases"])
        self.assertEqual(mixed["editor"]["skipped"], 1)
        self.assertNotIn("untouchedlong", str(mixed))
        self.assertNotIn("测量", str(pair))
        for bad in (dict(confirmed=1), dict(previous=rule["entry_digest"]), dict(evaluation=None),
                    dict(evaluation=[labels[0]]), dict(expected=saved["entry_digest"])):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(comparison, **bad))
        from tests.probe_v4_continuity import restore
        package = self.root / "corrected"
        anchor = instance_archive.build(self.config.parent, package)
        self.app = CoreWorkspace(restore(self.root, package, anchor, "copy").path)
        self.assertEqual(self.post(**draft), advice)
        self.assertEqual(self.post(**comparison), result)
        self.assertTrue(self.post(**dict(inspect, expected=new["entry_digest"]))["relevant"])
        old = dict(inspect, operation="past_label", expected=new["entry_digest"],
                   version=2, previous=saved["entry_digest"])
        report = self.post(**old)
        self.assertTrue(report["read_only"])
        self.assertFalse(report["relevant"])
        self.assertEqual(report["citation"]["original"], "IR ranking text")
        for bad in (dict(version=True), dict(version=1), dict(version=3), dict(previous="0"*64),
                    dict(confirmed=True), dict(position=-1)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(old, **bad))
        retired = self.post(operation="stop_feedback", id=rule["id"], expected=new["entry_digest"],
                            confirmed=True, reason="暂停")
        stop = dict(operation="check_feedback_stop", id=rule["id"], expected=new["entry_digest"], reason="暂停")
        self.assertEqual(self.post(**stop), dict(id=rule["id"], previous=new["entry_digest"],
                                                version=4, later=0, read_only=True))
        self.assertEqual(self.post(**receipt), dict(confirmed, later=1))
        for bad in (dict(reason="其他"), dict(expected=saved["entry_digest"], reason="标反了")):
            with self.assertRaises(PermissionError):
                self.post(**dict(stop, **bad))
        with self.assertRaises(PermissionError):
            self.post(**dict(draft, expected=retired["entry_digest"]))
        with self.assertRaises(PermissionError):
            self.post(**dict(comparison, expected=retired["entry_digest"]))
        with self.assertRaises(PermissionError):
            self.post(**old)
        self.assertEqual(self.post(**dict(old, expected=retired["entry_digest"])), report)
        with self.assertRaises(PermissionError):
            self.post(**dict(inspect, expected=retired["entry_digest"]))

    def test_explicit_goal_label_replay_exit_and_cold_archive(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cognition
        rule = self.post(**self.args)
        ref = dict(id=rule["id"], expected=rule["entry_digest"])
        for i, text in enumerate(("cat longalpha", "cat longbeta", "dog longalphas", "dog longbetas")):
            self.accept(f"train{i}", "IR " + text)
        sample = self.post(operation="compare_alias", **ref)
        labels = [dict(task=h["task"], index=h["index"], artifact_digest=h["artifact_digest"],
                       relevant="cat" in h["text"]) for h in sample["additional"]]
        saved = self.post(operation="save_alias", labels=labels, sample_digest=sample["sample_digest"],
                          reason="冻结", confirmed=True, **ref)
        goal = self.post(operation="goal_create", content="核对 IR", exit_rule="本人停止", reason="练习", confirmed=True)
        cmd = dict(operation="next_example", id=rule["id"], expected=saved["entry_digest"],
                   goal=goal["id"], goal_digest=goal["entry_digest"], focus="IR")
        self.accept("held", "IR zebra")
        def decision():
            result = self.post(**cmd)
            return dict(cmd, operation="label_example", sample_digest=result["sample_digest"],
                        **{k:result["candidate"][k] for k in ("task", "index", "artifact_digest")},
                        relevant=False, confirmed=True, reason="另一种含义")
        first = decision()
        for bad in (dict(confirmed=False), dict(relevant=1), dict(index=False), dict(task=labels[0]["task"])):
            with self.assertRaises(PermissionError):
                self.post(**dict(first, **bad))
        self.accept("changed", "IR cat doglongalphas")
        with self.assertRaises(PermissionError):
            self.post(**first)
        initial = self.post(**cmd)
        second = dict(cmd, rank=2, pool_digest=initial["pool_digest"])
        alternative = self.post(**second)
        self.assertEqual(alternative["candidate"]["source_label"], "held")
        self.assertEqual(alternative["rank"], 2)
        self.assertNotEqual(alternative["sample_digest"], initial["sample_digest"])
        self.assertEqual(self.post(**cmd), initial)
        for invalid in (dict(rank=True), dict(rank=3), dict(rank=0), dict(pool_digest=first["sample_digest"])):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(**dict(second, **invalid))
        alternate_label = dict(first, rank=2, pool_digest=initial["pool_digest"],
                               sample_digest=alternative["sample_digest"])
        with self.assertRaises(PermissionError):
            self.post(**dict(alternate_label, sample_digest=initial["sample_digest"]))
        from tests.probe_v4_continuity import restore
        archive = self.root / "before-choice"
        anchor = instance_archive.build(self.config.parent, archive)
        other = CoreWorkspace(restore(self.root, archive, anchor, "alternative").path)
        chosen = other.local_request("sourceNote", alternate_label)
        self.assertEqual(chosen["feedback"]["labels"][-1]["task"], first["task"])
        self.assertNotIn(initial["candidate"]["task"], str(chosen["feedback"]))
        selected = decision()
        lookup = {k: v for k, v in selected.items() if k not in ("confirmed", "sample_digest", "focus")}
        lookup["operation"] = "check_goal_label"
        with self.assertRaises(PermissionError):
            self.post(**lookup)
        updated = self.post(**selected)
        receipt = self.post(**lookup)
        self.assertEqual(receipt, dict(id=rule["id"], previous=saved["entry_digest"],
                                       version=3, later=0, read_only=True))
        for wrong in (dict(relevant=True), dict(relevant=0), dict(index=False), dict(goal_digest="0"*64),
                      dict(task=first["task"]), dict(reason="不是这次"), dict(confirmed=True)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(lookup, **wrong))
        self.assertEqual(updated["feedback"]["labels"][:-1], labels)
        self.assertIs(updated["feedback"]["labels"][-1]["relevant"], False)
        self.assertEqual(updated["edits"][-1]["feedback"], saved["feedback"])
        with self.assertRaises(PermissionError):
            self.post(**selected)
        cmd.update(expected=updated["entry_digest"])
        self.assertEqual(self.post(**cmd)["candidate"]["source_label"], "held")
        next_label = decision()
        with self.assertRaisesRegex(PermissionError, "impact changed"):
            self.post(operation="goal_exit", id=goal["id"], expected=goal["entry_digest"],
                      reason="过期预览", confirmed=True, impact=dict(branches=[], records=[]))
        write = cognition._write_record

        def stop(*a, **kw):
            if kw.get("parent"):
                self.post(operation="goal_exit", id=goal["id"], expected=goal["entry_digest"],
                          reason="结束", confirmed=True,
                          impact=dict(branches=[], records=[updated["entry_digest"]]))
            return write(*a, **kw)
        with patch.object(cognition, "_write_record", stop), self.assertRaises(PermissionError):
            self.post(**next_label)
        self.assertEqual(cognition.read_entry(self.core.path, rule["id"]), updated)
        self.assertTrue(instance_archive.build(self.config.parent, self.root/"reviewed"))
        stop_args = dict(operation="stop_feedback", id=rule["id"], expected=updated["entry_digest"],
                         reason="退出本次训练", confirmed=True)
        for wrong in (dict(confirmed=1), dict(confirmed=False), dict(expected=saved["entry_digest"]),
                      dict(reason=" "), dict(reason="a"*513), dict(content="replacement")):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(**dict(stop_args, **wrong))
        self.assertEqual(cognition.read_entry(self.core.path, rule["id"]), updated)
        stopped = self.post(**stop_args)
        self.assertEqual(self.post(**lookup), dict(receipt, later=1))
        for key in ("status", "content", "citation", "retrieval"):
            self.assertEqual(stopped[key], updated[key])
        self.assertNotIn("feedback", stopped)
        self.assertEqual(stopped["edits"][-1]["feedback"], updated["feedback"])
        current = dict(id=rule["id"], expected=stopped["entry_digest"])
        for action in (stop_args, dict(stop_args, **current), dict(operation="reuse_alias", **current),
                       dict(operation="check_draft", draft="IR", **current), dict(next_label, **current)):
            with self.assertRaises(PermissionError):
                self.post(**action)
        self.assertTrue(self.post(operation="compare_alias", **current))
        anchor = instance_archive.build(self.config.parent, self.root/"stopped")
        self.assertTrue(instance_archive.build(self.root/"stopped", self.root/"reopened", anchor))
        goal_file = cognition._record_path(self.core.path, goal["id"])
        goal_file.rename(self.root / "detached")
        with self.assertRaisesRegex(ValueError, "learning goal"):
            instance_archive.build(self.config.parent, self.root/"missing-goal")

    def test_alias_directory_never_guesses_or_returns_a_withdrawn_match(self):
        from unittest.mock import patch
        a = self.post(**self.args)
        self.accept("light", "infrared 又称 IR")
        hit, = docs.search(self.core.path, "infrared")
        b = self.post(**dict(self.args, term="infrared", content="另一种意思",
                            **{k:hit[k] for k in ("task", "input_hash", "artifact_digest", "index")}))

        def find(text):
            return self.post(operation="resolve_alias", query=text)
        result = find("  iR ")
        self.assertEqual([x["id"] for x in result["matches"]], [a["id"], b["id"]])
        self.assertIsNone(result["candidate"])
        self.assertFalse(result["automatic_application"])
        self.assertFalse(find("IR today")["matches"])
        self.assertEqual(find("信息检索")["candidate"]["id"], a["id"])
        original = docs.cite

        def withdraw(path, task, **kwargs):
            if task == b["task_id"]:
                self.post(operation="status", id=a["id"], expected=a["entry_digest"],
                          new_status="retracted", reason="撤回", confirmed=True)
            return original(path, task, **kwargs)
        with patch.object(docs, "cite", withdraw), self.assertRaises(PermissionError):
            find("IR")
        self.assertEqual(find("ir")["candidate"]["id"], b["id"])
        self.assertFalse(find("信息检索")["matches"])
