"""Reconstruct only the still-authorized version in a fresh owner-selected public project.

The separate gate and original identity are required. Never inspect damaged SQLite
pages, grant authority from an archive, or try to replay an older content version.
"""

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3

from media_lab.library import publish_file
from media_lab.portable import (
    MAX_MANIFEST,
    digest,
    encoded,
    inspect_bundle,
    pack_item,
    unpack_item,
    label,
    path_check,
    read,
    receipt,
    require,
    unique,
)
from . import move
from .project import _Store, _check, _combined, _gate, head


def _backup_metadata(token, hidden):
    plain = encoded(dict(format="project-copy/1", head=token, paused=hidden))
    if len(plain) <= MAX_MANIFEST + 65536 and all(
        len(u["history"]) <= 64 for item in hidden.values() for u in item["units"]
    ):
        return plain
    return encoded(
        dict(
            format="project-copy/2",
            head=token,
            paused={k: pack_item(v) for k, v in hidden.items()},
        )
    )


def _report(doc, hidden):
    return dict(
        head=receipt(doc),
        active=len(doc["items"]),
        paused=len(hidden),
        denied_payloads=len(doc["denied"])
        - sum(len(i["assets"]) for i in hidden.values()),
        materialized=False,
        model_calls=0,
    )


def _new(dest, *roots):
    path = Path(dest).absolute()
    path_check(path.parent, True)
    # Do not occupy possible rollback or super-journal names beside the gate.
    gate = roots[0].with_name(roots[0].name + ".head.sqlite3")
    require(
        path.parent != gate.parent
        or not path.name.casefold().startswith(gate.name.casefold() + "-"),
        "reserved gate name",
    )
    require(
        not os.path.lexists(path)
        and not any(path.is_relative_to(root) for root in roots),
        "fresh separate directory required",
    )
    return path


def save(view, destination, *, include_paused=False):
    """Default to the existing plaintext portable layout. Never silently export pauses."""
    require(type(include_paused) is bool)
    base = _new(destination, view.root)
    with view.transaction() as (db, doc):
        hidden = _check(db, doc)
        require(not hidden or include_paused, "full copy would contain paused content")
    if not hidden:
        require(view.export(base) == receipt(doc))
    else:
        base.mkdir(mode=0o700)
        require(view.export(base / "active") == receipt(doc))
        paused = base / "paused"
        paused.mkdir(mode=0o700)
        with view.transaction() as (db, current):
            require(hidden == _check(db, current))
            for item in hidden.values():
                for asset in item["assets"]:
                    publish_file(paused / asset["sha"], view.asset(db, asset))
            # This final file is the completion marker. It carries no live gate.
            publish_file(base / "recovery.json", _backup_metadata(receipt(doc), hidden))
    return recover(view.root, view.expected, base)


@contextmanager
def _authority(root, expected):
    """Lock only the existing independent owner gate. No source catalog is opened."""
    require(label(expected, 128))
    ident = read(root / _Store._identity_file, 32).decode("ascii")
    require(len(ident) == 32 and expected.startswith(ident + "."), "foreign owner")
    guard = path_check(root.with_name(root.name + ".head.sqlite3"))
    require(guard.stat().st_dev == root.stat().st_dev, "foreign gate volume")
    catalog = root / "catalog.sqlite3"
    if os.path.lexists(catalog):
        path_check(catalog)
    for path in (catalog, guard):
        for suffix in ("-wal", "-shm", "-journal"):
            other = Path(str(path) + suffix)
            if os.path.lexists(other):
                # SQLite may roll back a transaction on this gate. Never guess
                # how to replay a different database's hot journal.
                require(path == guard and suffix == "-journal", "source not cold")
                path_check(other)
    with (
        closing(
            sqlite3.connect(guard.as_uri() + "?mode=rw", uri=True, timeout=3)
        ) as db,
        db,
    ):
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("PRAGMA journal_mode").fetchone() == ("delete",))
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        require(
            db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "damaged gate"
        )
        require(
            db.execute("SELECT id,head,active FROM authority LIMIT 2").fetchall()
            == [(1, expected, 1)],
            "stale or inactive copy",
        )
        yield db, _gate(db, standalone=True)


def _payload(root, expected, gate, *, active_only=False):
    """Read only fixed names and digest-addressed blobs from the selected directory."""
    hidden = {}
    source = root
    paused = None
    if not os.path.lexists(root / "evidence.json"):
        require(not active_only, "active copy required")
        require(
            {p.name for p in root.iterdir()} == {"active", "paused", "recovery.json"},
            "partial recovery copy",
        )
        source = path_check(root / "active", True)
        paused = path_check(root / "paused", True)
        raw = read(root / "recovery.json", MAX_MANIFEST + 65536)
        data = json.loads(raw, object_pairs_hook=unique)
        require(
            type(data) is dict
            and set(data) == {"format", "head", "paused"}
            and data["format"] in ("project-copy/1", "project-copy/2")
            and data["head"] == expected
            and encoded(data) == raw
        )
        hidden = data["paused"]
        require(type(hidden) is dict and hidden)
        if data["format"] == "project-copy/2":
            for item in hidden.values():
                unpack_item(item)
    doc = inspect_bundle(source, expected)
    require(gate.expected(doc, hidden) == gate.seal, "retention mismatched or omitted")
    _combined(doc, hidden)
    if paused:
        require(_backup_metadata(expected, hidden) == raw, "noncanonical recovery copy")
        blobs = {a["sha"]: a["size"] for row in hidden.values() for a in row["assets"]}
        require({p.name for p in paused.iterdir()} == set(blobs))
        for key, size in blobs.items():
            raw = read(paused / key, size)
            require(len(raw) == size and digest(raw) == key, "damaged paused payload")
    return source, doc, hidden, paused


@contextmanager
def _verified_active_copy(root, expected, folder):
    """Inspect a standalone active copy under its original, protected gate."""
    origin = path_check(root, True)
    base = path_check(folder, True)
    require(not base.is_relative_to(origin) and not origin.is_relative_to(base))
    with _authority(origin, expected) as (db, gate):
        require(gate.protected, "protected project required")
        _, doc, _, _ = _payload(base, expected, gate, active_only=True)
        yield db, gate, doc


def recover(root, expected, folder, *, destination=None):
    """Check a candidate or move current authority atomically to a clean reconstruction."""
    origin = path_check(root, True)
    base = path_check(folder, True)
    require(not base.is_relative_to(origin) and not origin.is_relative_to(base))
    with _authority(origin, expected) as (_, gate):
        source, doc, hidden, paused = _payload(base, expected, gate)
        report = _report(doc, hidden)
    if destination is None:
        return report
    dest = _new(destination, origin, base)
    require(
        dest.parent.stat().st_dev == origin.stat().st_dev,
        "same-volume destination required",
    )
    staged = _Store.create(dest, restore=source, expected=expected, _pending=True)
    require(staged.identity == doc["library"])
    with _authority(origin, expected) as (db, current):
        require(current == gate, "changed retention")
        move._attach(db, staged)
        move._populate(db, doc, hidden, paused=paused)
        move._switch(db, expected, from_guard=True)
    require(head(dest) == expected)
    return dict(report, materialized=True)
