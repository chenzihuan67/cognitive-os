"""Optional literal answer/citation gate, not a semantic truth or authorization system."""
import re


def check_answer(owner_receipt, proposed):
    """Only ground exact literals in actually returned excerpts, else use direct evidence."""
    fallback={"accepted":False,"reason":"direct_evidence_only","semantic_claim_verified":False}
    if type(proposed) is not str or len(proposed)>160 or not proposed.strip():
        return fallback
    proposed=proposed.strip()
    if proposed=="NOT FOUND":
        if owner_receipt["matched_units"]==0 and not owner_receipt["hits"]:
            return {"accepted":True,"reason":"not_in_selected_extracted_text",
                    "semantic_claim_verified":False}
        return fallback
    match=re.fullmatch(r"([^\[\]\r\n]{1,100}) \[(f[1-8])\]",proposed)
    if not match:
        return fallback
    literal,alias=match.groups()
    if not literal.strip() or not literal.isprintable():
        return fallback
    # Avoid treating a digit/word substring in a different word as an exact answer.
    pattern=(r"(?<![A-Za-z0-9])" if re.match("[A-Za-z0-9]",literal[0]) else "") + re.escape(literal)
    pattern+=r"(?![A-Za-z0-9])" if re.match("[A-Za-z0-9]",literal[-1]) else ""
    sources=[hit for hit in owner_receipt["hits"] if hit["file"]==alias and re.search(pattern,hit["excerpt"])]
    if len(sources)!=1:
        return fallback
    hit=sources[0]
    return {"accepted":True,"reason":"literal_in_returned_excerpt","literal":literal,
            "file":alias,"location":hit["location"],"source_sha256":hit["source_sha256"],
            "manifest_sha256":hit["manifest_sha256"],"semantic_claim_verified":False}


def check_value(owner_receipt,proposed):
    """Bind a candidate literal to a unique actual source; model need not copy an alias."""
    if type(proposed) is str and proposed.strip()=="NOT FOUND":
        return check_answer(owner_receipt,proposed)
    if type(proposed) is not str or not 0<len(proposed.strip())<=100:
        return {"accepted":False,"reason":"direct_evidence_only","semantic_claim_verified":False}
    literal=proposed.strip()
    matches=[result for alias in sorted({h["file"] for h in owner_receipt["hits"]})
             if (result:=check_answer(owner_receipt,f"{literal} [{alias}]"))["accepted"]]
    # A source-local ambiguous match can be rejected by check_answer. Don't
    # select another alias if the same literal could occur at that source.
    if len(matches)==1:
        selected=matches[0]
        if sum(1 for hit in owner_receipt["hits"] if literal in hit["excerpt"])==1:
            return selected
    return {"accepted":False,"reason":"direct_evidence_only","semantic_claim_verified":False}
