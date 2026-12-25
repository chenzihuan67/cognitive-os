"""Synthetic real PDF geometry, independent text layer and explicit abstention."""
import json
from pathlib import Path
import tempfile
from contextlib import closing
from time import monotonic

from cognitive_os import file_layout,merged_layout
from cognitive_os.vault_candidate import Vault,hashfile

def make_pdf(path,*,merged_value=False,merged_key=False,duplicate_heading=False,rotation=0):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject,DictionaryObject,NameObject
    writer=PdfWriter()
    page=writer.add_blank_page(width=612,height=792)
    font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),
                           NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    commands=[f"{x} 520 m {x} 680 l S" for x in (50,180,380)]
    commands+=["280 520 m 280 560 l S","280 600 m 280 640 l S"] if merged_value else ["280 520 m 280 640 l S"]
    commands += [f"50 {y} m 380 {y} l S" for y in (520,600,680)]
    commands += ["180 640 m 380 640 l S"]
    commands += ["180 560 m 380 560 l S"] if merged_key else ["50 560 m 380 560 l S"]
    fields=[(195,540,"99"),(65,540,"MAPLE"),(295,540,"9"),
            (195,580,"41"),(65,580,"ORCHID"),(295,580,"5"),
            (195,620,"amount"),(295,620,"amount" if duplicate_heading else "tax"),
            (65,650,"item"),(195,660,"2025")]
    if merged_value: fields=[f for f in fields if f!=(295,580,"5")]
    if merged_key: fields=[f for f in fields if f!=(65,540,"MAPLE")]
    commands += [f"BT /F1 12 Tf {x} {y} Td ({value}) Tj ET" for x,y,value in fields]
    stream=DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("ascii"))
    page[NameObject("/Contents")]=writer._add_object(stream)
    if rotation: page.rotate(rotation)
    with path.open("wb") as out: writer.write(out)
    writer.close()


def make_cid_pdf(path):
    # Public synthetic PDF text-layer fixture with explicit ToUnicode mapping
    # and no embedded proprietary font. Not a raster/font-rendering benchmark.
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject,DictionaryObject,NameObject,NumberObject,ArrayObject,TextStringObject
    writer=PdfWriter()
    page=writer.add_blank_page(width=612,height=792)
    n=NameObject
    fields=[(195,540,"99"),(65,540,"楓"),(295,540,"9"),(195,580,"41"),(65,580,"蘭花"),(295,580,"5"),
            (195,620,"金额"),(295,620,"税额"),(65,650,"品目"),(195,660,"年度")]
    chars=sorted(set("".join(v for _,_,v in fields)))
    cmap=DecodedStreamObject()
    cmap.set_data(("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                   "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
                   "/CMapName /SyntheticUCS def\n/CMapType 2 def\n1 begincodespacerange\n"
                   "<0000> <FFFF>\nendcodespacerange\n"+str(len(chars))+" beginbfchar\n"+
                   "\n".join(f"<{ord(c):04X}> <{ord(c):04X}>" for c in chars)+
                   "\nendbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend").encode("ascii"))
    cid=DictionaryObject({n("/Type"):n("/Font"),n("/Subtype"):n("/CIDFontType2"),n("/BaseFont"):n("/SyntheticCID"),
                          n("/CIDSystemInfo"):DictionaryObject({n("/Registry"):TextStringObject("Adobe"),
                              n("/Ordering"):TextStringObject("Identity"),n("/Supplement"):NumberObject(0)}),
                          n("/DW"):NumberObject(1000)})
    font=DictionaryObject({n("/Type"):n("/Font"),n("/Subtype"):n("/Type0"),n("/BaseFont"):n("/SyntheticCID"),
                           n("/Encoding"):n("/Identity-H"),n("/DescendantFonts"):ArrayObject([writer._add_object(cid)]),
                           n("/ToUnicode"):writer._add_object(cmap)})
    page[n("/Resources")]=DictionaryObject({n("/Font"):DictionaryObject({n("/F1"):writer._add_object(font)})})
    commands=[f"{x} 520 m {x} 680 l S" for x in (50,180,380)]+["280 520 m 280 640 l S"]+[
        f"50 {y} m 380 {y} l S" for y in (520,560,600,680)]+["180 640 m 380 640 l S"]
    commands += [f'BT /F1 12 Tf {x} {y} Td <{v.encode("utf-16-be").hex()}> Tj ET' for x,y,v in fields]
    stream=DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("ascii"))
    page[n("/Contents")]=writer._add_object(stream)
    with path.open("wb") as out:
        writer.write(out)
    writer.close()


