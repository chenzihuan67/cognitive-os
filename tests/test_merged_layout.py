from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
import copy
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_layout,merged_layout
from cognitive_os.vault_candidate import Vault


from docs.research.experiments.merged_layout_probe import make_pdf,make_cid_pdf


@unittest.skipUnless(find_spec("pdfplumber") and find_spec("pypdf"),"optional PDF geometry")
class MergedLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        source=base/"source"
        source.mkdir()
        for label,options in (("normal",{}),("value",{"merged_value":True}),("key",{"merged_key":True}),
                              ("duplicate",{"duplicate_heading":True}),("rotate",{"rotation":90})):
            make_pdf(source/(label+".pdf"),**options)
        make_cid_pdf(source/"multilingual.pdf")
        self.vault=Vault(base/"vault")
        self.addCleanup(self.vault.close)
        self.vault.ingest("batch","owner",source)
        self.entries={e["path"]:e["occurrence"] for e in self.vault.manifest("batch")[0]["entries"]}

    def get(self,label,upright=False):
        return merged_layout.read(self.vault.root,"owner","batch",self.entries[label+".pdf"],1,1,upright=upright)

    def test_actual_merged_headers_and_rotated_lookup(self):
        receipt=self.get("normal")
        self.assertEqual(receipt["merged_candidate"]["status"],"candidate")
        self.assertEqual(receipt["merged_candidate"]["merged_cells"],2)
        self.assertEqual(file_layout.lookup(receipt,1,"item","ORCHID","amount")["status"],"ambiguous_grid")
        result=merged_layout.lookup(receipt,2,["item"],"ORCHID",["2025","amount"])
        self.assertEqual((result["status"],result["value"]),("found","41"))
        self.assertEqual(merged_layout.lookup(receipt,2,["item"],"MAPLE",["2025","tax"])["value"],"9")
        rotated=merged_layout.lookup(self.get("rotate",True),2,["item"],"ORCHID",["2025","amount"])
        self.assertEqual(rotated["value"],"41")
        self.assertEqual(rotated["bbox"],result["bbox"])
        self.assertIn("display_bbox",rotated)

    def test_true_merged_body_and_duplicate_heading_abstain(self):
        for label,expected in (("value","ambiguous_merged_value"),("key","ambiguous_merged_key"),("duplicate","ambiguous_heading")):
            with self.subTest(label=label):
                receipt=self.get(label)
                self.assertEqual(receipt["merged_candidate"]["status"],"candidate")
                self.assertEqual(merged_layout.lookup(receipt,2,["item"],"ORCHID",["2025","amount"])["status"],expected)

    def test_actual_independent_pdfium_regions_and_fail_closed(self):
        args=(self.vault.root,"owner","batch",self.entries["normal.pdf"],1,1,2,["item"],"ORCHID",["2025","amount"])
        result=merged_layout.lookup_verified(*args)
        self.assertEqual((result["status"],result.get("value")),("found","41"))
        self.assertTrue(result["independent_text_agrees"])
        self.assertEqual(result["independent_regions"],5)
        self.assertFalse(result["independent_structure_verified"])
        self.assertFalse(result["ocr_verified"])
        with patch.object(file_layout,"worker_cell_text",return_value=["wrong"]*5):
            rejected=merged_layout.lookup_verified(*args)
        self.assertEqual(rejected["status"],"independent_text_disagreement")
        self.assertNotIn("value",rejected)
        self.vault.withdraw("batch")
        with self.assertRaises(ValueError): merged_layout.lookup_verified(*args)

    def test_actual_mixed_japanese_chinese_cid_text_layer(self):
        result=merged_layout.lookup_verified(self.vault.root,"owner","batch",self.entries["multilingual.pdf"],1,1,2,
                                             ["品目"],"蘭花",["年度","金额"])
        self.assertEqual((result["status"],result.get("value")),("found","41"))
        self.assertTrue(result["independent_text_agrees"])
        single=merged_layout.lookup_verified(self.vault.root,"owner","batch",self.entries["multilingual.pdf"],1,1,2,
                                             ["品目"],"楓",["年度","税额"])
        if single["status"]=="found":
            self.assertEqual(single["value"],"9")
            self.assertTrue(single["independent_text_agrees"])
        else:
            self.assertEqual(single["status"],"independent_text_disagreement")
            self.assertNotIn("value",single)

    def test_hole_and_cross_boundary_word_abstain(self):
        receipt=self.get("normal")
        hole=copy.deepcopy(receipt)
        hole["tables"][0]["rows"][-1][-1]=None
        self.assertEqual(merged_layout.lookup(hole,2,["item"],"ORCHID",["2025","amount"])["status"],"ambiguous_grid")
        crossed=copy.deepcopy(receipt)
        crossed["words"].append({"text":"bad","bbox":[175,112,185,125]})
        self.assertEqual(merged_layout.lookup(crossed,2,["item"],"ORCHID",["2025","amount"])["status"],"ambiguous_word_assignment")

try:
    HAS_GRAPH=find_spec("langgraph.checkpoint.sqlite") is not None
except ModuleNotFoundError:
    HAS_GRAPH=False


@unittest.skipUnless(HAS_GRAPH and find_spec("pdfplumber") and find_spec("pypdf"),"optional real LangGraph/PDF dependencies")
class MergedDagTest(unittest.TestCase):
    def test_actual_merged_pdf_csv_comparison_owner_gate(self):
        from cognitive_os import file_cli,knowledge_index as lex,task_agent as task
        from cognitive_os.vault_candidate import hashfile
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)/"butler-files-lab-merged-dag"
            file_cli.create(root)
            lex.initialize(root)
            make_pdf(root/"inbox"/"a.pdf")
            (root/"inbox"/"b.csv").write_text("item,amount\nORCHID,41\n",encoding="utf8")
            occ=[]
            with closing(Vault(root/"vault")) as vault:
                for batch,name in (("a","a.pdf"),("b","b.csv")):
                    vault.ingest(batch,"owner",root/"inbox"/name)
                    o=vault.manifest(batch)[0]["entries"][0]["occurrence"]
                    lex.add(root,batch,o);occ.append(o)
            task.initialize(root)
            baseline=hashfile(root/"vault"/"vault.db")
            nodes=[{"id":"a","kind":"pdf_merged","depends":[],"args":{"file":"f1","page":1,"table":1,
                "header_rows":2,"key_path":["item"],"key":"ORCHID","value_path":["2025","amount"]}},
                {"id":"b","kind":"table","depends":[],"args":{"tables":[{"file":"f2","sheet":None}],
                    "key_column":"item","key":"ORCHID","value_column":"amount"}},
                {"id":"c","kind":"compare","depends":["a","b"],"args":{"left":"a","right":"b"}}]
            p=task.create(root,occ,nodes)
            args=(root,p["id"],p["plan_sha256"])
            self.assertEqual(task.advance(*args)["phase"],"ready")
            result=task.preview(*args)
            self.assertTrue(result["evidence"][0]["receipt"]["independent_text_agrees"])
            self.assertTrue(result["evidence"][-1]["equal"])
            self.assertTrue(result["manifest"]["publishable"])
            with self.assertRaises(ValueError): task.publish(*args)
            task.approve(*args,result["approval_binding"])
            self.assertTrue(task.publish(*args)["changed"])
            self.assertEqual(task.withdraw(*args)["phase"],"revoked")
            self.assertEqual(hashfile(root/"vault"/"vault.db"),baseline)
