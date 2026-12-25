"""Synthetic differential, integrity, and fixed-budget streaming acceptance."""
from contextlib import closing
import asyncio
import hashlib
from importlib.metadata import version,PackageNotFoundError
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

from cognitive_os import file_cli, file_stream
from cognitive_os.file_cli import SCOPE
from cognitive_os.vault_candidate import Vault, hashfile


class StreamFiles(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"butler-files-lab-stream"
        file_cli.create(self.root)
        self.inbox=self.root/"inbox"

    def ingest(self, body, name="a.txt", batch="b", stream=True):
        (self.inbox/name).write_bytes(body)
        rows=file_cli.ingest(self.root,batch,stream_text=stream)["files"]
        return [r["occurrence"] for r in rows]

    def search(self, selected, query, stream=True):
        return file_cli.search(self.root,selected,query,stream_text=stream)

    def test_small_differential_utf8_and_exact_locations(self):
        body="\ufeff\nA Orchid\r\n中文预算\rOrchid✿\u2028日本語\u2029A Orchid\n\nend".encode()
        ids=self.ingest(body)
        before=hashfile(self.root/"vault"/"vault.db")
        for q in ("Orchid","中文预算","日本","orchid","*","OR \"quoted\"","end"):
            old=self.search(ids,q,False)
            new=self.search(ids,q)
            self.assertEqual(new["hits"],old["hits"])
            self.assertEqual(new["matched_units"],old["matched_units"])
            self.assertEqual(new["history_head"],old["history_head"])
            self.assertEqual(new["verified_bytes"],len(body))
        self.assertEqual(before,hashfile(self.root/"vault"/"vault.db"))

    def test_large_txt_requires_explicit_lane_and_bounded_heap(self):
        # 8 MiB synthetic payload. Avoid building or caching it in search.
        line=b"canary "+b"x"*1015+b"\n"
        body=line*8192
        path=self.inbox/"large.txt"
        path.write_bytes(body)
        with self.assertRaises(ValueError):
            file_cli.ingest(self.root,"normal")
        ids=[r["occurrence"] for r in file_cli.ingest(self.root,"large",stream_text=True)["files"]]
        with self.assertRaises(ValueError):
            self.search(ids,"canary",False)
        tracemalloc.start()
        try:
            result=self.search(ids,"canary")
            _,peak=tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        # Whole-call heap includes SQLite/path/runtime bookkeeping, which differs
        # by platform (Windows CI observed 3.87 MB). Preserve the original strict
        # bound for the actual scanner and verify that doubling input cannot
        # double the whole-call heap. No limit or implementation is changed.
        self.assertLess(peak,8<<20)
        with file_stream.snapshot(self.root/"vault") as (vault,_):
            selected=file_stream.records_for(vault,SCOPE,[("large",ids[0])])[0]
            tracemalloc.start()
            try:
                self.assertEqual(file_stream.scan(vault,SCOPE,selected,"canary",[]),(8192,8192))
                _,scan_peak=tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            self.assertLess(scan_peak,2<<20)
        self.assertEqual(result["matched_units"],8192)
        self.assertEqual(len(result["hits"]),5)
        self.assertEqual(result["scanned_lines"],8192)
        self.assertEqual(result["verified_bytes"],len(body))
        self.assertTrue(result["truncated"])
        self.assertEqual(result["hits"][0]["source_sha256"],hashlib.sha256(body).hexdigest())
        self.assertFalse(result["generated_answer"])
        larger=line*16384
        bigger=self.ingest(larger,name="large.txt",batch="larger")
        tracemalloc.start()
        try:
            doubled=self.search(bigger,"canary")
            _,double_peak=tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(doubled["matched_units"],16384)
        self.assertEqual(doubled["verified_bytes"],len(larger))
        self.assertLess(double_peak,8<<20)
        self.assertLess(double_peak,peak+(2<<20))

    def test_tamper_at_tail_after_result_cap_fails_entire_request(self):
        body=b"HIT\n"*9000
        ids=self.ingest(body)
        obj=self.root/"vault"/"objects"/"owner"/hashlib.sha256(body).hexdigest()
        with obj.open("r+b") as f:
            f.seek(-1,2)
            f.write(b"!")
        with self.assertRaisesRegex(ValueError,"integrity"):
            self.search(ids,"HIT")

    def test_invalid_utf8_binary_and_logical_or_physical_line_budgets(self):
        for i,tail in enumerate((b"\xff",b"\x00",b"a"*(file_stream.MAX_UNIT+1),
                                 b"\r"*(file_stream.MAX_PHYSICAL_LINE_BYTES+1))):
            with self.subTest(i=i):
                ids=self.ingest(b"HIT\n"*7+tail,batch=f"b{i}")
                with self.assertRaises(ValueError):
                    self.search(ids,"HIT")

    def test_unselected_withdrawn_and_other_scope_never_returned(self):
        self.ingest(b"ONLY-SELECTED\n",batch="selected")
        (self.inbox/"b.txt").write_bytes(b"SECRET-UNSELECTED")
        rows=file_cli.ingest(self.root,"second",stream_text=True)["files"]
        picked=[next(r["occurrence"] for r in rows if r["name"]=="a.txt")]
        self.assertEqual(self.search(picked,"SECRET")["hits"],[])
        file_cli.withdraw(self.root,"second")
        with self.assertRaises(ValueError):
            self.search(picked,"ONLY")
        foreign=self.root/"external.txt"
        foreign.write_bytes(b"SECRET")
        with closing(Vault(self.root/"vault")) as vault:
            vault.ingest("foreign","different",foreign)
        with self.assertRaises(ValueError):
            self.search(["foreign:0"],"SECRET")

    def test_non_text_duplicate_selection_and_total_budget(self):
        ids=self.ingest(b"needle\n")
        with self.assertRaises(ValueError):
            self.search(ids*2,"needle")
        with patch.object(file_stream,"MAX_BATCH_BYTES",2):
            with self.assertRaisesRegex(ValueError,"total streaming byte budget"):
                self.search(ids,"needle")
        (self.inbox/"a.txt").unlink()
        ids=self.ingest(b"col\nneedle\n",name="a.csv",batch="csv",stream=False)
        with self.assertRaises(ValueError):
            self.search(ids,"needle")
        with self.assertRaises(ValueError):
            file_cli.ingest(self.root,"stream-csv",stream_text=True)

    def test_pinned_read_only_scope_and_revoke(self):
        from cognitive_os.butler.file_scope import FileScope
        ids=self.ingest(b"needle\n")
        with closing(file_stream.StreamRetrieval(self.root/"vault","owner",[("b",ids[0])])) as retrieval:
            scope=FileScope(retrieval, budget=4)
            async def call():
                listed=await scope.call("list_files",{})
                self.assertEqual(listed["data"]["files"][0]["file"],"f1")
                self.assertEqual((await scope.call("search_files",{"query":"needle","path":"outside"}))["outcome"],"denied")
                result=await scope.call("search_files",{"query":"needle"})
                self.assertEqual(result["data"]["matched_units"],1)
                self.assertNotIn("source_sha256",result["data"]["hits"][0])
                self.assertIn("source_sha256",scope.receipts[-1][2]["hits"][0])
                file_cli.withdraw(self.root,"b")
                revoked=await scope.call("search_files",{"query":"needle"})
                self.assertEqual(revoked["reason"],"selection_unavailable")
            asyncio.run(call())
            self.assertTrue(retrieval.closed)

    def test_actual_optional_agents_sdk_stream_differential(self):
        try:
            installed=version("openai-agents")=="0.28.0" and version("mcp")=="1.30.0"
        except PackageNotFoundError:
            installed=False
        if not installed:
            self.skipTest("optional pinned Agents SDK environment not installed")
        from cognitive_os.butler.file_agent_candidate import scripted_search
        from cognitive_os.butler.file_scope import FileScope
        ids=self.ingest((b"needle "+b"x"*1000+b"\n")*2048)
        direct=self.search(ids,"needle")
        with closing(file_stream.StreamRetrieval(self.root/"vault","owner",[("b",ids[0])])) as retrieval:
            scope=FileScope(retrieval)
            receipt=asyncio.run(scripted_search(scope,"needle"))
        self.assertEqual(receipt,direct)
        self.assertFalse(receipt["generated_answer"])

    def test_cli_actual_ingest_search_and_rejection(self):
        (self.inbox/"one.txt").write_text("needle\n",encoding="utf8")
        def cli(action,*args):
            return subprocess.run([sys.executable,"-m","cognitive_os.file_cli",action,
                                   str(self.root),*args],capture_output=True,timeout=20)
        ingest=cli("ingest","cli","--stream-text")
        self.assertEqual(ingest.returncode,0,ingest.stderr)
        occurrence=json.loads(ingest.stdout)["files"][0]["occurrence"]
        result=cli("search","--select",occurrence,"--query","needle","--stream-text")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)["matched_units"],1)
        cli("withdraw","cli")
        reject=cli("search","--select",occurrence,"--query","needle","--stream-text")
        self.assertEqual(reject.returncode,1)
        self.assertEqual(reject.stdout,b"")


if __name__=="__main__":
    unittest.main()
