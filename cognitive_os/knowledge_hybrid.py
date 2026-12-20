"""Keep exact and semantic evidence lanes distinct; provenance-join, never rank-as-truth."""
from . import knowledge_index as lexical,knowledge_vector as semantic
from .file_retrieval import require


def search(root,query,embedder,*,precision="float32"):
    before=lexical.signature(root)
    exact=lexical.search(root,query,expected=before)
    related=semantic.rank(root,query,embedder,precision=precision)
    require(exact["history_head"]==related["history_head"]==before["history_head"] and
            lexical.signature(root)==before,"hybrid source selection changed")
    def key(hit):
        return (hit["batch"],hit["occurrence"],hit["source_sha256"],hit["unit_index"])
    exact_keys={key(h) for h in exact["hits"]}
    return {"query":query,"literal_hits":exact["hits"],"semantic_candidates":[
            h|{"also_literal_candidate":key(h) in exact_keys} for h in related["candidates"]],
            "literal_search_complete":False,"semantic_rank_is_truth":False,"authority":"none"}
