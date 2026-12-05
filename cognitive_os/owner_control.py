"""Instance-owner policy for dialogue. Model outputs have no policy write API."""
from hashlib import sha256
from pathlib import Path
import tomllib


def read_policy(root):
    path = Path(root) / "owner.toml"
    if path.is_symlink():
        raise ValueError("owner.toml cannot redirect")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    data = tomllib.loads(raw.decode("utf-8"))
    required = {"subject", "goal", "hubs", "executors"}
    if not required <= set(data) or set(data) - required - {"evaluation"}:
        raise ValueError("owner.toml requires subject, goal, hubs, executors")
    for key in ("subject", "goal"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ValueError(f"invalid owner {key}")
    for key in ("hubs", "executors"):
        names = data[key]
        if (not isinstance(names, list)
                or any(not isinstance(n, str) or not n or n != n.strip() for n in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"invalid owner {key}")
    evaluation = data.get("evaluation", {})
    if not isinstance(evaluation, dict):
        raise ValueError("expected an evaluation table")
    if "evaluation" in data:
        if set(evaluation) != {"suite", "members"} or not isinstance(evaluation["suite"], str) or not evaluation["suite"].strip():
            raise ValueError("evaluation requires a versioned suite and member results")
        members = evaluation["members"]
        if not isinstance(members, dict) or set(members) - set(data["hubs"]):
            raise ValueError("evaluation contains an unauthorized hub")
        for result in members.values():
            if (not isinstance(result, dict) or set(result) != {"digest", "score"}
                    or not isinstance(result["digest"], str) or not result["digest"].strip()
                    or type(result["score"]) not in (int, float) or not 0 <= result["score"] <= 100):
                raise ValueError("expected model digest and score from 0 to 100")
    return {**data, "revision": sha256(raw).hexdigest()}


def current_policy(folder, expected=None):
    if folder.name != "llm_chat" or folder.parent.name != "projects":
        if expected:
            raise ValueError("unknown owner policy location")
        return None
    policy = read_policy(folder.parent.parent)
    if expected and (policy is None or policy["revision"] != expected):
        raise ValueError("owner policy changed; submit a new task")
    return policy

def ranked_hubs(owner, installed):
    names = [name for name in owner["hubs"] if name in installed]
    evaluation = owner.get("evaluation")
    if evaluation is None:
        return names
    results = evaluation["members"]
    eligible = [name for name in names if name in results
                and installed[name].get("digest") == results[name]["digest"]]
    return sorted(eligible, key=lambda name: results[name]["score"], reverse=True)
