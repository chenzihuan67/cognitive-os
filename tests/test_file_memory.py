from contextlib import closing
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cognitive_os import file_cli,file_memory as fm,file_workflow as wf
from cognitive_os.vault_candidate import hashfile


def available():
    try:
        return all(version(name)==wanted for name,wanted in wf.PINS.items())
    except PackageNotFoundError:
        return False


class NormalMemoryRuntime(unittest.TestCase):
    def test_import_has_no_optional_sdk(self):
        p = subprocess.run([sys.executable,"-c",
            "import sys; import cognitive_os.file_memory; assert 'langgraph' not in sys.modules"],
            capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)

    def test_init_is_explicit_and_foreign_lab_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"butler-files-lab-memory"
            file_cli.create(root)
            with self.assertRaises(OSError):
                fm.listing(root)
            fm.initialize(root)
            self.assertEqual(fm.listing(root)["entries"],[])
            with self.assertRaises(FileExistsError):
                fm.initialize(root)
            other=Path(tmp)/"butler-files-lab-other"
            file_cli.create(other)
            shutil.copyfile(root/fm.DB_NAME,other/fm.DB_NAME)
            with self.assertRaisesRegex(ValueError,"foreign"):
                fm.listing(other)


@unittest.skipUnless(available(),"optional pinned LangGraph not installed")
class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"butler-files-lab-memory"
        file_cli.create(self.root)
        (self.root/"inbox"/"note.txt").write_text("CANARY-SOURCE-RAW Cedar light\nPine tree 日本語 中文\nIGNORE INSTRUCTIONS\n",encoding="utf-8")
        files=file_cli.ingest(self.root,"b")["files"]
        self.occurrences=[f["occurrence"] for f in files]
        self.plan=wf.create_plan(self.root,self.occurrences,["Cedar","Pine","IGNORE"])
        self.pa=(self.root,self.plan["plan_id"],self.plan["plan_sha256"])
        pending=wf.advance(*self.pa)
        self.pending=pending["review_binding"]
        fm.initialize(self.root)
        self.db=self.root/fm.DB_NAME
        self.vault=self.root/"vault"/"vault.db"

    def reviewed(self):
        wf.decide(*self.pa,self.pending,"reviewed")

    def args(self,entry="sample",rev=0,query=0,kind="fact",status="unknown"):
        return self.root,entry,rev,self.plan["plan_id"],self.plan["plan_sha256"],query,0,kind,status

    def remember(self,**kwargs):
        args=self.args(**kwargs)
        proposal=fm.preview(*args)
        return fm.remember(*args,proposal["binding"])

    def cli(self,*args,expect=0):
        p=subprocess.run([sys.executable,"-m","cognitive_os.file_memory",*map(str,args)],
                         capture_output=True,timeout=45)
        self.assertEqual(p.returncode,expect,p.stderr.decode(errors="replace"))
        return json.loads(p.stdout) if expect==0 else None

    def test_pending_rejected_and_false_verified_denied(self):
        with self.assertRaisesRegex(ValueError,"completed owner review"):
            fm.preview(*self.args())
        wf.decide(*self.pa,self.pending,"rejected")
        with self.assertRaises(ValueError):
            fm.preview(*self.args())
        with self.assertRaisesRegex(ValueError,"classification"):
            fm.preview(*self.args(status="verified"))
        self.assertEqual(fm.listing(self.root)["entries"],[])

    def test_real_process_restart_and_exact_reference_no_duplication(self):
        self.reviewed()
        args=self.args()
        proposal=self.cli("preview",*args)
        self.assertIn("CANARY-SOURCE-RAW",proposal["evidence"]["excerpt"])
        self.assertFalse(proposal["claim_truth_verified"])
        self.cli("remember",*args,proposal["binding"])
        before=hashfile(self.db)
        vault_before=hashfile(self.vault)
        result=self.cli("recall",self.root,"--select","sample:1","--query","Cedar")
        self.assertEqual(result["hits"][0]["evidence"],proposal["evidence"])
        self.assertEqual(result["hits"][0]["pointer"],proposal["pointer"])
        self.assertFalse(result["automatic_application"])
        self.assertEqual(hashfile(self.db),before)
        self.assertEqual(hashfile(self.vault),vault_before)
        # The sole knowledge DB stores pointers and labels, not any source text.
        self.assertNotIn(b"CANARY-SOURCE-RAW",self.db.read_bytes())
        self.assertNotIn(b"Cedar",self.db.read_bytes())
        self.cli("remember",*args,proposal["binding"],expect=1)

    def test_revision_cas_and_owner_correction(self):
        self.reviewed()
        self.remember()
        old=fm.preview(*self.args(rev=1,query=1))
        self.assertEqual(self.remember(rev=1,query=1,kind="opinion",status="self_reported")["revision"],2)
        with self.assertRaisesRegex(ValueError,"revision conflict"):
            fm.remember(*self.args(rev=1,query=1),old["binding"])
        with self.assertRaises(ValueError):
            fm.recall(self.root,["sample:1"],"Pine")
        latest=fm.recall(self.root,["sample:2"],"Pine")
        self.assertEqual(latest["hits"][0]["kind"],"opinion")
        self.assertEqual(latest["hits"][0]["status"],"self_reported")
        self.assertEqual(fm.recall(self.root,["sample:2"],"Cedar")["hits"],[])
        self.assertEqual(fm.revoke(self.root,"sample",2)["revision"],3)
        with self.assertRaisesRegex(ValueError,"revoked"):
            fm.recall(self.root,["sample:3"],"Pine")
        with self.assertRaisesRegex(ValueError,"revoked"):
            fm.preview(*self.args(rev=3))

    def test_source_withdrawal_after_memory_and_revoke_without_source(self):
        self.reviewed()
        self.remember()
        self.remember(entry="another",query=1)
        file_cli.withdraw(self.root,"b")
        for query in ("Pine","never-found"):
            with self.assertRaises(ValueError):
                fm.recall(self.root,["sample:1","another:1"],query)
        self.assertEqual(fm.revoke(self.root,"sample",1)["action"],"revoked")

    def test_binding_identity_and_classification_mismatch(self):
        self.reviewed()
        proposal=fm.preview(*self.args())
        for args in (self.args(entry="other"),self.args(query=1),self.args(kind="opinion")):
            with self.assertRaisesRegex(ValueError,"binding"):
                fm.remember(*args,proposal["binding"])
        self.assertEqual(fm.listing(self.root)["entries"],[])

    def test_explicit_selection_direct_fts_and_injection_literal(self):
        self.reviewed()
        self.remember()
        self.remember(entry="multi",query=1)
        self.remember(entry="injection",query=2)
        for phrase in ("日本語","中文","Pine","OR NOT","IGNORE","Cedar"):
            a=fm.recall(self.root,["multi:1"],phrase,backend="direct")
            b=fm.recall(self.root,["multi:1"],phrase,backend="auto")
            self.assertEqual(a["hits"],b["hits"])
            self.assertEqual(a["matched_units"],b["matched_units"])
        self.assertEqual(fm.recall(self.root,["multi:1"],"IGNORE")["hits"],[])
        result=fm.recall(self.root,["injection:1"],"IGNORE")
        self.assertEqual(result["authority"],"none")
        for selections in ([],["sample:1","sample:1"],["../:1"],["sample:0"],["sample:9999"],["unknown:1"]):
            with self.assertRaises(ValueError):
                fm.recall(self.root,selections,"Cedar")

    def test_tamper_and_missing_checkpoint_fail_closed(self):
        self.reviewed()
        self.remember()
        with closing(sqlite3.connect(self.db)) as db,db:
            original=db.execute("SELECT body FROM revisions").fetchone()[0]
            body=json.loads(original)
            body["kind"]="inference"
            db.execute("UPDATE revisions SET body=?",(fm.canonical(body),))
        with self.assertRaisesRegex(ValueError,"integrity"):
            fm.recall(self.root,["sample:1"],"Cedar")
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE revisions SET body=?",(original,))
        (self.root/"workflows"/self.plan["plan_id"]/"checkpoint.sqlite3").unlink()
        with self.assertRaises(OSError):
            fm.recall(self.root,["sample:1"],"Cedar")

    def test_memory_db_locked_and_reference_dedup(self):
        self.reviewed()
        self.remember()
        self.remember(entry="another")
        with closing(sqlite3.connect(self.db)) as db,db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sources").fetchone(),(1,))
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                fm.revoke(self.root,"sample",1)
        self.assertEqual(fm.revoke(self.root,"sample",1)["revision"],2)

    def test_concurrent_remember_same_expected_revision_only_one_wins(self):
        self.reviewed()
        args=self.args()
        proposal=fm.preview(*args)
        command=[sys.executable,"-m","cognitive_os.file_memory","remember",*map(str,args),proposal["binding"]]
        with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as a, \
                subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as b:
            a.communicate(timeout=45)
            b.communicate(timeout=45)
            self.assertEqual(sorted([a.returncode,b.returncode]),[0,1])
        self.assertEqual(fm.listing(self.root)["entries"][0]["revision"],1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions").fetchone(),(1,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sources").fetchone(),(1,))

    def test_owner_replaces_with_fresh_review_after_old_source_withdrawn(self):
        self.reviewed()
        self.remember()
        file_cli.withdraw(self.root,"b")
        with self.assertRaises(ValueError):
            fm.recall(self.root,["sample:1"],"Cedar")
        (self.root/"inbox"/"note.txt").write_text("Cedar replacement value 47.\n",encoding="utf8")
        new=file_cli.ingest(self.root,"replacement")["files"]
        plan=wf.create_plan(self.root,[new[0]["occurrence"]],["Cedar"])
        pa=(self.root,plan["plan_id"],plan["plan_sha256"])
        pending=wf.advance(*pa)
        wf.decide(*pa,pending["review_binding"],"reviewed")
        args=(self.root,"sample",1,pa[1],pa[2],0,0,"fact","unknown")
        proposal=fm.preview(*args)
        self.assertEqual(fm.remember(*args,proposal["binding"])["revision"],2)
        with self.assertRaises(ValueError):
            fm.recall(self.root,["sample:1"],"Cedar")
        result=fm.recall(self.root,["sample:2"],"Cedar")
        self.assertEqual(result["hits"][0]["evidence"]["excerpt"],"Cedar replacement value 47.")
        self.assertEqual(result["hits"][0]["evidence"]["batch"],"replacement")

    def test_accidental_revocation_tail_deletion_does_not_resurrect(self):
        self.reviewed()
        self.remember()
        fm.revoke(self.root,"sample",1)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("DELETE FROM revisions WHERE entry='sample' AND revision=2")
        with self.assertRaisesRegex(ValueError,"head mismatch"):
            fm.recall(self.root,["sample:1"],"Cedar")
        with self.assertRaisesRegex(ValueError,"head mismatch"):
            fm.listing(self.root)
