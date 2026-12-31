"""Optional owner-only semantic candidate ranking over live reviewed quotes.

Not exact search, verified facts, or a memory write/agent tool. No vector DB,
background model, automatic download, or persistent embedding cache.
"""
import argparse
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import math
import os
from pathlib import Path
import sqlite3
import sys

from . import file_memory, file_workflow
from .file_retrieval import query_text, require
from .vault_candidate import plain

MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION="faf4aa4225822f3bc6376869cb1164e8e3feedd0"
PINS={"fastembed":"0.10.0","onnxruntime":"1.32.0","numpy":"2.5.5","tokenizers":"0.23.3"}
DIM=384
MAX_TOKENS=128
TOP=3
ARTIFACTS={
    "config.json": (673,"c8ec081fdad2df991bf5abbf18418fec7a5cdaa421f60ffb060a30040b8c376f"),
    "model_optimized.onnx": (235052644,"634d0f66c29dc934c8fa72b8a4fe91dd4d420a22f1d82a241058d4316e659a99"),
    "ort_config.json": (1272,"99881c45e073696289224931dd48694398bc6bcd1fe7cb7018bca1e0cc00e1fc"),
    "special_tokens_map.json": (964,"8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835"),
    "tokenizer.json": (17083009,"fa685fc160bbdbab64058d4fc91b60e62d207e8dc60b9af5c002c5ab946ded00"),
    "tokenizer_config.json": (1416,"0666eebf692422757e1dddf3c9fb1ded73ba3dc726c5828671fc89e45bf3609f"),
}


def verified_artifacts(path):
    path=plain(Path(path).absolute())
    require(path.is_dir() and {f.name for f in path.iterdir()}==set(ARTIFACTS),
            "exact dedicated public model directory required")
    for name,(size,digest) in ARTIFACTS.items():
        file=plain(path/name)
        identity=file.stat()
        require(file.is_file() and identity.st_nlink==1 and identity.st_size==size,"artifact size or type")
        with file.open("rb") as stream:
            opened=os.fstat(stream.fileno())
            require(os.path.samestat(identity,opened),"artifact replaced")
            actual=hashlib.file_digest(stream,"sha256").hexdigest()
        after=plain(file).stat()
        require(os.path.samestat(after,identity) and after.st_nlink==1 and
                after.st_size==size and after.st_mtime_ns==identity.st_mtime_ns and
                after.st_ctime_ns==identity.st_ctime_ns and actual==digest,"artifact integrity")
    return path


class PublicEmbedding:
    """One CPU-only session in a separate optional process; explicit artifact pin."""
    def __init__(self,path):
        root=verified_artifacts(path)
        try:
            require(all(version(name)==wanted for name,wanted in PINS.items()),"unqualified embedding runtime")
        except PackageNotFoundError as exc:
            raise ValueError("optional pinned embedding runtime missing") from exc
        # Local-only public artifacts, no provider defaults or model discovery.
        os.environ["HF_HUB_OFFLINE"]="1"
        os.environ["TOKENIZERS_PARALLELISM"]="false"
        from fastembed import TextEmbedding
        from tokenizers import Tokenizer
        self.tokenizer=Tokenizer.from_file(str(root/"tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.model=TextEmbedding(MODEL,specific_model_path=str(root),local_files_only=True,
                                 providers=["CPUExecutionProvider"],threads=2,
                                 enable_cpu_mem_arena=False,max_batch_tokens=512)
        require(self.model.model.model.get_providers()==["CPUExecutionProvider"],"CPU provider required")

    def encode(self,texts):
        require(1<=len(texts)<=file_memory.MAX_SELECTED+1 and
                all(type(t) is str and 0<len(t)<=512 for t in texts),"embedding input budget")
        require(all(len(e.ids)<=MAX_TOKENS for e in self.tokenizer.encode_batch(texts)),
                "embedding token budget; no implicit truncation")
        return [vector.tolist() for vector in self.model.embed(texts,batch_size=4,parallel=None)]


def distances(vectors,count):
    """Validate finite 384-D vectors; stable cosine ranking, no threshold claims."""
    require(type(vectors) is list and len(vectors)==count+1,"embedding result count")
    normalized=[]
    for vector in vectors:
        require(type(vector) is list and len(vector)==DIM and
                all(type(x) in (int,float) and math.isfinite(x) for x in vector),"invalid embedding")
        length=math.hypot(*vector)
        require(math.isfinite(length) and length>0,"zero or invalid embedding")
        normalized.append([x/length for x in vector])
    query=normalized[0]
    return [max(-1.0,min(1.0,math.fsum(a*b for a,b in zip(query,v)))) for v in normalized[1:]]


def rank(root,selections,query,embedder):
    """Explicit host-only rank; selected sources are revalidated after computation."""
    query=query_text(query)
    with file_memory.checked_units(root,selections) as units:
        before=units
    vectors=embedder.encode([query]+[u["text"] for u in before])
    scores=distances(vectors,len(before))
    # No candidate returned from an outdated review, even after expensive inference.
    with file_memory.checked_units(root,selections) as current:
        require(current==before,"memory evidence changed during ranking")
        indexes=sorted(range(len(current)),key=lambda i:(-scores[i],i))[:TOP]
        return {"query":query,"candidates":[current[i]["record"]|{"cosine":round(scores[i],6)}
                                            for i in indexes],
                "selected_count":len(current),"backend":"local_cpu_semantic_candidates",
                "model_revision":REVISION if type(embedder) is PublicEmbedding else None,"authority":"none","claim_truth_verified":False,
                "automatic_application":False,"exact_match_claimed":False,
                "confidence_calibrated":False,"generated_answer":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--public-model-dir",type=Path,required=True)
    parser.add_argument("--select",action="append",required=True)
    parser.add_argument("--query",required=True)
    args=parser.parse_args()
    # Dedicated CLI process; no OS isolation claim. Do not attach to a running agent.
    file_workflow.block_parent_network()
    try:
        query_text(args.query)
        # Reject unavailable memory before loading any model.
        with file_memory.checked_units(args.root,args.select):
            pass
        embedder=PublicEmbedding(args.public_model_dir)
        result=rank(args.root,args.select,args.query,embedder)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,sqlite3.Error) as exc:
        print("Semantic lab rejected: "+type(exc).__name__,file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
