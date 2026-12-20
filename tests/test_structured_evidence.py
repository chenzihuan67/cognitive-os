from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from cognitive_os.butler.structured_evidence import inspect_tables,decide,decode_choice
from cognitive_os.file_retrieval import FileRetrieval
from cognitive_os.vault_candidate import Vault


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"source"
        self.source.mkdir()
        (self.source/"a.csv").write_text("item,amount\nORCHID,41\nMAPLE,99\nFORMULA,=1+2\n",encoding="utf8")
        (self.source/"b.csv").write_text("item,amount\nORCHID,42\n",encoding="utf8")
        (self.source/"c.csv").write_text("item,amount\nORCHID,41\nORCHID,41\n",encoding="utf8")
        self.vault=Vault(self.root/"vault")
        self.addCleanup(self.vault.close)
        self.vault.ingest("batch","owner",self.source)
        entries={e["path"]:e["occurrence"] for e in self.vault.manifest("batch")[0]["entries"]}
        self.retrieval=FileRetrieval(self.vault.root,"owner",[("batch",entries[n]) for n in ("a.csv","b.csv","c.csv")])
        self.addCleanup(self.retrieval.close)

    def report(self,aliases,key="ORCHID"):
        return inspect_tables(self.retrieval,[{"file":a,"sheet":None} for a in aliases],"item",key,"amount")

    def test_actual_wrong_adjacent_literal_rejected(self):
        evidence=self.report(["f1"])
        self.assertEqual(evidence["value"],"41")
        result=decide(evidence,["99","41"],'{"choice":"A"}')
        self.assertFalse(result["model_accepted"])
        self.assertEqual(result["value"],"41")
        self.assertTrue(decide(evidence,["99","41"],'{"choice":"B"}')["model_accepted"])
        self.assertFalse(result["claim_truth_verified"])

    def test_conflict_missing_and_duplicate(self):
        for evidence,status in [(self.report(["f1","f2"]),"conflict"),(self.report(["f1"],"NOPE"),"not_found"),
                                (self.report(["f1","f3"]),"ambiguous")]:
            self.assertEqual(evidence["status"],status)
            self.assertNotIn("value",decide(evidence,["41","42"],'{"choice":"A"}'))
            self.assertTrue(decide(evidence,["41","42"],'{"choice":"X"}')["model_accepted"])
            self.assertFalse(decide(evidence,["41","42"],'{"choice":"A"}')["model_accepted"])

    def test_invalid_json_formula_and_binding(self):
        for output in ('{"choice":"A","choice":"B"}','{"choice":"A","extra":1}','{"choice":7}',
                       '{"choice":"B"}','X','{"choice":"A"} trailing'):
            self.assertIsNone(decode_choice(output,["41"]))
        evidence=self.report(["f1"],"FORMULA")
        result=decide(evidence,["3","=1+2"],'{"choice":"A"}')
        self.assertEqual(result["value"],"=1+2")
        self.assertFalse(result["formula_evaluated"])
        evidence["value"]="fake"
        with self.assertRaisesRegex(ValueError,"binding"):
            decide(evidence,["fake"],'{"choice":"A"}')

    def test_revocation(self):
        self.vault.withdraw("batch")
        with self.assertRaises(ValueError):
            self.report(["f1"])


if __name__=="__main__":
    unittest.main()
