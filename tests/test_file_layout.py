import copy
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest

from cognitive_os import file_layout
from cognitive_os.vault_candidate import Vault


def make_pdf(path, duplicate=False, borderless=False, missing=False, rotation=0):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer=PdfWriter()
    page=writer.add_blank_page(width=612,height=792)
    font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),
                           NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    # Stream order deliberately right-to-left and bottom-first, not reading order.
    fields=[(330,720,"RIGHT lane"),(60,720,"LEFT lane"),(60,690,"LEFT detail"),(330,690,"RIGHT detail"),
            (235,540,"99"),(65,540,"ORCHID" if duplicate else "MAPLE"),
            (235,580,"41"),(65,580,"ORCHID"),(235,620,"amount"),(65,620,"item")]
    if missing:
        fields=[f for f in fields if f!=(235,540,"99")]
    if rotation:
        page.rotate(rotation)
    stream=DecodedStreamObject()
    commands=[] if borderless else [f"{x} 520 m {x} 640 l S" for x in (50,220,400)]+[f"50 {y} m 400 {y} l S" for y in (520,560,600,640)]
    commands += [f"BT /F1 12 Tf {x} {y} Td ({value}) Tj ET" for x,y,value in fields]
    stream.set_data("\n".join(commands).encode("ascii"))
    page[NameObject("/Contents")]=writer._add_object(stream)
    with path.open("wb") as out:
        writer.write(out)
    writer.close()


@unittest.skipUnless(find_spec("pdfplumber") and find_spec("pypdf"),"optional layout dependencies")
class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"source"
        self.source.mkdir()
        make_pdf(self.source/"layout.pdf")
        make_pdf(self.source/"duplicate.pdf",True)
        make_pdf(self.source/"borderless.pdf",borderless=True)
        make_pdf(self.source/"missing.pdf",borderless=True,missing=True)
        for rotation in (90,180,270):
            make_pdf(self.source/f"rotated{rotation}.pdf",rotation=rotation)
        self.vault=Vault(self.root/"vault")
        self.addCleanup(self.vault.close)
        self.vault.ingest("batch","owner",self.source)
        self.entries={e["path"]:e["occurrence"] for e in self.vault.manifest("batch")[0]["entries"]}

    def receipt(self,name="layout.pdf"):
        return file_layout.read(self.vault.root,"owner","batch",self.entries[name],1)

    def test_actual_geometry_and_lookup(self):
        got=self.receipt()
        self.assertEqual(len(got["tables"]),1)
        words={w["text"]:w["bbox"] for w in got["words"]}
        self.assertLess(words["LEFT"][0],words["RIGHT"][0])
        result=file_layout.lookup(got,1,"item","ORCHID","amount")
        self.assertEqual((result["status"],result["value"],result["row"],result["column"]),("found","41",2,2))
        self.assertEqual(result["source_sha256"],got["source_sha256"])
        self.assertFalse(result["claim_truth_verified"])

    def test_ambiguous_grid_and_duplicate(self):
        receipt=self.receipt("duplicate.pdf")
        self.assertEqual(file_layout.lookup(receipt,1,"item","ORCHID","amount")["status"],"ambiguous")
        modified=copy.deepcopy(receipt)
        modified["tables"][0]["rows"][1][1]=None
        self.assertEqual(file_layout.lookup(modified,1,"item","ORCHID","amount")["status"],"ambiguous_grid")
        self.assertEqual(file_layout.lookup(receipt,1,"item","ORCHID","BAD")["status"],"ambiguous_heading")

    def test_withdrawal_and_page_limits(self):
        with self.assertRaises(ValueError):
            file_layout.read(self.vault.root,"other","batch",self.entries["layout.pdf"],1)
        with self.assertRaises(ValueError):
            file_layout.read(self.vault.root,"owner","batch",self.entries["layout.pdf"],2)
        self.vault.withdraw("batch")
        with self.assertRaises(ValueError):
            self.receipt()

    def test_actual_crop_text_edge_inference(self):
        # Crop excludes unrelated two-column text above the three-row table.
        r=file_layout.read_borderless(self.vault.root,"owner","batch",self.entries["borderless.pdf"],1,[50,150,400,275])
        self.assertEqual(r["candidate_status"],"candidate")
        self.assertEqual(file_layout.lookup_borderless(r,"item","ORCHID","amount")["value"],"41")
        self.assertFalse(r["layout_verified"])
        self.assertGreaterEqual(r["omitted_geometric_spacers"],1)
        r=file_layout.read_borderless(self.vault.root,"owner","batch",self.entries["missing.pdf"],1,[50,150,400,275])
        self.assertNotEqual(r["candidate_status"],"candidate")
        with self.assertRaises(ValueError):
            file_layout.read_borderless(self.vault.root,"owner","batch",self.entries["borderless.pdf"],1,[70,150,400,275])

    def test_actual_rotated_ruled_geometry(self):
        upright=self.receipt("layout.pdf")
        expected=file_layout.lookup(upright,1,"item","ORCHID","amount")["bbox"]
        for rotation in (90,180,270):
            name=f"rotated{rotation}.pdf"
            raw=self.receipt(name)
            r=file_layout.read_upright(self.vault.root,"owner","batch",self.entries[name],1)
            self.assertEqual(r["rotation"],rotation)
            self.assertEqual(r["display_bounds"],raw["bounds"])
            result=file_layout.lookup_upright(r,1,"item","ORCHID","amount")
            self.assertEqual(result["value"],"41")
            self.assertEqual(result["bbox"],expected)
            mapped=result["display_bbox"]
            raw_boxes=[c["bbox"] for t in raw["tables"] for row in t["rows"] for c in row if c]
            self.assertTrue(any(all(abs(a-b)<0.01 for a,b in zip(mapped,box)) for box in raw_boxes))
            self.assertFalse(result["claim_truth_verified"])

    def test_invalid_pdf(self):
        with self.assertRaises(ValueError):
            file_layout.worker_extract(b"not a PDF",1)


if __name__=="__main__":
    unittest.main()
