from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_cli,knowledge_index as index
from cognitive_os.vault_candidate import Vault,hashfile
from cognitive_os.file_retrieval import FileRetrieval


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"butler-files-lab-index"
        file_cli.create(self.root)
        index.initialize(self.root)
        self.vault=Vault(self.root/"vault")
        self.addCleanup(self.vault.close)

    def source(self,batch,text,scope="owner"):
        path=Path(self.tmp.name)/(batch+".txt")
        path.write_text(text,encoding="utf8")
        self.vault.ingest(batch,scope,path)
        return self.vault.manifest(batch)[0]["entries"][0]["occurrence"]

    def test_persistent_index_exact_and_idempotent(self):
        occ=self.source("alpha",'ORCHID 41\n日本語 は月曜日\nLiteral OR "quoted" * NOT\n')
        before=hashfile(self.root/"vault"/"vault.db")
        self.assertTrue(index.add(self.root,"alpha",occ)["added"])
        with patch.object(index,"worker_extract",side_effect=AssertionError("reparse on add")):
            self.assertFalse(index.add(self.root,"alpha",occ)["added"])
        self.assertEqual(index.stats(self.root)["units"],3)
        with closing(FileRetrieval(self.root/"vault","owner",[("alpha",occ)])) as direct:
            for q in ("ORCHID","月曜日","月","OR \"quoted\"","orchid"):
                a=index.search(self.root,q)["hits"]
                b=direct.search(q)["hits"]
                self.assertEqual([(h["location"],h["excerpt"]) for h in a],[(h["location"],h["excerpt"]) for h in b])
        self.assertEqual(hashfile(self.root/"vault"/"vault.db"),before)
        self.assertTrue(index.integrity(self.root)["integrity_check"])
        self.assertFalse(index.search(self.root,"missing")["complete"])

    def test_withdrawn_and_foreign_deny(self):
        occ=self.source("alpha","common ALPHA")
        other=self.source("unselected","common CANARY")
        foreign=self.source("foreign","common FOREIGN","another")
        self.assertTrue(index.add(self.root,"alpha",occ)["added"])
        with self.assertRaises(ValueError):
            index.add(self.root,"foreign",foreign)
        self.assertEqual([h["batch"] for h in index.search(self.root,"common")["hits"]],["alpha"])
        self.vault.withdraw("alpha")
        self.assertEqual(index.search(self.root,"common")["hits"],[])
        self.assertEqual(index.prune(self.root)["removed_sources"],1)
        self.assertEqual(index.stats(self.root)["units"],0)
        self.assertTrue(index.add(self.root,"unselected",other)["added"])
        self.assertEqual(index.search(self.root,"common")["hits"][0]["batch"],"unselected")

    def test_withdrawn_candidates_cannot_starve_live_hit(self):
        occ=self.source("old","common\n"*70)
        index.add(self.root,"old",occ)
        live=self.source("live","common LAST")
        index.add(self.root,"live",live)
        self.vault.withdraw("old")
        hits=index.search(self.root,"common")["hits"]
        self.assertEqual([h["batch"] for h in hits],["live"])

    def test_corrupted_derived_text_refused(self):
        occ=self.source("alpha","ORCHID 41")
        index.add(self.root,"alpha",occ)
        with closing(sqlite3.connect(self.root/index.DB_NAME)) as db,db:
            db.execute("UPDATE parts SET text='ORCHID 999'")
        with self.assertRaisesRegex(ValueError,"source evidence mismatch"):
            index.search(self.root,"ORCHID")

    def test_explicit_batch_atomic_and_reused(self):
        a=self.source("a","alpha")
        b=self.source("b","beta")
        foreign=self.source("foreign","secret","another")
        with self.assertRaises(ValueError):
            index.add_many(self.root,[("a",a),("foreign",foreign)])
        self.assertEqual(index.stats(self.root)["sources"],0)
        self.assertTrue(all(r["added"] for r in index.add_many(self.root,[("a",a),("b",b)])))
        self.assertTrue(all(not r["added"] for r in index.add_many(self.root,[("a",a),("b",b)])))
        self.assertEqual(index.stats(self.root)["units"],2)
        with self.assertRaises(ValueError):
            index.add_many(self.root,[("a",a),("a",a)])
        with patch.object(index,"MAX_UNITS",2):
            c=self.source("c","gamma")
            with self.assertRaises(ValueError):
                index.add_many(self.root,[("a",a),("c",c)])
        self.assertEqual(index.search(self.root,"gamma")["hits"],[])
        self.assertEqual(index.stats(self.root)["sources"],2)

    def test_atomic_rollback_and_capacity(self):
        occ=self.source("alpha","one\ntwo")
        with patch.object(index,"MAX_UNITS",1):
            with self.assertRaises(ValueError):
                index.add(self.root,"alpha",occ)
        self.assertEqual(index.stats(self.root)["sources"],0)
        # A failure while binding the second unit must roll back source, units and FTS.
        original=index.digest
        def broken(value):
            if value["text"]=="two":
                raise RuntimeError("synthetic interruption")
            return original(value)
        with patch.object(index,"digest",side_effect=broken):
            with self.assertRaises(RuntimeError):
                index.add(self.root,"alpha",occ)
        self.assertEqual(index.stats(self.root)["units"],0)
        self.assertEqual(index.search(self.root,"one")["hits"],[])
        self.assertTrue(index.add(self.root,"alpha",occ)["added"])


if __name__=="__main__":
    unittest.main()
