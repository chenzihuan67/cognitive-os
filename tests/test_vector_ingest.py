from importlib.util import find_spec
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import tempfile
import unittest

from cognitive_os import file_cli,knowledge_index as lex,knowledge_vector as vec,vector_ingest as intake,file_semantic
from cognitive_os.vault_candidate import Vault


class PlanValidation(unittest.TestCase):
    def test_split_same_source_and_budget(self):
        batches,total=intake.normalize([["a","a:1",list(range(128))],["b","b:1",[0]]])
        self.assertEqual(total,129)
        self.assertEqual([len(b) for b in batches],[1,2])
        with self.assertRaises(ValueError): intake.normalize([["a","a:1",[0]],["a","a:1",[1]]])
        with self.assertRaises(ValueError): intake.normalize([["a","a:1",[512]]])


@unittest.skipUnless(find_spec("sqlite_vec"),"optional vector extension")
class PlanIntegration(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)/"butler-files-lab-ingest"
        file_cli.create(self.root)
        lex.initialize(self.root)
        vec.initialize(self.root,precision="int8_rerank")
        path=Path(t.name)/"source.txt"
        path.write_text("\n".join(f"PINE evidence {i}" for i in range(70))+"\n",encoding="utf8")
        with closing(Vault(self.root/"vault")) as vault:
            vault.ingest("a","owner",path)
            occ=vault.manifest("a")[0]["entries"][0]["occurrence"]
        lex.add(self.root,"a",occ)
        p=intake.create(self.root,[["a",occ,list(range(70))]],precision="int8_rerank")
        self.args=(self.root,p["id"],p["plan_sha256"])
        self.embed=file_semantic.PublicEmbedding.__new__(file_semantic.PublicEmbedding)
        self.embed.encode=lambda texts:[[1.]+[0.]*383 for _ in texts]

    def test_committed_child_before_cursor_replay(self):
        original=vec.add_many
        def fail(*args,**kw):
            result=original(*args,**kw)
            self.assertEqual(result["added"],64)
            raise RuntimeError("hard gap simulated; actual probe uses os._exit")
        with patch.object(vec,"add_many",side_effect=fail),self.assertRaises(RuntimeError):
            intake.advance(*self.args,self.embed)
        self.assertEqual(intake.status(*self.args)["completed_units"],0)
        result=intake.advance(*self.args,self.embed)
        self.assertEqual((result["completed_units"],result["reused_this_pump"],result["added_this_pump"]),(64,64,0))
        result=intake.advance(*self.args,self.embed)
        self.assertEqual((result["completed_units"],result["added_this_pump"]),(70,6))
        self.assertTrue(result["complete"])
        self.assertEqual(intake.advance(*self.args,self.embed)["quanta"],0)
        with vec.opened(self.root,precision="int8_rerank") as (_,db,_):
            self.assertEqual(db.execute("SELECT COUNT(*) FROM refs").fetchone(),(70,))

    def test_source_withdrawal_freezes_plan(self):
        intake.advance(*self.args,self.embed)
        with closing(Vault(self.root/"vault")) as vault:
            vault.withdraw("a")
        self.assertFalse(intake.status(*self.args)["catalog_current"])
        with self.assertRaisesRegex(ValueError,"catalog changed"):
            intake.advance(*self.args,self.embed)
        self.assertEqual(intake.status(*self.args)["completed_units"],64)
        self.assertEqual(vec.rank(self.root,"PINE",self.embed,precision="int8_rerank")["candidates"],[])
