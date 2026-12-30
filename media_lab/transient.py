"""A single short public clip per process-local review. No import/export paths."""

import sqlite3
from contextlib import closing, contextmanager

from .library import _Review, _empty, _tables
from .portable import digest, encoded, receipt, require


class _Session(_Review):
    def __init__(self, db):
        self._db = db
        doc = _empty()
        self.identity = doc["library"]
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        _tables(db)
        db.execute("ATTACH DATABASE ':memory:' AS gate")
        db.execute(
            "CREATE TABLE gate.authority(id INTEGER PRIMARY KEY, head TEXT, active INTEGER)"
        )
        with db:
            db.execute("INSERT INTO live VALUES(1,?,?)", (receipt(doc), encoded(doc)))
            db.execute("INSERT INTO gate.authority VALUES(1,?,1)", (receipt(doc),))
        require(all(path == "" for _, _, path in db.execute("PRAGMA database_list")))

    @contextmanager
    def transaction(self):
        require(not self._db.in_transaction, "nested transaction")
        with self._db as db:
            db.execute("BEGIN IMMEDIATE")
            yield db, self._checked(db)


@contextmanager
def review(video, subtitles):
    """The caller selects bounded bytes. The session expires even on failure."""
    require(type(video) is bytes and 0 < len(video) <= 1 << 20)
    require(type(subtitles) is bytes and 0 < len(subtitles) <= 65536)
    blobs = [video, subtitles]
    assets = [
        dict(kind=k, sha=digest(b), size=len(b))
        for k, b in zip(("mp4", "srt"), blobs, strict=True)
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        lib = _Session(db)
        key = lib._ingest("session", assets, blobs)
        yield lib, key
