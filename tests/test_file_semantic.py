"""No real or private models in CI; real pinned public probe is separate."""
from importlib.metadata import PackageNotFoundError,version
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from cognitive_os import file_cli,file_memory,file_semantic as sem,file_workflow as wf
from cognitive_os.vault_candidate import hashfile


def vector(i):
    return [float(j==i) for j in range(sem.DIM)]


class RankCore(unittest.TestCase):
    def test_cosine_and_finite_shape(self):
        self.assertEqual(sem.distances([vector(0),vector(0),vector(1),[-x for x in vector(0)]],3),
                         [1.,0.,-1.])
        for wrong in ([vector(0)], [vector(0),[0.]*sem.DIM],
                      [vector(0),[float("nan")]*sem.DIM], [vector(0),[1.]]):
            with self.assertRaises(ValueError):
                sem.distances(wrong,1)

    def test_no_implicit_optional_import_or_unverified_public_artifact(self):
        code="import sys; import cognitive_os.file_semantic; assert 'fastembed' not in sys.modules"
        result=subprocess.run([sys.executable,"-c",code],capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                sem.PublicEmbedding(tmp)


def available():
    try:
        return all(version(n)==v for n,v in wf.PINS.items())
    except PackageNotFoundError:
        return False


@unittest.skipUnless(available(),"optional reviewed workflow packages unavailable")
class SemanticScope(unittest.TestCase):
    def setUp(self):
        from cognitive_os.butler.memory_agent_candidate import fixture
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root,self.selection=fixture(self.temp.name)

    def test_candidate_only_selected_source_and_readonly(self):
        class FixtureEncoder:
            def encode(inner,texts):
                self.assertEqual(len(texts),4)
                self.assertFalse(any("UNSELECTED-FIXTURE-CANARY" in x for x in texts))
                return [vector(0),vector(1),vector(0),vector(2)]
        before=hashfile(self.root/file_memory.DB_NAME)
        vault=hashfile(self.root/"vault"/"vault.db")
        result=sem.rank(self.root,self.selection,"semantic fixture",FixtureEncoder())
        self.assertEqual(result["candidates"][0]["entry"],"multilingual")
        self.assertEqual(result["candidates"][0]["cosine"],1.)
        self.assertFalse(result["exact_match_claimed"])
        self.assertFalse(result["claim_truth_verified"])
        self.assertFalse(result["automatic_application"])
        self.assertNotIn("matched_units",result)
        self.assertEqual(before,hashfile(self.root/file_memory.DB_NAME))
        self.assertEqual(vault,hashfile(self.root/"vault"/"vault.db"))

    def test_withdrawal_after_encoding_revokes_entire_result(self):
        class Withdraw:
            def encode(inner,texts):
                file_cli.withdraw(self.root,"selected")
                return [vector(0)]*len(texts)
        with self.assertRaises(ValueError):
            sem.rank(self.root,self.selection,"probe",Withdraw())

    def test_revoked_before_encoding_refuses_to_call_model(self):
        file_memory.revoke(self.root,"meeting",1)
        class Never:
            def encode(inner,texts):
                self.fail("unavailable source reached embedding")
        with self.assertRaises(ValueError):
            sem.rank(self.root,self.selection,"probe",Never())
