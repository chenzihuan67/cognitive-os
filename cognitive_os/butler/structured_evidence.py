"""Independent owner-selected table evidence and untrusted model-choice gate.

The trusted host supplies the question as exact table/key/column metadata. No
model-generated table selectors, prompt interpretation, formula execution or
external effects. Structurally correct JSON does not certify a factual answer.
"""
import json
from ..file_retrieval import query_text,require
from ..file_workflow import digest

CHOICES=("A","B","C","D")
ABSTAIN="X"


def inspect_tables(retrieval,tables,key_column,key_value,value_column):
    for s in (key_column,key_value,value_column):
        query_text(s)
    require(type(tables) is list and 1<=len(tables)<=8 and
            all(type(t) is dict and set(t)=={"file","sheet"} and type(t["file"]) is str and
                (t["sheet"] is None or type(t["sheet"]) is str) for t in tables),
            "explicit owner table selection")
    require(len({(t["file"],t["sheet"]) for t in tables})==len(tables),"duplicate table")
    receipts=[]
    for t in tables:
        receipts.append(retrieval.lookup_table(t["file"],key_column,key_value,value_column,sheet=t["sheet"]))
    # Receipt snapshots may not span different source revisions. Fail closed.
    require(all(r["history_head"]==receipts[0]["history_head"] for r in receipts),"source revision changed")
    found=[r for r in receipts if r["status"]=="found"]
    # A duplicate/unknown/empty cell can hide conflict; never choose a different source to bypass it.
    status="ambiguous" if any(r["status"] not in ("found","not_found") for r in receipts) else (
        "not_found" if not found else "conflict" if len({r["value"] for r in found})!=1 else "found")
    result={"status":status,"receipts":receipts,"key_column":key_column,"key":key_value,
            "value_column":value_column,"claim_truth_verified":False,"formula_evaluated":False,
            "authority":"none"}
    if status=="found":
        result["value"]=found[0]["value"]
    return result|{"evidence_sha256":digest(result)}


def choice_schema(options):
    require(type(options) is list and 1<=len(options)<=len(CHOICES) and len(set(
        query_text(v) for v in options))==len(options),"invalid candidate options")
    return {"type":"object","properties":{"choice":{"type":"string","enum":[*CHOICES[:len(options)],ABSTAIN]}},
            "required":["choice"],"additionalProperties":False}


def decode_choice(output,options,structured=True):
    schema=choice_schema(options)
    allowed=schema["properties"]["choice"]["enum"]
    if type(output) is not str or len(output)>128:
        return None
    if not structured:
        value=output.strip()
        return value if value in allowed else None
    def unique(pairs):
        values={}
        for k,v in pairs:
            if k in values:
                raise ValueError("duplicate key")
            values[k]=v
        return values
    try:
        result=json.loads(output,object_pairs_hook=unique)
    except (ValueError,RecursionError):
        return None
    if type(result) is not dict or set(result)!={"choice"} or type(result["choice"]) is not str:
        return None
    return result["choice"] if result["choice"] in allowed else None


def decide(evidence,options,output,*,structured=True):
    """Never return a model-chosen value. Compare to the trusted receipt or abstain."""
    # Trusted caller obtains evidence via inspect_tables; digest guards accidental mutation, not signatures.
    require(type(evidence) is dict and evidence.get("evidence_sha256")==digest(
        {k:v for k,v in evidence.items() if k!="evidence_sha256"}),"evidence binding mismatch")
    choice=decode_choice(output,options,structured)
    raw_value=options[CHOICES.index(choice)] if choice in CHOICES else None
    expected=evidence.get("value") if evidence["status"]=="found" else None
    accepted=choice is not None and (choice==ABSTAIN if expected is None else raw_value==expected)
    result={"model_accepted":accepted,"syntax_valid":choice is not None,
            "status":evidence["status"],"evidence_sha256":evidence["evidence_sha256"],
            "claim_truth_verified":False,"formula_evaluated":False,
            "authority":"none","decision_source":"deterministic_table_evidence"}
    if expected is not None:
        result["value"]=expected
    return result
