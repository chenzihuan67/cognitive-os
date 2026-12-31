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

    def accept(self, label, text, mode="long_term"):
        until = int(time.time()) + 120
        info = docs.submit(self.core, uuid4().hex, kind="txt", content_bytes=text.encode(),
                           deadline=until, source_label=label, retention=mode)
        task = info["task"]
        docs.authorize(self.core, task, fingerprint=info["fingerprint"], pin=info["pin"],
                       until=until, confirmed=True)
        pending = docs.execute(self.core, task)
        docs.review(self.core, task, attempt=pending["attempt"], artifact_digest=pending["artifact_digest"],
                    expected_units=1, accept=True, confirmed=True)
        return task

    def post(self, **args):
        return self.app.local_request("sourceNote", args)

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
