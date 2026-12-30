"""Metadata for exact local Ollama manifests. This is never an access grant."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    label: str
    digest: str
    minimum: int  # suggested free MiB for cold start, not a guarantee of GPU placement
    think: bool | str
    size: int
    license_name: str = "Apache-2.0"


LOCAL_TEXT = {
    "gemma4:31b-it-q4_K_M": Profile(
        "Google · Gemma 4 31B", "17ba34c06c801ba22f6047bab21ced9429c6d43e0e42ecf339b0f3e5a61e8d97",
        20480, False, 20385457992),
    "gpt-oss:20b": Profile(
        "OpenAI · gpt-oss 20B", "f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe",
        15360, "medium", 13793441427),
    "mistral-small3.2:24b": Profile(
        "Mistral · Small 3.2 24B", "5a408ab55df5c1b5cf46533c368813b30bf9e4d8fc39263bf2a3338cfa3b895b",
        17408, False, 15177384862),
    "gemma3:27b": Profile(
        "Google · Gemma 3 27B", "6be2e2ba6843b9255820e2de2cbbe75cfdef0294ac7a531572e654d6e0eefe7d",
        19456, False, 17413409652, "Gemma Terms of Use"),
    "llama3.1:8b": Profile(
        "Meta · Llama 3.1 8B", "46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e",
        7168, False, 4920753328, "Llama 3.1 Community License"),
}


def profile(name, pin):
    preset = LOCAL_TEXT.get(name) if isinstance(name, str) else None
    if preset and isinstance(pin, str) and pin.removeprefix("sha256:").lower() == preset.digest:
        return preset
    return None


def candidate_tag(name):
    """Recognize a reserved variant for refusal only. Never use this as a grant key."""
    if not isinstance(name, str):
        return None
    leaf = name.strip().rsplit("/", 1)[-1].casefold().partition("@")[0].removesuffix(":latest")
    return next((tag for tag in LOCAL_TEXT if leaf == tag.casefold()), None)


def managed(name, pin):
    """A match requires a provenance check, it does not establish provenance."""
    return (candidate_tag(name) is not None or
            (isinstance(pin, str) and
             any(pin.strip().lower().removeprefix("sha256:") == item.digest for item in LOCAL_TEXT.values())))


def legacy_models(rows):
    """Old dashboard workers have no way to distinguish the rejected trial
    from a formal installation. Only Studio can verify those particular files.
    Keep its raw inventory intact, including the explicit release action.
    """
    tag = "gemma4:31b-it-q4_K_M"
    def key(row):
        name = row["name"].strip().casefold().removeprefix("registry.ollama.ai/").removeprefix("library/")
        return name.removesuffix(":latest")

    blocked = set()
    for row in rows:
        name, digest = key(row), row.get("digest")
        if (candidate_tag(row["name"]) == tag
                or (isinstance(digest,str) and
                    digest.strip().casefold().removeprefix("sha256:") == LOCAL_TEXT[tag].digest)):
            blocked.add(name)
    # A conflicting second row cannot put the same tag back on the menu.
    return [row for row in rows if key(row) not in blocked]


def annotate(models, origin=None):
    if models is None:
        return None
    return [_annotated(m, origin) for m in models]


def _annotated(model, origin):
    name = model["name"]
    if origin is not None and managed(name, model.get("digest")):
        state = origin(name, model.get("digest"))
        model = {k:v for k,v in model.items() if not k.startswith("official_")}
        model["studio_origin"] = state
        if state != "verified":
            return model
    preset = profile(name, model.get("digest"))
    if not preset or origin is None:
        return model
    return dict(model, label=preset.label, official_source="https://ollama.com/library/" + name,
                official_license=preset.license_name+" · 个人本机试用", official_minimum=preset.minimum)
