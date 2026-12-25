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

    def test_batched_admission_atomic_and_no_duplicate(self):
        first=self.source("first","PINE\nORCHID")
        second=self.source("second","PINE TREE\nMAPLE")
        lexical.add_many(self.root,[("first",first),("second",second)])
        both=[("first",first,[0,1]),("second",second,[0,1])]
        with self.assertRaises(ValueError):
            vectors.add_many(self.root,[both[0],("second",second,[99])],self.embedder)
        self.assertEqual(vectors.rank(self.root,"PINE",self.embedder)["candidates"],[])
        self.assertEqual(vectors.add_many(self.root,both,self.embedder)["added"],4)
        self.assertEqual(vectors.add_many(self.root,both,self.embedder)["reused"],4)
        with self.assertRaises(ValueError):
            vectors.add_many(self.root,[both[0],both[0]],self.embedder)
        with lexical.opened(self.root,True) as (_,db):
            db.execute("UPDATE units SET digest='bad'")
        with self.assertRaisesRegex(ValueError,"admitted lexical passage changed"):
            vectors.add_many(self.root,both,self.embedder)
        with self.assertRaisesRegex(ValueError,"admitted lexical passage changed"):
            vectors.rank(self.root,"PINE",self.embedder)

    def test_batched_late_embedding_failure_rolls_back_real_virtual_table(self):
        first=self.source("first","PINE\nORCHID\nMAPLE\nOAK")
        second=self.source("second","PINE TREE\nMAPLE")
        lexical.add_many(self.root,[("first",first),("second",second)])
        both=[("first",first,[0,1,2,3]),("second",second,[0,1])]
        normal=self.embedder.encode
        calls=[]
        def broken(texts):
            calls.append(len(texts))
            return normal(texts) if len(calls)==1 else [[float("nan")]*384 for _ in texts]
        with patch.object(self.embedder,"encode",side_effect=broken),self.assertRaises(ValueError):
            vectors.add_many(self.root,both,self.embedder)
        self.assertEqual(calls,[4,2])
        with vectors.opened(self.root) as (_,db,_):
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sources").fetchone(),(0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM refs").fetchone(),(0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vectors").fetchone(),(0,))
        self.assertEqual(vectors.add_many(self.root,both,self.embedder)["added"],6)

    def test_opt_in_compact_rerank_fresh_source_and_separate_default(self):
        first=self.source("first","PINE\nORCHID")
        second=self.source("second","PINE TREE\nMAPLE")
        lexical.add_many(self.root,[("first",first),("second",second)])
        mode="int8_rerank"
        vectors.initialize(self.root,precision=mode)
        both=[("first",first,[0,1]),("second",second,[0,1])]
        self.assertEqual(vectors.add_many(self.root,both,self.embedder,precision=mode)["added"],4)
        self.assertEqual(vectors.add_many(self.root,both,self.embedder,precision=mode)["reused"],4)
        self.assertEqual(vectors.rank(self.root,"PINE",self.embedder)["candidates"],[])
        response=vectors.rank(self.root,"PINE",self.embedder,precision=mode)
        self.assertEqual(response["backend"],"sqlite_vec_int8_source_verified_float_rerank")
        self.assertEqual(response["shortlist_size"],4)
        self.assertFalse(response["recall_complete"])
        self.assertFalse(response["uses_float_vector_sidecar"])
        self.assertEqual([h["cosine_distance"] for h in response["candidates"]],[0.,0.,1.,1.])
        self.assertTrue(knowledge_hybrid.search(self.root,"PINE",self.embedder,precision=mode)["literal_hits"])
        self.vault.withdraw("first")
        self.assertTrue(all(h["batch"]=="second" for h in vectors.rank(self.root,"PINE",self.embedder,precision=mode)["candidates"]))
        self.assertEqual(vectors.prune(self.root,precision=mode)["removed_sources"],1)
        with self.assertRaises(ValueError):
            vectors.rank(self.root,"PINE",self.embedder,precision="unknown")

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
