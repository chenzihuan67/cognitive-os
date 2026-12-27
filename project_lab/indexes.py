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


def inspect(view):
    with view.transaction() as (db, doc):
        return snapshot(db, doc)


def retire(view, ident, inventory):
    """One named cache, only if the entire observed inventory still matches."""
    _hex(ident)
    _hex(inventory)
    with view.transaction() as (db, doc):
        old = snapshot(db, doc)
        require(
            old["inventory"] == inventory and ident in old["profiles"],
            "unknown or stale inventory",
        )
        remaining = old["profiles"].copy()
        selected = remaining.pop(ident)
        changed = db.execute("DELETE FROM cache WHERE profile=?", (ident,)).rowcount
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


def build(view, encoder, *, limit, cancel):
    """Fence project cache retirement without holding a lock during inference.

    The project retires a whole profile in one transaction. Keep a witness to
    that profile from the first nonempty transaction, including partial builds.
    """
    from contextlib import contextmanager
    from media_lab import vision

    ident = vision.profile(encoder)

    class Session:
        asset = staticmethod(view.asset)
        witness = None

        @contextmanager
        def transaction(self):
            with view.transaction() as (db, doc):
                if self.witness is not None:
                    require(
                        db.execute(
                            "SELECT 1 FROM cache WHERE profile=? AND item=? AND n=? AND checksum=?",
                            (ident, *self.witness),
                        ).fetchone(),
                        "index changed during build",
                    )
                yield db, doc
                if self.witness is None:
                    self.witness = db.execute(
                        "SELECT item,n,checksum FROM cache WHERE profile=? LIMIT 1",
                        (ident,),
                    ).fetchone()

    result = vision.build(Session(), encoder, limit=limit, cancel=cancel)
    require(ident == result["profile"] == vision.profile(encoder), "encoder changed")
    if result["stop"] == "complete":
        entry = inspect(view)["profiles"].get(ident)
        require(
            entry
            and entry["status"] == "ready"
            and entry["dimension"] == encoder.dimension
            and entry["vectors"] == result["total"],
            "index changed during build",
        )
    return result
