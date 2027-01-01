"""Bounded natural-language goal proposals, separate from trusted task authority.

Small models can suggest one catalog ID, not new queries, selectors or effects.
Exact owner-defined aliases provide a deterministic route; all real execution
requires a fresh explicit trusted-owner choice bound to the catalog and goal.
Unknown, ambiguous and contradictory model advice never auto-dispatches.
"""
import unicodedata

from . import task_agent, file_workflow as wf
from .file_retrieval import require
from .butler.structured_evidence import choice_schema, decode_choice

MAX_GOAL = 256
MAX_ALIASES = 16
MAX_CATALOG = 4
SCHEMA = "owner-goal-catalog:1"


def normalize(s):
    require(type(s) is str and 0 < len(s) <= MAX_GOAL and s.isprintable() and s.strip(), "invalid goal")
    # NFC preserves distinct compatibility characters; exact match, not substring.
    return unicodedata.normalize("NFC", " ".join(s.split()).casefold())


def validate(catalog, occurrences):
    require(type(catalog) is list and 1 <= len(catalog) <= MAX_CATALOG, "goal catalog limit")
    ids = set()
    for item in catalog:
        require(type(item) is dict and set(item) == {"id", "description", "aliases", "tasks"}
                and type(item["id"]) is str and task_agent.TASK_ID.fullmatch(item["id"])
                and item["id"] not in ids and type(item["aliases"]) is list
                and 1 <= len(item["aliases"]) <= MAX_ALIASES, "invalid goal catalog entry")
        ids.add(item["id"])
        normalize(item["description"])
        aliases = [normalize(s) for s in item["aliases"]]
        require(len(set(aliases)) == len(aliases), "duplicate alias within goal")
        task_agent.validate_tasks(item["tasks"], occurrences)
    require(len(wf.raw(catalog)) <= 64 << 10, "catalog byte limit")
    return [item["id"] for item in catalog]


def schema(catalog, occurrences):
    return choice_schema(validate(catalog, occurrences))


def exact_aliases(goal, catalog):
    """Read-only matching for already scoped task menus and cited interpretations."""
    wanted = normalize(goal)
    return [item["id"] for item in catalog if wanted in [normalize(a) for a in item["aliases"]]]


def preview(goal, catalog, occurrences, model_output=None, *, structured=True):
    ids = validate(catalog, occurrences)
    matches = exact_aliases(goal, catalog)
    deterministic = matches[0] if len(matches) == 1 else None
    choice = decode_choice(model_output, ids, structured)
    proposal = ids["ABCD".index(choice)] if choice is not None and choice in "ABCD"[:len(ids)] else None
    # No model output can change this route or authorize execution. A valid X is abstention.
    return {"schema": SCHEMA, "goal": goal, "catalog_sha256": wf.digest([catalog,occurrences]),
            "status": "unique_alias" if deterministic else "ambiguous" if matches else "unresolved",
            "candidate": deterministic, "model_suggestion": proposal,
            "syntax_valid": choice is not None, "model_agrees": deterministic is not None and proposal == deterministic,
            "options": [{"id": i["id"], "description": i["description"], "tasks_sha256": wf.digest(i["tasks"])}
                        for i in catalog], "authority": "none", "owner_confirmation_required": True}


def proposal_binding(goal, catalog, occurrences, chosen):
    """Exact owner action to inspect/choose a known plan; no raw model output is included."""
    ids = validate(catalog, occurrences)
    require(type(chosen) is str and chosen in ids, "unknown owner goal choice")
    selected = next(i for i in catalog if i["id"] == chosen)
    normalize(goal)
    return wf.digest([SCHEMA, goal, wf.digest([catalog,occurrences]), chosen, wf.digest(selected["tasks"]),
                      "owner-register-task"])


def register(root, goal, catalog, occurrences, chosen, binding):
    """Only the trusted caller may register after showing the full proposed task plan."""
    require(binding == proposal_binding(goal, catalog, occurrences, chosen), "goal review binding mismatch")
    selected = next(i for i in catalog if i["id"] == chosen)
    return task_agent.create(root, occurrences, selected["tasks"])


def rank_suggestions(goal, catalog, occurrences, embedder):
    """Optional CPU semantic advisory ordering; scores are not confidence or authority.

    Existing pinned FastEmbed can supply embeddings. Never automatically
    resolve an unknown/ambiguous goal or select the effect. The gate above
    still owns exact-alias resolution and explicit owner confirmation.
    """
    from .file_semantic import distances
    ids = validate(catalog, occurrences)
    normalize(goal)
    scores = distances(embedder.encode([goal]+[i["description"] for i in catalog]), len(ids))
    return {"suggestions": [{"id": ids[i], "cosine": round(scores[i], 6)}
                            for i in sorted(range(len(ids)), key=lambda i: (-scores[i],i))],
            "catalog_sha256": wf.digest([catalog,occurrences]),
            "authority": "none", "confidence_calibrated": False, "owner_confirmation_required": True}
