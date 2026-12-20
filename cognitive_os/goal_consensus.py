"""Optional order-robust advisory only; no owner registration or effect authority."""
from . import goal_binding as gate
from .file_retrieval import require

# Fixed public heuristic, not probability or learned confidence. Never a permission threshold.
MIN_COSINE = 0.45
MIN_MARGIN = 0.05


def review(goal, catalog, occurrences, forward_output, reverse_output, embedder):
    """Compare independently decoded orders (re-mapped to IDs), then rank evidence.

    Both responses are treated as hostile untrusted text. No arbitrary tool, path,
    new plan or mutation can be produced. Only explicit owner selection via existing
    goal_binding.register can register a task; no auto-dispatch path here.
    """
    first=gate.preview(goal,catalog,occurrences,forward_output)
    second=gate.preview(goal,list(reversed(catalog)),occurrences,reverse_output)
    ranked=gate.rank_suggestions(goal,catalog,occurrences,embedder)
    options=[item["id"] for item in catalog]
    require(len(ranked["suggestions"])==len(options),"incomplete menu")
    best=ranked["suggestions"][0]
    margin=round(best["cosine"]-ranked["suggestions"][1]["cosine"],6) if len(options)>1 else 0
    same=first["syntax_valid"] and second["syntax_valid"] and first["model_suggestion"]==second["model_suggestion"]
    agreed=same and first["model_suggestion"] is not None
    supported=bool(agreed and best["id"]==first["model_suggestion"] and best["cosine"]>=MIN_COSINE and margin>=MIN_MARGIN)
    # Explicit aliases survive unreliable models; explicit multiple aliases never highlight.
    suggestion=first["candidate"]
    basis="exact_alias" if suggestion is not None else "none"
    experimental=best["id"] if first["status"]=="unresolved" and supported else None
    # Fresh heldout shows low coverage and unsafe false consensus. Keep the
    # heuristic observable for research, never use it as the default highlight.
    return {"schema":"goal-review-menu:1","catalog_sha256":first["catalog_sha256"],
            "goal_status":first["status"],"exact_candidate":first["candidate"],
            "review_highlight":suggestion,"highlight_basis":basis,"experimental_heuristic":experimental,
            "forward":first["model_suggestion"],"reverse":second["model_suggestion"],
            "order_consistent":bool(same),"nonabstaining_consensus":bool(agreed),
            "embedding_top":best["id"],"embedding_score":best["cosine"],"embedding_margin":margin,
            "embedding_menu":ranked["suggestions"],"confidence_calibrated":False,
            "authority":"none","owner_confirmation_required":True}