def run():
    started=monotonic()
    with tempfile.TemporaryDirectory(prefix="public-merged-pdf-") as directory:
        root=Path(directory)
        source=root/"source"
        source.mkdir()
        for label,options in (("normal",{}),("merged_value",{"merged_value":True}),("merged_key",{"merged_key":True}),
                              ("duplicate",{"duplicate_heading":True}),("rotated",{"rotation":90})):
            make_pdf(source/(label+".pdf"),**options)
        make_cid_pdf(source/"multilingual.pdf")
        with closing(Vault(root/"vault")) as vault:
            vault.ingest("batch","owner",source)
            entries={e["path"]:e["occurrence"] for e in vault.manifest("batch")[0]["entries"]}
            baseline=hashfile(vault.root/"vault.db")
            def lookup(label,key_path,key,value_path):
                return merged_layout.lookup_verified(vault.root,"owner","batch",entries[label+".pdf"],1,1,2,key_path,key,value_path)
            verified=[]
            for label,k,value_path,expected in (
                ("normal","ORCHID",["2025","amount"],"41"),("normal","MAPLE",["2025","tax"],"9"),
                ("multilingual","蘭花",["年度","金额"],"41")):
                a=lookup(label,["品目"] if label=="multilingual" else ["item"],k,value_path)
                assert a["status"]=="found" and a.get("value")==expected and a["independent_text_agrees"],(label,k,a["status"],a.get("value"))
                verified.append({"fixture":label,"key":k,"expected":expected,"actual":a["value"],
                                 "verified_regions":a["independent_regions"],"bbox":a["bbox"]})
            # This unembedded CID font may yield no PDFium text for one glyph
            # on a platform. Never infer the missing character from PDFMiner.
            single=lookup("multilingual",["品目"],"楓",["年度","税额"])
            if single["status"]=="found":
                assert single["value"]=="9" and single["independent_text_agrees"]
            else:
                assert single["status"]=="independent_text_disagreement" and "value" not in single
            rejected={}
            for label,expected in (("merged_value","ambiguous_merged_value"),("merged_key","ambiguous_merged_key"),("duplicate","ambiguous_heading")):
                a=lookup(label,["item"],"ORCHID",["2025","amount"])
                assert a["status"]==expected and "value" not in a
                rejected[label]=expected
            receipt=merged_layout.read(vault.root,"owner","batch",entries["rotated.pdf"],1,1,upright=True)
            rotated=merged_layout.lookup(receipt,2,["item"],"ORCHID",["2025","amount"])
            assert rotated["value"]=="41" and "display_bbox" in rotated
            assert hashfile(vault.root/"vault.db")==baseline
            vault.withdraw("batch")
            try:
                lookup("normal",["item"],"ORCHID",["2025","amount"])
            except ValueError:
                blocked=True
            else:
                raise AssertionError("withdrawn source exposed")
        return {"schema":"merged-layout-public:1","actual_synthetic_pdfs":6,"independent_verified":verified,
                "independent_engine":"pypdfium2 5.15.2","geometry_engine":"pdfplumber 0.11.11",
                "rejected":rejected,"multilingual_single_glyph_status":single["status"],"rotated_geometry_only":True,"rotated_value":rotated["value"],
                "withdrawal_blocked":blocked,"vault_unchanged_before_withdrawal":True,
                "independent_structure_verified":False,"ocr_verified":False,"claim_truth_verified":False,
                "elapsed_seconds":round(monotonic()-started,3)}

if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,sort_keys=True))
