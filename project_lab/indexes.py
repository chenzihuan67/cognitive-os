"""Offline inspection of derived project indexes. No encoder, plug-in or model directory."""

from collections import defaultdict
import math
import re
import struct

from media_lab.portable import HEX, digest, encoded, receipt, require
from media_lab.vision import expected


def _hex(value):
    require(type(value) is str and re.fullmatch(HEX, value), "profile or inventory id")
    return value


def _valid(raw, size):
    if not 0 < len(raw) == 4 * size <= 16384:
        return False
    norm2 = sum(x * x for (x,) in struct.iter_unpack("<f", raw))
    return math.isfinite(norm2) and abs(norm2 - 1.0) <= 0.001


def snapshot(db, doc):
    """Stamp stored and observed hashes. A damaged but bounded profile can be retired."""
    keys = set(expected(doc))
    total = len(keys)
    n, invalid = db.execute("""
        SELECT count(*),coalesce(sum(CASE WHEN
            typeof(item)='text' AND length(CAST(item AS BLOB))=32
            AND typeof(profile)='text' AND length(CAST(profile AS BLOB))=64
            AND typeof(n)='integer' AND typeof(vec)='blob' AND length(vec)<=16384
            AND typeof(checksum)='text' AND length(CAST(checksum AS BLOB))<=64
            THEN 0 ELSE 1 END),0)
        FROM cache
    """).fetchone()
    require(n <= 16384 and invalid == 0, "index envelope")
    # Sorting full vectors in SQL may spill a second copy to the temp directory.
    data = defaultdict(list)
    for ident, key, slot, blob, checksum in db.execute(
        "SELECT profile,item,n,vec,checksum FROM cache"
    ):
        _hex(ident)
        require((key, slot) in keys, "orphan vector")
        found = digest(blob)
        valid = found == checksum and _valid(blob, len(blob) // 4)
        data[ident].append((key, slot, checksum, found, len(blob), valid))
    summaries = {}
    for ident, rows in sorted(data.items()):
        rows.sort()
        sizes = {r[4] // 4 for r in rows}
        bytes_used = sum(r[4] for r in rows)
        damaged = sum(not r[5] for r in rows)
        status = (
            "damaged"
            if damaged or len(sizes) != 1
            else "partial"
            if len(rows) < total
            else "ready"
        )
        summaries[ident] = dict(
            status=status,
            vectors=len(rows),
            missing=total - len(rows),
            invalid_vectors=damaged,
            dimension=next(iter(sizes)) if len(sizes) == 1 and not damaged else None,
            payload_bytes=bytes_used,
            digest=digest(encoded(rows)),
        )
    token = receipt(doc)
    generation = digest(encoded(["project-derived/1", token, summaries]))
    return dict(
        receipt=token,
        inventory=generation,
        units=total,
        profiles=summaries,
        model_calls=0,
    )


def review_generation(db):
    """A rebuilt cache must not restore a prior owner's review requests."""
    from .project import _gate

    return _gate(db).origin, retirement(db)


def local_generation(view, db):
    """Shared image and transition checks also run in exact in-memory sessions."""
    from media_lab.transient import _Session

    if type(view) is not _Session:
        return review_generation(db)
    # _Session.transaction has validated the live authority, identity and manifest.
    # It has no project retention table. Never infer a session from a missing gate.
    require(
        db is view._db
        and db.in_transaction
        and all(path == "" for _, _, path in db.execute("PRAGMA database_list")),
        "invalid transient review",
    )
    return ("session", view.identity, retirement(db))


def review_checkpoint(view, stamp, generation):
    """Reopen between owner review steps, including transient sessions."""

    def check():
        with view.transaction() as (db, doc):
            require(
                receipt(doc) == stamp and local_generation(view, db) == generation,
                "inventory changed (missing or replaced index or revised material)",
            )

    return check


def inspect(view, *, expected_retirement=None, expected_review=None):
    with view.transaction() as (db, doc):
        if expected_retirement is not None:
            require(
                retirement(db) == expected_retirement, "index retired during review"
            )
        if expected_review is not None:
            require(
                review_generation(db) == expected_review,
                "inventory changed (index retired during review)",
            )
        return snapshot(db, doc)


def retirement(db):
    # Older or never-retired projects have no fence. Only deletion creates it.
    if (
        db.execute(
            "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='index_retirement'"
        ).fetchone()
        is None
    ):
        return 0
    rows = db.execute(
        "SELECT id, generation FROM main.index_retirement LIMIT 2"
    ).fetchall()
    require(
        len(rows) == 1
        and rows[0][0] == 1
        and type(rows[0][1]) is int
        and 0 < rows[0][1] < 2**63 - 1,
        "invalid index retirement",
    )
    return rows[0][1]


def _remove(db, ident):
    # The deletion and fence commit together, even for an in-flight first frame
    # whose encoder was explicitly dropped before it could write a single row.
    prior = retirement(db)
    changed = db.execute("DELETE FROM cache WHERE profile=?", (ident,)).rowcount
    if prior:
        db.execute(
            "UPDATE main.index_retirement SET generation=generation+1 WHERE id=1"
        )
    else:
        db.execute(
            "CREATE TABLE main.index_retirement("
            "id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO main.index_retirement VALUES(1,1)")
    require(retirement(db) == prior + 1, "index retirement failed")
    return changed


def drop(view, encoder):
    from media_lab.vision import profile

    ident = profile(encoder)
    with view.transaction() as (db, _):
        return _remove(db, ident)


def _plan(view, db, state, ident, inventory):
    # Rebuilding the same model should reproduce the content digest. Deletion
    # additionally needs the live owner and retirement generation.
    require(
        state["inventory"] == inventory and ident in state["profiles"],
        "unknown or stale inventory",
    )
    binding = digest(
        encoded(
            [
                "retire-index/1",
                str(view.root),
                view.authority,
                retirement(db),
                state["receipt"],
                inventory,
                ident,
            ]
        )
    )
    return dict(ident=ident, inventory=inventory, binding=binding)


def plan_retirement(view, ident, inventory):
    """Bind the observed content and target to this generation, without writing."""
    _hex(ident)
    _hex(inventory)
    with view.transaction() as (db, doc):
        return _plan(view, db, snapshot(db, doc), ident, inventory)


def retire(view, ident, inventory, *, binding=None):
    """Retire only a previously observed profile, under one write transaction."""
    _hex(ident)
    _hex(inventory)
    require(binding is not None, "retirement binding required")
    _hex(binding)
    with view.transaction() as (db, doc):
        old = snapshot(db, doc)
        current = _plan(view, db, old, ident, inventory)
        require(current["binding"] == binding, "stale retirement binding")
        remaining = old["profiles"].copy()
        selected = remaining.pop(ident)
        changed = _remove(db, ident)
        require(changed == selected["vectors"], "unexpected retirement count")
        after = snapshot(db, doc)
        require(
            after["profiles"] == remaining and after["receipt"] == old["receipt"],
            "other cache changed",
        )
        return dict(
            removed=changed,
            removed_payload_bytes=selected["payload_bytes"],
            profile=ident,
            **after,
        )


def build(view, encoder, *, limit, cancel, expected_retirement=None):
    """Fence project cache retirement without holding a lock during inference.

    A project-wide removal interrupts older builders, including one starting
    from empty and an identical rebuild. Inventory remains content-addressed.
    """
    from contextlib import contextmanager
    import sqlite3
    from media_lab import vision

    ident = vision.profile(encoder)

    class Session:
        asset = staticmethod(view.asset)
        generation = expected_retirement

        @contextmanager
        def transaction(self):
            with view.transaction() as (db, doc):
                current = retirement(db)
                if self.generation is None:
                    self.generation = current
                require(current == self.generation, "index changed during build")
                try:
                    yield db, doc
                except sqlite3.IntegrityError as error:
                    # Another builder may already have committed the same slot.
                    # Never replace its observation or interpret a conflict as success.
                    raise ValueError("index write conflict") from error

    session = Session()
    result = vision.build(session, encoder, limit=limit, cancel=cancel)
    require(ident == result["profile"] == vision.profile(encoder), "encoder changed")
    with session.transaction() as (db, doc):
        if result["stop"] == "complete":
            entry = snapshot(db, doc)["profiles"].get(ident)
            require(
                entry
                and entry["status"] == "ready"
                and entry["dimension"] == encoder.dimension
                and entry["vectors"] == result["total"],
                "index changed during build",
            )
    return result
