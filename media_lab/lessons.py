"""Few-example visual retrieval. The owner picks explicit, versioned proofs for each call."""

from .portable import label, number, require, receipt, digest
from .vision import profile, normalized


def vector(raw, checksum, dim):
    import numpy as np

    require(digest(raw) == checksum, "damaged cache")
    return normalized(np.frombuffer(raw, dtype="<f4"), dim)


def observation(db, doc, scope, key, n, ident, dim):
    """Read a scoped visual observation without running either encoder."""
    item = doc["items"][key]
    require(item["scope"] == scope, "wrong example scope")
    require(number(n) and n < len(item["units"]))
    unit = item["units"][n]
    require(unit["channel"] in ("frame", "image"))
    row = db.execute(
        "SELECT vec,checksum FROM cache WHERE item=? AND n=? AND profile=?",
        (key, n, ident),
    ).fetchone()
    require(row is not None, "missing example index")
    return unit, vector(*row, dim)


def suggest(lib, model, key, n, examples, *, expected, minimum=0.82, margin=0.08):
    require(type(examples) is list and 2 <= len(examples) <= 32)
    require(
        type(minimum) in (int, float)
        and 0.7 <= minimum <= 1
        and type(margin) in (int, float)
        and 0.04 <= margin <= 1
    )
    from .library import independent

    code = profile(model)
    with lib.transaction() as (db, doc):
        require(receipt(doc) == expected, "changed teaching set")
        target = doc["items"][key]

        def get(k, i):
            return observation(db, doc, target["scope"], k, i, code, model.dimension)

        unit, q = get(key, n)
        require(not unit["history"], "already reviewed")
        groups = {}
        sources = {key}
        for k, i, rev in examples:
            require(k not in sources and number(rev, 1))
            sources.add(k)
            u, x = get(k, i)
            require(len(u["history"]) == rev)
            name = u["history"][-1]["value"]
            require(label(name, 80))
            groups.setdefault(name, []).append((float(x @ q), k, i, rev, x))
        no = dict(status="insufficient", profile=code)
        # A rival class is required. Two nearly identical vectors cannot vote twice.
        if len(groups) < 2 or len(independent(doc, key, "frame", sources)) != len(
            examples
        ):
            return no
        for name, rows in groups.items():
            rivals = max(
                v[0] for k, other in groups.items() if k != name for v in other
            )
            votes = []
            for row in sorted(rows, key=lambda r: -r[0]):
                score = row[0]
                if score < minimum or score - rivals < margin:
                    continue
                if any(float(row[-1] @ prior[-1]) > 0.99995 for prior in votes):
                    continue
                votes.append(row)
            if len(votes) >= 2:
                return dict(
                    status="suggestion",
                    item=key,
                    unit=n,
                    receipt=expected,
                    profile=code,
                    text=name,
                    support=[v[1:4] for v in votes],
                    least_similarity=min(v[0] for v in votes),
                    best_rival=rivals,
                )
        return no
