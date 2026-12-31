import asyncio
from contextlib import closing
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import io

from cognitive_os.file_parsers import extract, worker_extract, MAX_BYTES, office_preflight, PINS
from cognitive_os.file_retrieval import FileRetrieval,matches
from cognitive_os.vault_candidate import Vault,hashfile
from cognitive_os.butler.file_fixture import create_fixture
from cognitive_os.butler.file_scope import FileScope


def optional():
    try:
        return all(version(n)==v for n,v in PINS.values()) and version("defusedxml")=="0.7.1"
    except PackageNotFoundError:
        return False


class FileCore(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.vault,self.selected,self.names=create_fixture(self.root,office=False)

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def retrieval(self,backend="auto"):
        return FileRetrieval(self.vault.root,"owner",self.selected,backend=backend)

    def test_readonly_and_exact_source_evidence(self):
        before=hashfile(self.vault.root/"vault.db")
        with closing(self.retrieval()) as retrieval:
            result=retrieval.search("ORCHID")
            self.assertEqual(result["matched_units"],2)
            self.assertFalse(result["generated_answer"])
            self.assertEqual(result["hits"][0]["location"],{"line":1})
            self.assertEqual(result["hits"][1]["location"],{"record":3})
            for hit in result["hits"]:
                pos=hit["match_start"]-hit["excerpt_start"]
                self.assertEqual(hit["excerpt"][pos:pos+len("ORCHID")],"ORCHID")
                self.assertEqual(hit["manifest_sha256"],self.vault.manifest("batch")[1])
            self.assertEqual(result["history_head"],self.vault.history()["head"])
        self.assertEqual(before,hashfile(self.vault.root/"vault.db"))

    def test_fts_direct_multilingual_and_meta_characters(self):
        with closing(self.retrieval("direct")) as direct, closing(self.retrieval()) as indexed:
            for query in ("ORCHID","中文预算","月曜","月曜日","OR \"quoted\" * NOT","*","no matches","orchid"):
                a,b=direct.search(query),indexed.search(query)
                self.assertEqual(a["hits"],b["hits"])
                self.assertEqual(a["matched_units"],b["matched_units"])
            self.assertEqual(indexed.search("月曜")["backend"],"direct")
        # FTS unavailable fallback is observable, not a fabricated match.
        # The core normal runtime still functions via explicit direct mode.
        self.assertEqual(matches([{"text":"ABC"}],"ABC","direct"),([0],"direct"))

    def test_scope_hidden_unselected_and_source_mutation(self):
        with closing(self.retrieval()) as retrieval:
            self.assertEqual(retrieval.search("UNSELECTED-FIXTURE-CANARY")["hits"],[])
            self.assertEqual(retrieval.search("OTHER-SCOPE-CANARY")["hits"],[])
            (self.root/"source"/"notes.txt").write_text("changed",encoding="utf8")
            self.assertEqual(retrieval.search("ORCHID")["matched_units"],2)
        foreign,_=self.vault.manifest("foreign")
        foreign_id=next(e["occurrence"] for e in foreign["entries"] if e["kind"]=="file")
        with self.assertRaisesRegex(ValueError,"scope"):
            FileRetrieval(self.vault.root,"owner",[("foreign",foreign_id)])

    def test_withdrawal_invalidates_live_cache_and_restart(self):
        with closing(self.retrieval()) as retrieval:
            self.assertEqual(retrieval.search("ORCHID")["matched_units"],2)
            self.vault.withdraw("batch")
            with self.assertRaises(ValueError):
                retrieval.search("ORCHID")
            self.assertTrue(retrieval.closed)
            self.assertFalse(retrieval.cache)
            with self.assertRaises(ValueError):
                retrieval.list_files()
        with self.assertRaises(ValueError):
            self.retrieval()

    def test_tampered_archived_bytes_fail_closed_even_with_cache(self):
        with closing(self.retrieval()) as retrieval:
            retrieval.search("ORCHID")
            target=self.vault.root/"objects"/"owner"/retrieval.selection[0].sha256
            text=target.read_bytes()
            target.write_bytes(b"Z"+text[1:])
            with self.assertRaisesRegex(ValueError,"integrity"):
                retrieval.search("ORCHID")
            self.assertTrue(retrieval.closed)

    def test_manifest_projection_and_history_conflict(self):
        with closing(self.retrieval()) as retrieval:
            with self.vault.c:
                self.vault.c.execute("UPDATE occurrences SET path='changed' WHERE id=?",(self.selected[0][1],))
            with self.assertRaises(ValueError):
                retrieval.list_files()
            self.assertTrue(retrieval.closed)

    def test_history_tamper(self):
        with closing(self.retrieval()) as retrieval:
            with self.vault.c:
                self.vault.c.execute("UPDATE history SET hash=? WHERE seq=1",("0"*64,))
            with self.assertRaisesRegex(ValueError,"history"):
                retrieval.search("ORCHID")

    def test_single_file_batch_and_restart(self):
        single=self.root/"single.txt"
        single.write_text("one exact file",encoding="utf8")
        self.vault.ingest("single","owner",single)
        manifest,_=self.vault.manifest("single")
        selection=[("single",manifest["entries"][0]["occurrence"])]
        with closing(FileRetrieval(self.vault.root,"owner",selection)) as first:
            self.assertEqual(first.search("exact")["matched_units"],1)
        self.vault.close()
        self.vault=Vault(self.root/"vault")
        with closing(FileRetrieval(self.vault.root,"owner",selection)) as second:
            self.assertEqual(second.search("exact")["matched_units"],1)

    def test_invalid_grants_queries_and_close(self):
        for selected in ([],self.selected*2,[("batch","../bad")],[(1,2)]):
            with self.assertRaises(ValueError):
                FileRetrieval(self.vault.root,"owner",selected)
        with closing(self.retrieval()) as retrieval:
            for query in ("","  ","a\x00","x"*81,{}):
                with self.assertRaises(ValueError):
                    retrieval.search(query)
            retrieval.close()
            with self.assertRaises(ValueError):
                retrieval.search("hello")

    def test_model_facade_never_exposes_paths_or_authority(self):
        async def run():
            with closing(self.retrieval()) as retrieval:
                scope=FileScope(retrieval,budget=4)
                self.assertEqual((await scope.call("read_file",{"path":"../private"}))["outcome"],"denied")
                self.assertEqual((await scope.call("search_files",{"query":"ORCHID","path":"../"}))["outcome"],"denied")
                response=await scope.call("search_files",{"query":"ORCHID"})
                self.assertEqual(response["outcome"],"ok")
                self.assertEqual(response["data"]["matched_units"],2)
                self.assertNotIn("source_sha256",response["data"]["hits"][0])
                self.assertIn("source_sha256",scope.receipts[0][2]["hits"][0])
                self.vault.withdraw("batch")
                self.assertEqual((await scope.call("list_files",{}))["reason"],"selection_unavailable")
                self.assertEqual((await scope.call("search_files",{"query":"again"}))["reason"],"selection_closed")
        asyncio.run(run())


class ParserCore(unittest.TestCase):
    def test_text_csv_real_worker(self):
        for kind,data in (("txt","中文\nabc".encode()),("csv",b'name,n\n"two,line",4\n')):
            self.assertEqual(extract(kind,data),worker_extract(kind,data))

    def test_parser_budget_encoding_and_timeout(self):
        for kind,data in (("txt",b"\xff"),("txt",b"a"* (MAX_BYTES+1)),("csv",b'"unterminated'),("txt",b"x"*16385)):
            with self.assertRaises(ValueError):
                worker_extract(kind,data)
        from cognitive_os.worker_transport import WorkerTimeout
        with patch("cognitive_os.worker_transport.run_worker",side_effect=WorkerTimeout("worker timed out")):
            with self.assertRaisesRegex(ValueError,"timed out"):
                worker_extract("txt",b"abc")

    def test_fts5_unavailable_fallback(self):
        class NoFTS:
            def execute(self,*args):
                raise sqlite3.OperationalError("unavailable")
            def close(self):
                pass
        with patch("cognitive_os.file_retrieval.sqlite3.connect",return_value=NoFTS()):
            self.assertEqual(matches([{"text":"ABC"}],"ABC"),([0],"direct_unavailable"))


@unittest.skipUnless(optional(),"optional pinned office parsers not installed")
class OfficeIntegration(unittest.TestCase):
    def test_actual_pdf_docx_xlsx_vault_retrieval(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault,selected,_=create_fixture(Path(tmp),office=True)
            with closing(vault),closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                examples=[
                    ("PDF invoice", "f3", {"page":2}, "73"),
                    ("WILLOW", "f4", {"block":2,"kind":"table_row","row":1}, "Contract code"),
                    ("ALMOND", "f5", {"sheet":"Inventory","row":2}, "29"),
                    ("=1+2", "f5", {"sheet":"Inventory","row":3}, "=1+2")]
                for query,alias,location,expected in examples:
                    match,=retrieval.search(query)["hits"]
                    self.assertEqual(match["file"],alias)
                    self.assertEqual(match["location"],location)
                    self.assertIn(expected,match["excerpt"])
                self.assertEqual(retrieval.search("HIDDEN-FIXTURE-CANARY")["hits"],[])
                self.assertEqual(len(retrieval.list_files()),5)

    def test_office_zip_and_xml_negative_cases(self):
        for name,body in [
            ("../escape.xml",b"<x/>"),("word/vbaProject.bin",b"bad"),
            ("word/_rels/document.xml.rels",b'<R><rel TargetMode="External"/></R>'),
            ("word/document.xml",b'<!DOCTYPE x [<!ENTITY a "hi">]><x>&a;</x>'),
            ("xl/worksheets/sheet1.xml",b'<worksheet><row r="257"><c r="A257"/></row></worksheet>')
        ]:
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,"w") as archive:
                archive.writestr(name,body)
            with self.assertRaises(Exception):
                office_preflight(stream.getvalue(),"xlsx")
            with self.assertRaises(ValueError):
                worker_extract("xlsx",stream.getvalue())

    def test_empty_or_corrupt_office_is_not_a_fake_match(self):
        for kind in ("pdf","docx","xlsx"):
            with self.assertRaises(ValueError):
                worker_extract(kind,b"not a document")


class DisposableFileCLI(unittest.TestCase):
    def test_owner_copy_ingest_list_search_withdraw(self):
        from cognitive_os.file_cli import create,ingest,list_files,search,withdraw
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/"butler-files-lab-test"
            create(root)
            (root/"inbox"/"a.txt").write_text("owner selected item",encoding="utf8")
            (root/"inbox"/"b.txt").write_text("unselected item",encoding="utf8")
            ingest(root,"first")
            entries=list_files(root,"first")["files"]
            a=next(e["occurrence"] for e in entries if e["name"]=="a.txt")
            self.assertEqual(search(root,[a],"selected item")["matched_units"],1)
            self.assertEqual(search(root,[a],"unselected")["hits"],[])
            self.assertTrue(withdraw(root,"first")["withdrawn"])
            with self.assertRaises(ValueError):
                search(root,[a],"selected")

    def test_foreign_and_no_nested_directories(self):
        from cognitive_os.file_cli import create,ingest,checked
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            with self.assertRaises(ValueError):
                create(base/"not-a-lab")
            root=base/"butler-files-lab-test"
            create(root)
            with self.assertRaises(ValueError):
                create(root/"butler-files-lab-nested")
            (root/"inbox"/"directory").mkdir()
            with self.assertRaises(ValueError):
                ingest(root,"first")
            root2=base/"butler-files-lab-moved"
            root.rename(root2)
            with self.assertRaises(ValueError):
                checked(root2)


class AnswerGate(unittest.TestCase):
    def test_exact_literal_citation_and_no_semantic_promise(self):
        from cognitive_os.butler.file_answer_gate import check_answer
        with tempfile.TemporaryDirectory() as tmp:
            vault,selected,_=create_fixture(Path(tmp),office=False)
            with closing(vault),closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                receipt=retrieval.search("ORCHID")
                passed=check_answer(receipt,"41 [f2]")
                self.assertTrue(passed["accepted"])
                self.assertFalse(passed["semantic_claim_verified"])
                self.assertEqual(passed["location"],{"record":3})
                for invalid in ("4 [f2]","41 [f1]","41 [f8]","false statement [f2]","NOT FOUND","41"):
                    self.assertFalse(check_answer(receipt,invalid)["accepted"],invalid)
                absent=retrieval.search("UNSELECTED-FIXTURE-CANARY")
                self.assertTrue(check_answer(absent,"NOT FOUND")["accepted"])

    def test_ambiguous_evidence_not_accepted(self):
        from cognitive_os.butler.file_answer_gate import check_answer
        hit={"file":"f1","excerpt":"Value 1","location":{"line":1},"source_sha256":"x","manifest_sha256":"y"}
        receipt={"matched_units":2,"hits":[hit,{**hit,"location":{"line":2}}]}
        self.assertFalse(check_answer(receipt,"1 [f1]")["accepted"])


try:
    AGENT_PINNED=version("openai-agents")=="0.28.0" and version("mcp")=="1.30.0"
except PackageNotFoundError:
    AGENT_PINNED=False


@unittest.skipUnless(optional() and AGENT_PINNED,"optional isolated document and Agents SDK environment not installed")
class FileSDKIntegration(unittest.TestCase):
    def test_actual_scripted_agent_differential(self):
        from cognitive_os.butler.file_agent_candidate import qualify,SCENARIOS
        result=qualify()
        self.assertEqual(len(result["cases"]),len(SCENARIOS))
        self.assertTrue(all(case["direct_index_sdk_equal"] for case in result["cases"]))
        self.assertTrue(result["withdrawal_verified"])
        self.assertTrue(result["read_only_verified"])
        self.assertFalse(result["inference"])


class AnswerValueGate(unittest.TestCase):
    def test_host_binds_exact_literal_and_rejects_ambiguity(self):
        from cognitive_os.butler.file_answer_gate import check_value
        with tempfile.TemporaryDirectory() as tmp:
            vault,selected,_=create_fixture(Path(tmp),office=False)
            with closing(vault),closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                result=retrieval.search("ORCHID")
                self.assertEqual(check_value(result,"41")["file"],"f2")
                self.assertFalse(check_value(result,"ORCHID")["accepted"])
                self.assertFalse(check_value(result,"4")["accepted"])
                self.assertFalse(check_value(result,"NOT FOUND")["accepted"])


class TableLookup(unittest.TestCase):
    def test_csv_exact_value_without_model_and_not_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault,selected,_=create_fixture(Path(tmp),office=False)
            with closing(vault),closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                value=retrieval.lookup_table("f2","item","ORCHID","amount")
                self.assertEqual((value["status"],value["value"],value["location"],value["column"]),
                                 ("found","41",{"record":3},2))
                self.assertFalse(value["generated_answer"])
                self.assertEqual(retrieval.lookup_table("f2","item","not found","amount")["status"],"not_found")

    def test_duplicate_key_rejected_and_cli_lookup(self):
        from cognitive_os.file_cli import create,ingest,list_files,table
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"butler-files-lab-table"
            create(root)
            (root/"inbox"/"t.csv").write_text("key,amount\na,1\na,2\nb,\n",encoding="utf8")
            ingest(root,"b")
            occurrence=list_files(root,"b")["files"][0]["occurrence"]
            self.assertEqual(table(root,occurrence,"key","a","amount")["status"],"ambiguous")
            self.assertEqual(table(root,occurrence,"key","b","amount")["status"],"empty_cell")

    @unittest.skipUnless(optional(),"optional pinned document parsers not installed")
    def test_excel_formula_literal_and_unique_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault,selected,_=create_fixture(Path(tmp),office=True)
            with closing(vault),closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                value=retrieval.lookup_table("f5","item","ALMOND","count",sheet="Inventory")
                self.assertEqual((value["status"],value["value"],value["location"]),
                                 ("found","29",{"sheet":"Inventory","row":2}))
                formula=retrieval.lookup_table("f5","item","formula","count",sheet="Inventory")
                self.assertEqual(formula["value"],"=1+2")
                self.assertFalse(formula["formula_evaluated"])
                with self.assertRaises(ValueError):
                    retrieval.lookup_table("f5","item","HIDDEN-FIXTURE-CANARY","count",sheet="Hidden")
