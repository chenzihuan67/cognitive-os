"""Explicit related-source constraints. No automatic identity or content inference."""

from copy import deepcopy
import re
from uuid import uuid4

from media_lab.library import (
    origin,
    source_groups,
    suspend_review,
    suspend_split_speech,
)
from media_lab.portable import ID, receipt, require
from .project import _retained


def describe(view, key):
    """Describe current active membership without returning raw sources or prior IDs."""
    with view.transaction() as (_, doc):
        item = doc["items"][key]
        family, _ = source_groups(doc)
        members = sorted(k for k in family if family[k] == family[key])
        return dict(
            receipt=receipt(doc),
            members=members,
            revisions=[entry[0] for entry in item.get("origins", [])],
            linked=origin(item) is not None,
            independence_verified=False,
        )


def _update(doc, hidden, keys, mode):
    selected = set(keys)
    parts = [doc["items"][k] for k in keys]
    require(len({i["scope"] for i in parts}) == 1, "mixed purposes")
    active = {origin(i) for i in parts if origin(i)}
    # A change must include *every* current member. Never rewrite paused
    # material or silently let its later restoration create another vote.
    require(
        all(k in selected or origin(i) not in active for k, i in doc["items"].items())
        and all(origin(i) not in active for i in hidden.values()),
        "incomplete source group",
    )
    groups, audio = source_groups(doc)
    count = len({groups[k] for k in keys})
    if mode == "separated":
        require(count == 1 and len(active) == 1, "select one complete group")
        marker = None
    else:
        require(count > 1, "already grouped")
        marker = uuid4().hex
    suspended = 0
    visual = 0
    for item in parts:
        history = item.setdefault("origins", [])
        require(len(history) < 64, "origin history full")
        history.append([mode, marker])
        if mode == "separated":
            # No old teaching grant should become an independent vote merely
            # because the owner split a family. Expire explicit visual triples too.
            for u in item["units"]:
                reviews = u["history"]
                if not reviews:
                    continue
                last = reviews[-1]
                if last["teach"]:
                    suspend_review(reviews)
                    suspended += 1
                    continue
                if u["channel"] in ("frame", "image"):
                    visual += 1
                else:
                    continue
                require(len(reviews) < 64, "no room to suspend prior teaching")
                reviews.append(
                    dict(revision=len(reviews) + 1, value=last["value"], teach=False)
                )
    if mode == "separated":
        # A same-track connection may extend beyond the selected visual family.
        suspended += suspend_split_speech(doc, audio)
    return dict(
        method=mode,
        items=len(keys),
        groups_before=count,
        groups_after=1 if marker else len(keys),
        suspended=suspended,
        visual_expired=visual,
    )


def change(view, keys, *, split=False, reference=None, preview=False, term=None):
    require(type(split) is bool and type(preview) is bool)
    require(type(keys) in (list, tuple) and 2 <= len(keys) <= 128)
    keys = tuple(keys)
    require(
        all(type(k) is str and re.fullmatch(ID, k) for k in keys)
        and len(set(keys)) == len(keys)
    )
    require((not split or reference is None) and (preview or term is None))
    mode = "separated" if split else "declared"
    if reference is not None:
        from .reel import play

        require(play(view, keys, reference=reference)["matched_reference"])
        mode = "display"
    with view.transaction() as (db, doc):
        hidden = _retained(db, doc)
        if not preview:
            result = _update(doc, hidden, keys, mode)
            return dict(result, head=view.commit(db, doc), committed=True)
        candidate = deepcopy(doc)
        result = _update(candidate, hidden, keys, mode)
    from .impact import compare

    return dict(result, **compare(view, doc, candidate, term, mode))


def add_recording(view, parts, reference, scope):
    """One declared recording. Verify off-disk, then commit all new items and their common origin together."""
    from contextlib import closing
    import sqlite3
    from media_lab.library import file_assets
    from media_lab.portable import HEX, MAX_TOTAL, label
    from media_lab.transient import _Session
    from .reel import play, MAX_PARTS

    require(type(reference) is str and re.fullmatch(HEX, reference))
    require(
        type(parts) in (list, tuple)
        and 2 <= len(parts) <= MAX_PARTS
        and label(scope, 64)
    )
    require(all(type(p) in (list, tuple) and 1 <= len(p) <= 2 for p in parts))
    parts = tuple(tuple(p) for p in parts)
    with view.transaction() as (db, current):
        paused = _retained(db, current)
        existing = {
            a["sha"] for row in current["items"].values() for a in row["assets"]
        }
        blocked = set(current["denied"]) | existing
        size = db.execute(
            "SELECT COALESCE(SUM(length(data)),0) FROM assets"
        ).fetchone()[0]
        require(len(paused) + len(current["items"]) + len(parts) <= 128)
    keys = []
    with closing(sqlite3.connect(":memory:")) as temp:
        stage = _Session(temp)
        for part in parts:
            assets, blobs = file_assets(part)
            require(
                assets[0]["kind"] in ("mp4", "mov")
                and (len(assets) == 1 or assets[1]["kind"] in ("srt", "vtt"))
            )
            for asset in assets:
                require(asset["sha"] not in blocked, "duplicate or revoked")
                blocked.add(asset["sha"])
                size += asset["size"]
                require(size <= MAX_TOTAL, "library budget")
            keys.append(stage._ingest(scope, assets, blobs))
            del blobs
        proof = play(stage, keys, reference=reference)
        require(proof["matched_reference"])
        with stage.transaction() as (source, doc):
            _update(doc, {}, keys, "display")
            with view.transaction() as (target, active):
                require(
                    set(keys).isdisjoint(active["items"])
                    and set(keys).isdisjoint(paused)
                )
                for key in keys:
                    row = doc["items"][key]
                    for a in row["assets"]:
                        target.execute(
                            "INSERT INTO assets VALUES (?,?)",
                            (a["sha"], stage.asset(source, a)),
                        )
                    active["items"][key] = row
                token = view.commit(target, active)
    return dict(
        head=token,
        items=keys,
        method="display",
        matched_reference=True,
        decoded=proof["decoded"],
    )
