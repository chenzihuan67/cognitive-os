from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_cli,file_semantic as embedding,knowledge_index as lexical,knowledge_vector as vectors
from cognitive_os import knowledge_hybrid
from cognitive_os.vault_candidate import Vault


@unittest.skipUnless(find_spec("sqlite_vec"),"optional pinned vector extension")
class VectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"butler-files-lab-vector"
        file_cli.create(self.root)
        lexical.initialize(self.root)
        vectors.initialize(self.root)
        self.vault=Vault(self.root/"vault")
        self.addCleanup(self.vault.close)
        # Fixture injection tests storage/gates only. Actual pinned CPU inference is a separate probe.
        self.embedder=embedding.PublicEmbedding.__new__(embedding.PublicEmbedding)
        def encode(texts):
            return [[1.0 if i==(0 if "PINE" in t else 1) else 0.0 for i in range(384)] for t in texts]
        self.embedder.encode=encode

    def source(self,batch,text):
        path=Path(self.tmp.name)/(batch+".txt")
        path.write_text(text,encoding="utf8")
        self.vault.ingest(batch,"owner",path)
        return self.vault.manifest(batch)[0]["entries"][0]["occurrence"]

    def test_admission_incremental_hybrid_and_withdrawal(self):
        first=self.source("first","PINE\nORCHID")
        second=self.source("second","PINE TREE")
        with self.assertRaises(ValueError):
            vectors.add(self.root,"first",first,[0],self.embedder)
        lexical.add(self.root,"first",first)
        lexical.add(self.root,"second",second)
        self.assertEqual(vectors.add(self.root,"first",first,[0],self.embedder)["added"],1)
        self.assertEqual(vectors.add(self.root,"first",first,[0,1],self.embedder)["reused"],1)
        vectors.add(self.root,"second",second,[0],self.embedder)
        related=knowledge_hybrid.search(self.root,"PINE",self.embedder)
        self.assertEqual(len(related["literal_hits"]),2)
        self.assertEqual(sum(c["also_literal_candidate"] for c in related["semantic_candidates"]),2)
        self.assertFalse(related["semantic_rank_is_truth"])
        self.vault.withdraw("first")
        self.assertTrue(all(h["batch"]=="second" for h in vectors.rank(self.root,"PINE",self.embedder)["candidates"]))
        self.assertEqual(vectors.prune(self.root)["removed_sources"],1)

    def test_invalid_vector_and_reference_rejected(self):
        occ=self.source("first","PINE")
        lexical.add(self.root,"first",occ)
        with self.assertRaises(ValueError):
            vectors.add(self.root,"first",occ,[0,0],self.embedder)
        with patch.object(self.embedder,"encode",return_value=[[float("nan")]*384]):
            with self.assertRaises(ValueError):
                vectors.add(self.root,"first",occ,[0],self.embedder)
        self.assertEqual(vectors.rank(self.root,"PINE",self.embedder)["candidates"],[])
        vectors.add(self.root,"first",occ,[0],self.embedder)
        with closing(sqlite3.connect(self.root/vectors.DB_NAME)) as db,db:
            db.execute("UPDATE refs SET unit_digest='fake'")
        with self.assertRaisesRegex(ValueError,"passage changed"):
            vectors.rank(self.root,"PINE",self.embedder)

if __name__=="__main__":
    unittest.main()
