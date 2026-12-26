"""Owner-only dispatch. Offers are short-lived assertions, never model input."""

import os
import re
import shutil
import time
from pathlib import Path

from .local import ROOT, require
from .providers import ADAPTERS, PROMPTS


def isolated(profile):
    if type(profile) is not str:
        return False
    try:
        path = Path(profile)
        if not path.is_absolute() or not path.is_dir() or path.is_symlink():
            return False
        root = path.resolve(strict=True)
        if (
            root == ROOT
            or root in ROOT.parents
            or ROOT in root.parents
            or root == Path.home().resolve()
        ):
            return False
        return all(
            (root / name).resolve() == root / name
            for name in (".codex", ".gemini", ".agents")
        )
    except (OSError, RuntimeError, ValueError):
        return False


def permitted(permit, key, backend, digest, task=None):
    return (
        type(permit) is dict
        and permit.get("id") == key
        and permit.get("provider") == backend
        and permit.get("digest") == digest
        and permit.get("personal_subscription_only") is True
        and permit.get("paid_fallback_disabled") is True
        and type(permit.get("extra_fee_micros", 0)) is int
        and permit.get("extra_fee_micros", 0) == 0
        and type(permit.get("reserve", 0)) is int
        and permit.get("reserve", 0) >= 0
        and permit.get("reliable") is True
        and type(permit.get("remaining")) is int
        and permit["remaining"] > permit.get("reserve", 0)
        and type(permit.get("expires")) is int
        and time.time() < permit["expires"] <= time.time() + 300
        and isolated(permit.get("profile"))
        and (
            "tasks" not in permit
            or (type(permit["tasks"]) is list and task in permit["tasks"])
        )
        and (
            "reliability_percent" not in permit
            or (
                type(permit["reliability_percent"]) is int
                and 0 < permit["reliability_percent"] <= 100
            )
        )
    )


def installed(name):
    path = shutil.which(ADAPTERS[name].binary)
    return bool(path and (os.name != "nt" or Path(path).suffix.lower() == ".exe"))


def choose(root, key, digest, data, permits):
    """Select one eligible provider, never try a second after dispatch."""
    if type(permits) is not dict or set(permits) != {"offers"}:
        return None
    offers = permits["offers"]
    require(type(offers) is list and 0 < len(offers) <= len(ADAPTERS))
    seen = set()
    eligible = []
    for offer in offers:
        require(type(offer) is dict)
        name = offer.get("provider")
        require(type(name) is str and name in ADAPTERS and name not in seen)
        seen.add(name)
        if data["provider"] not in ("auto", name) or data["privacy"] != "public":
            continue
        if (
            not permitted(offer, key, name, digest, data["task"])
            or (root / (name + ".hold")).exists()
        ):
            continue
        tasks = offer.get("tasks")
        quality = offer.get("reliability_percent")
        fee = offer.get("extra_fee_micros")
        reserve = offer.get("reserve")
        if not (
            type(tasks) is list
            and all(type(t) is str and t in PROMPTS for t in tasks)
            and data["task"] in tasks
            and type(quality) is int
            and 0 < quality <= 100
            and type(fee) is int
            and fee == 0
            and type(reserve) is int
            and 0 <= reserve < offer["remaining"]
            and installed(name)
        ):
            continue
        # Quotas from different vendors are not comparable. Use spare quota
        # only as a fraction of this provider's own reported headroom.
        from fractions import Fraction

        margin = Fraction(offer["remaining"] - reserve, offer["remaining"])
        eligible.append((quality, margin, name, offer))
    return max(eligible)[-1] if eligible else None


def register(name, adapter):
    """Process-local trusted Python extension, never import code from a request."""
    require(type(name) is str and re.fullmatch("[a-z][a-z0-9_-]{0,31}", name))
    require(
        name not in ADAPTERS
        and name not in {"auto", "ollama", "owner-selection", "cpu", "probe", "client"}
    )
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", adapter.binary))
    require(callable(adapter.args) and callable(adapter.parse))
    ADAPTERS[name] = adapter
