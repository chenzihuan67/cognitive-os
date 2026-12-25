from contextlib import closing
import hashlib
from importlib.metadata import version,PackageNotFoundError
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_cli,file_workflow as wf
from cognitive_os.file_retrieval import FileRetrieval
from cognitive_os.vault_candidate import hashfile


def available():
    try:
        return all(version(name)==wanted for name,wanted in wf.PINS.items())
    except PackageNotFoundError:
        return False


class NormalRuntime(unittest.TestCase):
    def test_import_does_not_load_optional_sdk(self):
        p=subprocess.run([sys.executable,"-c",
             "import sys; import cognitive_os.file_workflow; assert 'langgraph' not in sys.modules"],
             capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)


@unittest.skipUnless(available(),"optional pinned LangGraph checkpoint packages not installed")
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/"butler-files-lab-workflow"
        file_cli.create(self.root)
        (self.root/"inbox"/"a.txt").write_text("CANARY-SOURCE-TEXT Cedar\nPine second\n",encoding="utf8")
        (self.root/"inbox"/"b.csv").write_text("key,amount\nALMOND,29\n",encoding="utf8")
        rows=file_cli.ingest(self.root,"b")["files"]
        self.occurrences=[r["occurrence"] for r in rows]
        self.plan=wf.create_plan(self.root,self.occurrences,["Cedar","ALMOND","Pine"])
        self.id=self.plan["plan_id"]
        self.anchor=self.plan["plan_sha256"]
        self.original=hashfile(self.root/"vault"/"vault.db")

    def tearDown(self):
        self.temp.cleanup()

    def args(self):
        return self.root,self.id,self.anchor

    def cli(self,action,*extra, expect=0):
        process=subprocess.run([sys.executable,"-m","cognitive_os.file_workflow",action,
                                str(self.root),self.id,self.anchor,*extra],capture_output=True,timeout=45)
        self.assertEqual(process.returncode,expect,process.stderr.decode(errors="replace"))
        return json.loads(process.stdout) if expect==0 else None

    def test_real_restart_and_explicit_review(self):
        self.assertEqual(self.plan["authority"],"none")
        self.assertEqual(self.cli("status")["phase"],"registered")
        one=self.cli("run","--step")
        self.assertEqual(one["completed_queries"],1)
        pending=self.cli("run")
        self.assertEqual(pending["phase"],"awaiting_owner")
        self.assertEqual(pending["completed_queries"],3)
        self.assertEqual(pending["evidence_sha256"][0],one["evidence_sha256"][0])
        self.assertEqual(self.cli("run"),pending)
        evidence=self.cli("evidence")
        self.assertEqual(evidence["evidence"][1]["hits"][0]["excerpt"],'["ALMOND", "29"]')
        self.assertEqual(evidence["review_binding"],pending["review_binding"])
        self.assertEqual(self.cli("review",pending["review_binding"],"reviewed")["phase"],"reviewed")
        self.assertEqual(self.cli("status")["phase"],"reviewed")
        self.cli("review",pending["review_binding"],"reviewed",expect=1)
        self.assertEqual(hashfile(self.root/"vault"/"vault.db"),self.original)
        checkpoint=self.root/"workflows"/self.id/"checkpoint.sqlite3"
        data=checkpoint.read_bytes()
        self.assertNotIn(b"CANARY-SOURCE-TEXT",data)
        self.assertNotIn(b"ALMOND",data)
        self.assertNotIn(b"Cedar",data)

    def test_retry_failed_read_only_node_after_completed_checkpoint(self):
        first=wf.advance(*self.args(),one_step=True)
        original=FileRetrieval.search
        def fail(retrieval,query):
            if query=="ALMOND":
                raise RuntimeError("injected read failure")
            return original(retrieval,query)
        with patch.object(FileRetrieval,"search",fail):
            with self.assertRaisesRegex(RuntimeError,"injected"):
                wf.advance(*self.args())
        self.assertEqual(wf.status(*self.args())["completed_queries"],1)
        pending=wf.advance(*self.args())
        self.assertEqual(pending["evidence_sha256"][0],first["evidence_sha256"][0])
        self.assertEqual(pending["phase"],"awaiting_owner")
        self.assertEqual(wf.decide(*self.args(),pending["review_binding"],"rejected")["phase"],"rejected")
        self.assertEqual(hashfile(self.root/"vault"/"vault.db"),self.original)

    def test_withdrawal_blocks_resume_and_pending_review(self):
        first=wf.advance(*self.args(),one_step=True)
        self.assertEqual(first["completed_queries"],1)
        # A second independent plan enters review before withdrawal.
        other=wf.create_plan(self.root,self.occurrences,["Cedar"])
        oargs=(self.root,other["plan_id"],other["plan_sha256"])
        pending=wf.advance(*oargs)
        file_cli.withdraw(self.root,"b")
        for action in (lambda:wf.advance(*self.args()),lambda:wf.status(*self.args()),
                       lambda:wf.review_evidence(*oargs),
                       lambda:wf.decide(*oargs,pending["review_binding"],"reviewed")):
            with self.assertRaises(ValueError):
                action()

    def test_bad_anchor_decision_and_cross_plan(self):
        with self.assertRaisesRegex(ValueError,"anchor"):
            wf.advance(self.root,self.id,"0"*64)
        pending=wf.advance(*self.args())
        other=wf.create_plan(self.root,self.occurrences,["Cedar"])
        oargs=(self.root,other["plan_id"],other["plan_sha256"])
        wf.advance(*oargs)
        with self.assertRaisesRegex(ValueError,"binding"):
            wf.decide(*oargs,pending["review_binding"],"reviewed")
        with self.assertRaises(ValueError):
            wf.decide(*self.args(),"0"*64,"reviewed")
        self.assertEqual(wf.status(*self.args())["phase"],"awaiting_owner")

    def test_lease_and_missing_checkpoint(self):
        lease=self.root/"workflows"/self.id/"lease.sqlite3"
        with closing(sqlite3.connect(lease)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                wf.advance(*self.args())
        self.assertEqual(wf.status(*self.args())["phase"],"registered")
        checkpoint=lease.with_name("checkpoint.sqlite3")
        checkpoint.unlink()
        with self.assertRaises(OSError):
            wf.advance(*self.args())

    def test_tampered_plan_and_object(self):
        wf.advance(*self.args(),one_step=True)
        directory=self.root/"workflows"/self.id
        plan=directory/"plan.json"
        original=plan.read_bytes()
        plan.write_bytes(original+b" ")
        with self.assertRaisesRegex(ValueError,"anchor"):
            wf.status(*self.args())
        plan.write_bytes(original)
        parsed=json.loads(original)
        path=self.root/"vault"/"objects"/"owner"/parsed["selection"][0]["sha256"]
        data=path.read_bytes()
        path.write_bytes(b"X"+data[1:])
        with self.assertRaises(ValueError):
            wf.advance(*self.args())

    def test_no_raw_text_in_checkpoint_interrupt_and_no_network(self):
        pending=wf.advance(*self.args())
        self.assertNotIn("Cedar",json.dumps(pending))
        self.assertNotIn("CANARY-SOURCE-TEXT",json.dumps(pending))
        p=subprocess.run([sys.executable,"-c",
            "from cognitive_os.file_workflow import block_parent_network; import socket; "
            "block_parent_network(); socket.getaddrinfo('example.invalid',443)"],
            capture_output=True,timeout=10)
        self.assertNotEqual(p.returncode,0)
        self.assertIn(b"file workflow does not use network",p.stderr)

    def test_invalid_query_or_selection_and_no_premature_review(self):
        for occurrences,values in [(self.occurrences,[]),(self.occurrences,["x","x"]),
                                   (self.occurrences,[{}]),(["../"],["Cedar"])]:
            with self.assertRaises(ValueError):
                wf.create_plan(self.root,occurrences,values)
        with self.assertRaises(ValueError):
            wf.review_evidence(*self.args())
        with self.assertRaises(ValueError):
            wf.decide(*self.args(),"0"*64,"reviewed")

    def test_abrupt_child_exit_after_read_before_next_checkpoint(self):
        one=wf.advance(*self.args(),one_step=True)
        self.assertEqual(one["completed_queries"],1)
        crash="""import os,sys
from cognitive_os import file_workflow as wf
from cognitive_os.file_retrieval import FileRetrieval
wf.block_parent_network()
original=FileRetrieval.search
def fault(self,query):
    result=original(self,query)
    if query=='ALMOND':
        os._exit(77)
    return result
FileRetrieval.search=fault
wf.advance(sys.argv[1],sys.argv[2],sys.argv[3])
"""
        result=subprocess.run([sys.executable,"-c",crash,str(self.root),self.id,self.anchor],capture_output=True,timeout=45)
        self.assertEqual(result.returncode,77,result.stderr)
        # OS releases lease and SQLite recovers the durable checkpoint; no prior authority is imported.
        self.assertEqual(wf.status(*self.args())["completed_queries"],1)
        pending=wf.advance(*self.args())
        self.assertEqual(pending["evidence_sha256"][0],one["evidence_sha256"][0])
        self.assertEqual(pending["phase"],"awaiting_owner")
        self.assertEqual(hashfile(self.root/"vault"/"vault.db"),self.original)
