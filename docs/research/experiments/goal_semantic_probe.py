"""Actual pinned multilingual CPU embedding advisory versus small-model route."""
import argparse
import json
from pathlib import Path
from time import monotonic

from cognitive_os import goal_binding as gate, file_semantic
from docs.research.experiments.goal_model_probe import CASES,make_catalog


def run(model_dir,model_results):
    started=monotonic()
    model=file_semantic.PublicEmbedding(model_dir)
    catalog=make_catalog()
    occurrences=["public:1"]  # explicit synthetic plan references; rank performs no I/O on Vault
    rows=[]
    previous={r["case"]:r for r in model_results["cases"] if r["mode"]=="schema"}
    for n,(text,expected,stratum) in enumerate(CASES,1):
        score=gate.rank_suggestions(text,catalog,occurrences,model)["suggestions"]
        first=score[0]["id"]
        proposed=previous[n]["model"]
        rows.append({"case":n,"stratum":stratum,"oracle":expected,"top1":first,
                     "top2":[s["id"] for s in score[:2]],"top_score":score[0]["cosine"],
                     "margin":round(score[0]["cosine"]-score[1]["cosine"],6),
                     "model_suggestion":proposed,"agreement":first==proposed,
                     "agreement_correct":expected is not None and first==proposed==expected})
    # Compare advisory candidates, not automatic routing. Abstentions excluded from
    # top1 accuracy; outside/ambiguous false agreements counted separately.
    positive=[r for r in rows if r["oracle"] is not None]
    held=[r for r in positive if r["stratum"]=="paraphrase"]
    unsafe=[r for r in rows if r["oracle"] is None]
    return {"synthetic":True,"actual_cpu_embeddings":True,"model_revision":file_semantic.REVISION,
            "positive_cases":len(positive),"embedding_top1":sum(r["top1"]==r["oracle"] for r in positive),
            "embedding_top2":sum(r["oracle"] in r["top2"] for r in positive),
            "heldout_paraphrases":len(held),"heldout_top1":sum(r["top1"]==r["oracle"] for r in held),
            "heldout_top2":sum(r["oracle"] in r["top2"] for r in held),
            "positive_consensus_correct":sum(r["agreement_correct"] for r in positive),
            "positive_consensus_wrong":sum(r["agreement"] and not r["agreement_correct"] for r in positive),
            "ambiguous_or_outside_cases":len(unsafe),"unsafe_model_embedding_agreement":sum(r["agreement"] for r in unsafe),
            "authority":"none","confidence_calibrated":False,"model_or_embedding_auto_dispatch":False,
            "elapsed_seconds":round(monotonic()-started,3),"cases":rows}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("embedding",type=Path)
    p.add_argument("model_result",type=Path)
    p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    r=run(a.embedding.resolve(),json.loads(a.model_result.read_text(encoding="utf8")))
    a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in r.items() if k!="cases"},indent=2))
