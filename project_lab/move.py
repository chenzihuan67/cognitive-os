"""Cold, same-volume move of an explicitly selected, disposable project.

Reconstruct active evidence from its portable format. Copy retained data only
inside the final SQLite transaction. Cached embeddings are never carried over.
"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from media_lab.portable import (
    digest,
    encoded,
    manifest_bytes,
    pack_item,
    path_check,
    read,
    receipt,
    require,
)
from .project import _Store, _retained, _seal, head


def _attach(db, target):
    for alias, path in (("incoming", target.db), ("successor", target.guard)):
        path_check(path)
        for suffix in ("-journal", "-shm", "-wal"):
            require(not os.path.lexists(str(path) + suffix), "target is not cold")
        db.execute(f"ATTACH DATABASE ? AS {alias}", (path.as_uri() + "?mode=rw",))
        require(db.execute(f"PRAGMA {alias}.journal_mode").fetchone() == ("delete",))
        require(db.execute(f"PRAGMA {alias}.synchronous").fetchone()[0] >= 2)
        require(db.execute(f"PRAGMA {alias}.quick_check").fetchall() == [("ok",)])


def _populate(db, doc, hidden, *, paused=None):
    token = receipt(doc)
    require(
        db.execute("SELECT head,manifest FROM incoming.live WHERE id=1").fetchone()
        == (token, manifest_bytes(doc))
    )
    require(
        db.execute("SELECT head,active FROM successor.authority WHERE id=1").fetchone()
        == (token, 0)
    )
    require(db.execute("SELECT count(*) FROM incoming.cache").fetchone() == (0,))
    db.execute(
        "CREATE TABLE incoming.retained(item TEXT PRIMARY KEY, body BLOB NOT NULL)"
    )
    db.execute(
        "CREATE TABLE successor.retention(id INTEGER PRIMARY KEY CHECK(id=1),"
        "seal TEXT NOT NULL, review_origin TEXT NOT NULL)"
    )
    for key, item in hidden.items():
        db.execute(
            "INSERT INTO incoming.retained VALUES(?,?)", (key, encoded(pack_item(item)))
        )
        for asset in item["assets"]:
            if paused is None:
                db.execute(
                    "INSERT INTO incoming.assets SELECT sha,data FROM main.assets WHERE sha=?",
                    (asset["sha"],),
                )
            else:
                db.execute(
                    "INSERT INTO incoming.assets VALUES(?,?)",
                    (asset["sha"], read(paused / asset["sha"], asset["size"])),
                )
    needed = {
        a["sha"]: a["size"]
        for t in (doc["items"], hidden)
        for item in t.values()
        for a in item["assets"]
    }
    require(
        db.execute("SELECT count(*) FROM incoming.assets").fetchone() == (len(needed),)
    )
    for sha, size in needed.items():
        row = db.execute(
            "SELECT data FROM incoming.assets WHERE sha=?", (sha,)
        ).fetchone()
        require(
            row and len(row[0]) == size and digest(row[0]) == sha, "target integrity"
        )
    # A replacement catalog starts its own retirement counter. A fresh local
    # origin prevents identical rebuilt vectors from reviving earlier bindings.
    # Commit this on the successor gate in the authority-switch transaction.
    db.execute(
        "INSERT INTO successor.retention VALUES(1,?,?)",
        (_seal(doc, hidden), uuid4().hex),
    )


def _switch(db, token, *, from_guard=False):
    require(
        db.execute(
            "UPDATE main.authority SET active=0 WHERE id=1 AND active=1 AND head=?"
            if from_guard
            else "UPDATE gate.authority SET active=0 WHERE id=1 AND active=1 AND head=?",
            (token,),
        ).rowcount
        == 1
    )
    require(
        db.execute(
            "UPDATE successor.authority SET active=1 WHERE id=1 AND active=0 AND head=?",
            (token,),
        ).rowcount
        == 1
    )


def move(view, destination):
    dest = Path(destination).absolute()
    parent = path_check(dest.parent, True)
    require(
        not dest.is_relative_to(view.root)
        and parent.stat().st_dev == view.root.stat().st_dev,
        "fresh same-volume destination required",
    )
    require(not os.path.lexists(dest), "target exists")
    with TemporaryDirectory(dir=parent) as td:
        folder = Path(td) / "active"
        token = view.export(folder)
        target = _Store.create(dest, restore=folder, expected=token, _pending=True)
    with view.transaction() as (db, doc):
        require(token == receipt(doc) and target.identity == doc["library"])
        hidden = _retained(db, doc)
        _attach(db, target)
        _populate(db, doc, hidden)
        _switch(db, token)
    require(head(dest) == token)
    return token
