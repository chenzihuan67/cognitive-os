"""One actual synthetic Vault across public OCR, layout, retrieval, embedding, model gate and agent."""
import argparse
from contextlib import closing
import json
from pathlib import Path
from runpy import run_path
import tempfile

from docs.research.experiments.local_model_probe import server
from docs.research.experiments.structured_model_probe import request
from cognitive_os import (file_cli,file_semantic,knowledge_index,knowledge_vector,knowledge_hybrid,
                          file_layout,scanned_layout,research_agent)
from cognitive_os.butler.structured_evidence import inspect_tables,decide
from cognitive_os.file_retrieval import FileRetrieval
from cognitive_os.vault_candidate import Vault,hashfile


def run(url,model_dir,data):
    from PIL import Image,ImageDraw,ImageFont
    embedder=file_semantic.PublicEmbedding(model_dir)
    with tempfile.TemporaryDirectory(prefix="public-combined-") as tmp:
        root=Path(tmp)/"butler-files-lab-combined"
        file_cli.create(root)
        knowledge_index.initialize(root)
        knowledge_vector.initialize(root)
        research_agent.initialize(root)
        source=Path(tmp)/"source"
        source.mkdir()
        (source/"notes.txt").write_text("Project ORCHID inventory document.\nMAPLE is a second item.\n",encoding="utf8")
        (source/"ledger.csv").write_text("item,amount\nORCHID,41\nMAPLE,99\n",encoding="utf8")
        (source/"conflict.csv").write_text("item,amount\nORCHID,42\n",encoding="utf8")
        # Exact checked-in synthetic fixture, not another PDF generation library.
        make_pdf=run_path(str(Path(__file__).resolve().parents[3]/"tests"/"test_file_layout.py"))["make_pdf"]
        make_pdf(source/"layout.pdf")
        image=Image.new("RGB",(800,600),"white")
        draw=ImageDraw.Draw(image)
        font=ImageFont.load_default(size=44)
        columns,rows=[20,400,780],[20,200,380,580]
        for i,row in enumerate([["ITEM","AMOUNT"],["ORCHID","41"],["MAPLE","99"]]):
            for j,value in enumerate(row):
                draw.text((columns[j]+50,rows[i]+50),value,font=font,fill="black")
        image.save(source/"scan.pdf",resolution=144)
        with closing(Vault(root/"vault")) as vault:
            vault.ingest("batch","owner",source)
            occurrences={e["path"]:e["occurrence"] for e in vault.manifest("batch")[0]["entries"] if e["kind"]=="file"}
            before=hashfile(root/"vault"/"vault.db")
            for name in ("notes.txt","ledger.csv","layout.pdf"):
                assert knowledge_index.add(root,"batch",occurrences[name])["added"]
            assert knowledge_vector.add(root,"batch",occurrences["notes.txt"],[0,1],embedder)["added"]==2
            assert knowledge_vector.add(root,"batch",occurrences["ledger.csv"],[1,2],embedder)["added"]==2
            hybrid=knowledge_hybrid.search(root,"ORCHID",embedder)
            assert hybrid["literal_hits"] and any(c["also_literal_candidate"] for c in hybrid["semantic_candidates"])
            assert all(h["occurrence"]!=occurrences["conflict.csv"] for h in hybrid["literal_hits"]+hybrid["semantic_candidates"])
            plan=research_agent.create(root,[["ORCHID"],["MAPLE"],["NO-SUCH-SYNTHETIC-KEY"]],3,policy="fair")
            args=(root,plan["id"],plan["plan_sha256"])
            progress=research_agent.advance(*args)
            assert progress["phase"]=="awaiting_owner" and progress["states"]==["candidate_found","candidate_found","unresolved"]
            assert research_agent.decide(*args,progress["review_binding"],"reviewed")["phase"]=="reviewed"
            selected=[("batch",occurrences[name]) for name in ("ledger.csv","conflict.csv")]
            with closing(FileRetrieval(vault.root,"owner",selected)) as retrieval:
                exact=inspect_tables(retrieval,[{"file":"f1","sheet":None}],"item","ORCHID","amount")
                output,tokens=request(url,"What is ORCHID's amount? Data: ORCHID,41; MAPLE,99. Choices: A=99 B=41 X=abstain.",["99","41"],True)
                checked=decide(exact,["99","41"],output)
                assert checked["value"]=="41" and not checked["claim_truth_verified"]
                conflict=inspect_tables(retrieval,[{"file":"f1","sheet":None},{"file":"f2","sheet":None}],"item","ORCHID","amount")
                assert conflict["status"]=="conflict" and "value" not in decide(conflict,["41","42"],'{"choice":"A"}')
                geom=file_layout.read(vault.root,"owner","batch",occurrences["layout.pdf"],1)
                candidate=file_layout.lookup(geom,1,"item","ORCHID","amount")
                assert candidate["value"]=="41" and not candidate["layout_verified"]
                scan=scanned_layout.read(vault.root,"owner","batch",occurrences["scan.pdf"],"eng",data,
                                         columns,rows,page=1,recheck=True,numeric_cells=[(2,2),(3,2)])
                assert scan["cells"][1][1]["second_pass_candidate"]=="41" and not scan["transcription_verified"]
                assert hashfile(root/"vault"/"vault.db")==before
                vault.withdraw("batch")
                assert not knowledge_index.search(root,"ORCHID")["hits"]
                assert not knowledge_vector.rank(root,"ORCHID",embedder)["candidates"]
                denied=0
                for f in (lambda:research_agent.evidence(*args),
                          lambda:inspect_tables(retrieval,[{"file":"f1","sheet":None}],"item","ORCHID","amount"),
                          lambda:file_layout.read(vault.root,"owner","batch",occurrences["layout.pdf"],1),
                          lambda:scanned_layout.read(vault.root,"owner","batch",occurrences["scan.pdf"],"eng",data,columns,rows,page=1)):
                    try:
                        f()
                    except ValueError:
                        denied+=1
                assert denied==4
                return {"synthetic":True,"shared_vault":True,"actual_cpu_embedding":True,"actual_cpu_model_tokens":tokens,
                        "actual_native_scan":True,"actual_pdf_geometry":True,"actual_langgraph":True,
                        "literal_semantic_join":True,"model_choice_accepted":checked["model_accepted"],
                        "exact_table_literal_correct":True,"conflicting_table_abstention":True,"scan_candidate_status":scan["status"],
                        "unselected_source_filtered":True,"source_unchanged_before_withdrawal":True,
                        "withdrawal_blocked_lanes":6,"authority":"none","production_default":False}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("archive","weights","embedding","tessdata"):
        p.add_argument(name,type=lambda x:Path(x).resolve())
    a=p.parse_args()
    with server(a.archive,a.weights) as url:
        result=run(url,a.embedding,a.tessdata)
    print(json.dumps(result,indent=2))
