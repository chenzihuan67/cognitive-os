import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize

DATA = '\ufeffid,amount\r\n"x,y",9007199254740993\r\n"x,y",2\r\nz,-5\r\nz,5\r\nz,\r\nmissing,\r\n'


class Totals(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.root = root
        self.core = Core(initialize(root / "lab"), "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)

    def prepare(self, data=DATA, retention="long_term"):
        until = int(time.time()) + 600
        item = docs.submit(self.core, uuid4().hex, kind="csv", content_bytes=data.encode(),
                           retention=retention, deadline=until)
        task = item["task"]
        docs.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                       until=until, confirmed=True)
        ready = docs.execute(self.core, task)
        ref = dict(operation="csv_totals", task=task, input_hash=item["input_hash"],
                   artifact_digest=ready["artifact_digest"])
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, ref)
        docs.review(self.core, task, attempt=ready["attempt"], artifact_digest=ready["artifact_digest"],
                    expected_units=ready["unit_count"], accept=True, confirmed=True)
        return ref

    def test_first_save_requires_original_acceptance_receipt(self):
        args = self.save(DATA)
        task = args["task"]
        with self.core._transaction() as db:
            db.execute("UPDATE events SET receipt_ref=? WHERE task=? AND kind='accepted'", ("0"*64, task))
        before = self.core.events("owner", task)
        with self.assertRaises(ValueError):
            docs.command(self.core.path, args)
        self.assertEqual(self.core.events("owner", task), before)

    def test_original_acceptance_must_precede_first_version(self):
        from cognitive_os import instance_archive
        args = self.save(DATA)
        task = args["task"]
        saved = docs.command(self.core.path, args)
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='accepted'",
                       (task,))
        with self.assertRaises(ValueError):
            docs.command(self.core.path, dict(operation="result_download", id=saved["id"]))
        with self.assertRaises(ValueError):
            instance_archive.build(self.root / "lab", self.root / "out-of-order")

    def test_search_decodes_each_cell_without_matching_json_or_crossing_columns(self):
        data = '\ufeffid,note,code\r\nA,"say ""Hello"" now",hello\r\nB,"foo\r\nbar",42'
        ref = self.prepare(data)
        for phrase in ('[', '", "', 'A,say', r'foo\r\nbar'):
            self.assertFalse(docs.search(self.core.path, phrase))
        for phrase, record, columns in [('HELLO', 2, [2, 3]), ('say "hello"', 2, [2]),
                                        ('foo\r\nbar', 3, [2])]:
            hit, = docs.search_page(self.core.path, phrase)["matches"]
            self.assertEqual((hit["location"], hit["matched_columns"]), ({"record":record}, columns))
            cited = docs.command(self.core.path, dict(ref, operation="cite", index=hit["index"]))
            self.assertEqual(cited["content_digest"], digest(data.encode()))
            for col in columns:
                self.assertIn(phrase.casefold(), cited["original"][col-1].casefold())

    def test_exact_lookup_unique_row_only_and_no_formula_execution(self):
        text = 'code,description,amount\r\nA,"line one\nline two",=1+2\r\nB,blank,\r\nC,x,1\r\nC,y,2'
        args = dict(self.prepare(text), operation="csv_lookup", key_column="code", key_value="A",
                    value_column="amount")
        before = self.core.events("owner", args["task"])
        def lookup(**options):
            return docs.command(self.core.path, dict(args, **options))
        value = lookup()
        self.assertEqual((value["value"], value["location"], value["column"]), ("=1+2", {"record":2}, 3))
        self.assertEqual(value["content_digest"], digest(text.encode()))
        self.assertFalse(value["formula_evaluated"] or value["generated_answer"])
        for code, status in (("a", "not_found"), ("B", "empty_cell"), ("C", "ambiguous")):
            result = lookup(key_value=code)
            self.assertEqual(result["status"], status)
            self.assertNotIn("value", result)
        self.assertEqual(self.core.events("owner", args["task"]), before)
        for ref in [self.prepare(text, "temporary_study"), self.prepare(text, "pure_delegation"),
                    {"input_hash":"0"*64}, {"artifact_digest":"1"*64}]:
            with self.assertRaises(PermissionError):
                lookup(**dict(ref, operation="csv_lookup"))
        duplicate = self.prepare("code,amount,amount\nA,2,3")
        with self.assertRaises(ValueError):
            lookup(**dict(duplicate, operation="csv_lookup"))

    def test_exact_totals_and_receipt_recheck(self):
        ref = self.prepare()
        before = self.core.events("owner", ref["task"])
        result = docs.command(self.core.path, ref)
        self.assertEqual(result["digest"], digest(result["payload"].encode()))
        view = json.loads(result["payload"])
        self.assertEqual(view["content_digest"], digest(DATA.encode()))
        self.assertEqual(view["rows"], [
            dict(id="missing", known_sum=None, missing=1, rows=1, records=[7]),
            dict(id="x,y", known_sum="9007199254740995", missing=0, rows=2, records=[2, 3]),
            dict(id="z", known_sum="0", missing=1, rows=3, records=[4, 5, 6])])
        self.assertEqual(self.core.events("owner", ref["task"]), before)
        with patch("cognitive_os.studio_tools.report", return_value=b'{}'), self.assertRaises(ValueError):
            docs.command(self.core.path, ref)
        for field in ("input_hash", "artifact_digest"):
            with self.assertRaises(PermissionError):
                docs.command(self.core.path, dict(ref, **{field: "0"*64}))
        docs._obj_path(self.core.path, "inputs", ref["input_hash"]).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            docs.command(self.core.path, ref)

    def test_retention_and_invalid_amount(self):
        for mode in ("temporary_study", "pure_delegation"):
            ref = self.prepare(retention=mode)
            with self.assertRaises(PermissionError):
                docs.command(self.core.path, ref)
        invalid = self.prepare("id,amount\na,1.5\n")
        with self.assertRaises(ValueError):
            docs.command(self.core.path, invalid)

    def save(self, data, previous=None):
        ref = self.prepare(data)
        totals = docs.command(self.core.path, ref)
        return dict(operation="result_save", task=ref["task"], previous=previous,
                    report_digest=totals["digest"], confirmed=True)

    def test_new_version_requires_an_intact_parent_source_before_saving(self):
        parent = self.save(DATA)
        head = docs.command(self.core.path, parent)["id"]
        child = self.save(DATA.replace("9007199254740993", "5"), head)
        metadata = docs.inspect(self.core.path, parent["task"])
        original = docs._obj_path(self.core.path, "inputs", metadata["input_hash"])
        raw = original.read_bytes()
        before = self.core.events("owner", child["task"])
        original.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            docs.command(self.core.path, child)
        self.assertEqual(self.core.events("owner", child["task"]), before)
        original.write_bytes(raw)
        self.assertEqual(docs.command(self.core.path, child)["number"], 2)

    def test_cold_history_verifies_each_result_object_from_one_read(self):
        from cognitive_os.task_core import results, inspection
        first = docs.command(self.core.path, self.save(DATA))["id"]
        second = docs.command(self.core.path, self.save(DATA.replace("9007199254740993", "2"), first))["id"]
        with inspection.readonly(self.core.path) as db, patch.object(docs, "_read", wraps=docs._read) as read:
            versions = results.history(db, self.core.path, verify=True)
        bodies = [args[0].name for args, _ in read.call_args_list if args[0].name in (first, second)]
        self.assertEqual(list(versions), [first, second])
        self.assertEqual(bodies, [first, second])

    def test_compare_checked_versions(self):
        def post(args):
            return docs.command(self.core.path, args)

        first = self.save(DATA + "same,7\nzero,0\n")
        left = post(first)["id"]
        data = 'id,amount\n" x ",0\n"x,y",-5\nz,0\nsame,7\nzero,0\nzero,0\n'
        right = post(self.save(data, left))["id"]
        other = post(self.save(data))["id"]
        args = dict(operation="result_compare", left=left, right=right)
        events = self.core.events("owner", first["task"])
        with patch.object(docs, "_owner_core", side_effect=AssertionError):
            view = post(args)
        self.assertEqual((view["changed"], view["unchanged"], view["more"]), (5, 1, False))
        added, removed, changed, partial, zero = view["changes"]
        self.assertEqual((added["id"], added["before"], added["delta"]), (" x ", None, None))
        self.assertEqual(added["after"]["known_sum"], "0")
        self.assertIsNone(removed["after"])
        self.assertIsNone(removed["before"]["known_sum"])
        self.assertEqual(changed["delta"], "-9007199254741000")
        self.assertEqual(partial["before"], dict(rows=3, missing=1, known_sum="0"))
        self.assertIsNone(partial["delta"])
        self.assertEqual(zero["delta"], "0")
        self.assertEqual(self.core.events("owner", first["task"]), events)
        for bad in (dict(page=True), dict(page=2), dict(left=right), dict(left=[]), dict(path=".")):
            with self.assertRaises(ValueError):
                post(dict(args, **bad))
        with self.assertRaises(PermissionError):
            post(dict(args, right=other))
        post(dict(operation="result_withdraw", id=right, confirmed=True))
        with self.assertRaises(PermissionError):
            post(args)
        restored = post(dict(operation="result_restore", id=left, previous=right, confirmed=True))
        self.assertEqual(post(dict(args, right=restored["id"]))["changes"], [])

    def test_compare_pages_recheck_source(self):
        first = self.save(DATA)
        left = docs.command(self.core.path, first)["id"]
        second = self.save("id,amount\n" + "".join(f"a{i:02},3\n" for i in range(21)), left)
        right = docs.command(self.core.path, second)["id"]
        args = dict(operation="result_compare", left=left, right=right)
        view = docs.command(self.core.path, args)
        self.assertTrue(view["more"])
        self.assertEqual(len(view["changes"]), 20)
        args.update(page=2)
        tail = docs.command(self.core.path, args)
        self.assertFalse(tail["more"])
        self.assertEqual([r["id"] for r in tail["changes"]], ["a20", "missing", "x,y", "z"])
        doc = docs.inspect(self.core.path, first["task"])
        docs._obj_path(self.core.path, "inputs", doc["input_hash"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            docs.command(self.core.path, args)

    def test_result_race_withdrawal_and_cold_copy(self):
        from concurrent.futures import ThreadPoolExecutor
        from cognitive_os import instance_archive
        from cognitive_os.task_core import results, inspection

        def post(args):
            return docs.command(self.core.path, args)

        first = self.save(DATA)
        for bad in (dict(confirmed=1), dict(report_digest="0"*64), dict(path="/tmp")):
            with self.assertRaises((PermissionError, ValueError)):
                post({**first, **bad})
        head = post(first)["id"]
        with self.assertRaises(PermissionError):
            post(first)
        choices = [self.save(DATA.replace("9007199254740993", str(i)), head) for i in range(2)]

        def race(args):
            try:
                return post(args)
            except PermissionError:
                return None

        with ThreadPoolExecutor(2) as pool:
            winner, = filter(None, pool.map(race, choices))
        self.assertEqual(winner["number"], 2)
        get = dict(operation="result_download", id=winner["id"])
        payload = post(get)["payload"]
        self.assertEqual(json.loads(payload)["previous"], head)
        self.assertEqual(digest(payload.encode()), winner["id"])
        post(dict(operation="result_withdraw", id=head, confirmed=True))
        with self.assertRaises(PermissionError):
            post(dict(get, id=head))
        self.assertEqual(post(get)["payload"], payload)
        self.assertEqual(docs.inspect(self.core.path, first["task"])["state"], "accepted")
        copy = self.root / "cold"
        config = self.core.path.parent.parent
        anchor = instance_archive.build(config, copy)
        from tests.probe_v4_cold_replay import rehearse
        self.assertEqual(rehearse(copy, anchor)["counts"]["csv"], dict(total=2, withdrawn=1))
        dest = self.root / "restore"
        instance_archive.build(copy, dest, anchor)
        path = dest / "data" / self.core.path.relative_to(config)
        with inspection.readonly(path) as db:
            archive = results.history(db, path, verify=True)
        self.assertTrue(archive[head]["withdrawn"])
        self.assertEqual(archive[winner["id"]]["series"], head)
        post(dict(operation="result_withdraw", id=winner["id"], confirmed=True))
        with self.assertRaises(PermissionError):
            post(dict(first, previous=winner["id"]))
        results._object(self.core.path, winner["id"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            instance_archive.build(config, self.root / "invalid")

    def test_failed_event_has_no_visible_version(self):
        args = self.save(DATA)
        with patch("cognitive_os.task_core.results.event", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                docs.command(self.core.path, args)
        self.assertFalse(docs.command(self.core.path, dict(operation="result_list"))["versions"])
        self.assertEqual(docs.command(self.core.path, args)["number"], 1)

    def test_continue_with_live_ancestor_only_after_head_withdrawal(self):
        from cognitive_os import instance_archive

        def post(**args):
            return docs.command(self.core.path, args)

        first = post(**self.save(DATA))["id"]
        second = post(**self.save(DATA.replace("9007199254740993", "2"), first))["id"]
        other = post(**self.save(DATA.replace("9007199254740993", "3")))["id"]
        restore = dict(operation="result_restore", id=first, previous=second, confirmed=True)
        with self.assertRaises(PermissionError):
            post(**restore)
        post(operation="result_withdraw", id=second, confirmed=True)
        for change in (dict(id=other), dict(id=second), dict(confirmed=False), dict(previous=other)):
            with self.assertRaises(PermissionError):
                post(**{**restore, **change})
        new = post(**restore)
        with self.assertRaises(PermissionError):
            post(**restore)
        post(operation="result_withdraw", id=first, confirmed=True)
        for ref in (first, second):
            with self.assertRaises(PermissionError):
                post(operation="result_download", id=ref)
        data = json.loads(post(operation="result_download", id=new["id"])["payload"])
        self.assertEqual((data["number"], data["previous"], data["restored_from"]), (3, second, first))
        self.assertEqual(post(**self.save(DATA.replace("9007199254740993", "4"), new["id"]))["number"], 4)
        instance_archive.build(self.core.path.parent.parent, self.root / "verified")
