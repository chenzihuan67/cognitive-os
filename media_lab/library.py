"""Small, single-owner public evidence library. No network, no plugins loaded from data."""

import json
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from .portable import (
    MAX_MANIFEST,
    digest,
    encoded,
    inspect_bundle,
    label,
    number,
    path_check,
    read,
    receipt,
    require,
    unique,
    validate,
    value,
)


def unit(channel, raw="", span=None, asset=0):
    return dict(channel=channel, raw=raw, span=span, asset=asset, history=[])


def publish_file(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def rules(doc):
    """Derive suggestions only from two independent, compatible, owner-taught sources.

    A single dissenting current correction vetoes generalization. No training
    data, target text or reversible index survives here across calls.
    """
    groups = {}
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            if not u["history"] or not u["raw"]:
                continue
            h = u["history"][-1]
            group = (item["scope"], u["channel"], u["raw"])
            votes = groups.setdefault(group, {})
            refs = votes.setdefault(h["value"], {})
            if h["teach"]:
                refs[key] = (n, h["revision"])
    return {
        g: (answer, refs)
        for g, votes in groups.items()
        if len(votes) == 1
        for answer, refs in votes.items()
        if len(refs) >= 2 and answer != g[2]
    }


def proposals(doc):
    validated = rules(doc)
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            group = (item["scope"], u["channel"], u["raw"])
            if u["history"] or group not in validated:
                continue
            candidate, refs = validated[group]
            support = {k: v for k, v in refs.items() if k != key}
            if len(support) >= 2:
                yield key, n, candidate, support


def hit(key, n, u, text, status, **extra):
    return dict(
        item=key,
        unit=n,
        channel=u["channel"],
        span=u["span"],
        text=text,
        revision=len(u["history"]),
        status=status,
        **extra,
    )


def search(doc, q, *, suggest=False, limit=20):
    require(label(q, 128) and number(limit, 1) and limit <= 100)
    rows = []
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            if value(u):
                rows.append(
                    hit(key, n, u, value(u), "reviewed" if u["history"] else "source")
                )
    if suggest:
        for k, n, v, refs in proposals(doc):
            rows.append(
                hit(k, n, doc["items"][k]["units"][n], v, "suggestion", support=refs)
            )
    # Same FTS5 / short literal strategy as Cognitive OS knowledge_index.
    # Ephemeral to avoid a second persistent copy of corrections.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute(
            "CREATE VIRTUAL TABLE f USING fts5(text, tokenize='trigram case_sensitive 1')"
        )
        db.executemany("INSERT INTO f VALUES(?)", ((r["text"],) for r in rows))
        if len(q) < 3:
            sql, term = "instr(text,?)>0", q
        else:
            sql, term = "f MATCH ?", '"' + q.replace('"', '""') + '"'
        matches = db.execute(
            f"SELECT rowid FROM f WHERE {sql} ORDER BY rowid LIMIT ?", (term, limit)
        )
        return [rows[i - 1] for (i,) in matches]


class Library:
    """Caller holds an owner-selected root. Neither models nor media select a root."""

    def __init__(self, root):
        self.root = path_check(root, True)
        self.db = path_check(self.root / "catalog.sqlite3")
        self.identity = read(self.root / "library.id", 32).decode("ascii")

    @classmethod
    def create(cls, root, *, restore=None, expected=None):
        if restore is not None:
            doc = inspect_bundle(restore, expected)
        else:
            doc = dict(
                format="cos-media-public/1",
                library=uuid.uuid4().hex,
                epoch=0,
                items={},
                denied=[],
            )
        p = Path(root).absolute()
        path_check(p.parent, True)
        p.mkdir(mode=0o700)
        with closing(sqlite3.connect(p / "catalog.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE live(id INTEGER PRIMARY KEY CHECK(id=1), head TEXT, manifest BLOB);
                CREATE TABLE assets(sha TEXT PRIMARY KEY, data BLOB NOT NULL);
                CREATE TABLE cache(item TEXT, profile TEXT, n INTEGER, vec BLOB NOT NULL, checksum TEXT,
                                    PRIMARY KEY(item,profile,n));
            """)
            for item in doc["items"].values():
                for asset in item["assets"]:
                    blob = read(Path(restore) / asset["sha"])
                    require(digest(blob) == asset["sha"])
                    db.execute("INSERT INTO assets VALUES(?,?)", (asset["sha"], blob))
            db.execute("INSERT INTO live VALUES(1,?,?)", (receipt(doc), encoded(doc)))
        publish_file(p / "library.id", doc["library"].encode())
        return cls(p)

    @contextmanager
    def transaction(self):
        path_check(self.db)
        for suffix in ("-journal", "-shm", "-wal"):
            p = Path(str(self.db) + suffix)
            if os.path.lexists(p):
                path_check(p)
        with (
            closing(
                sqlite3.connect(self.db.as_uri() + "?mode=rw", uri=True, timeout=3)
            ) as db,
            db,
        ):
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            head, raw = db.execute(
                "SELECT head,manifest FROM live WHERE id=1"
            ).fetchone()
            require(len(raw) <= MAX_MANIFEST)
            doc = validate(json.loads(raw, object_pairs_hook=unique))
            require(
                self.identity == doc["library"] and head == receipt(doc),
                "foreign or corrupted state",
            )
            yield db, doc

    @staticmethod
    def commit(db, doc):
        doc["epoch"] += 1
        validate(doc)
        db.execute(
            "UPDATE live SET head=?,manifest=? WHERE id=1", (receipt(doc), encoded(doc))
        )
        return receipt(doc)

    def current(self):
        with self.transaction() as (_, doc):
            return receipt(doc)

    def find(self, q, *, suggest=False):
        with self.transaction() as (_, doc):
            return search(doc, q, suggest=suggest)

    def add(self, files, scope="public", **options):
        from .decode import extract, profile

        require(1 <= len(files) <= 2 and label(scope, 64))
        assets = []
        blobs = []
        for f in files:
            path = Path(f)
            kind = path.suffix[1:].lower()
            data = read(path)
            assets.append(dict(sha=digest(data), size=len(data), kind=kind))
            blobs.append(data)
        recipe = profile(assets, **options)
        with self.transaction() as (_, doc):
            old = receipt(doc)
            for k, i in doc["items"].items():
                if (
                    i["assets"] == assets
                    and i["scope"] == scope
                    and i["profile"] == recipe
                ):
                    return k
            existing = {a["sha"] for i in doc["items"].values() for a in i["assets"]}
            require(
                not ({a["sha"] for a in assets} & (existing | set(doc["denied"]))),
                "duplicate or revoked",
            )
        # No transaction or write privilege while a decoder/model is working.
        records = extract(assets, blobs, **options)
        with self.transaction() as (db, doc):
            require(receipt(doc) == old, "stale extraction")
            k = uuid.uuid4().hex
            doc["items"][k] = dict(
                scope=scope, assets=assets, profile=recipe, units=records
            )
            for a, b in zip(assets, blobs, strict=True):
                db.execute("INSERT INTO assets VALUES(?,?)", (a["sha"], b))
            self.commit(db, doc)
            return k

    def correct(self, key, n, revision, text, *, teach=False):
        require(number(n) and number(revision) and label(text) and type(teach) is bool)
        with self.transaction() as (db, doc):
            u = doc["items"][key]["units"][n]
            require(len(u["history"]) == revision, "revision conflict")
            u["history"].append(dict(revision=revision + 1, value=text, teach=teach))
            return self.commit(db, doc)

    def withdraw(self, key):
        with self.transaction() as (db, doc):
            item = doc["items"].pop(key)
            db.execute("DELETE FROM cache WHERE item=?", (key,))
            for asset in item["assets"]:
                db.execute("DELETE FROM assets WHERE sha=?", (asset["sha"],))
                doc["denied"].append(asset["sha"])
            doc["denied"].sort()
            return self.commit(db, doc)

    @staticmethod
    def asset(db, a):
        blob = db.execute(
            "SELECT data FROM assets WHERE sha=?", (a["sha"],)
        ).fetchone()[0]
        require(digest(blob) == a["sha"] and len(blob) == a["size"], "corrupt asset")
        return blob

    def export(self, out):
        base = Path(out).absolute()
        path_check(base.parent, True)
        require(not base.is_relative_to(self.root), "export separately")
        with self.transaction() as (db, doc):
            base.mkdir(mode=0o700)
            for item in doc["items"].values():
                for a in item["assets"]:
                    publish_file(base / a["sha"], self.asset(db, a))
            # Manifest last. Partial exports are never accepted.
            publish_file(base / "evidence.json", encoded(doc))
            inspect_bundle(base, receipt(doc))
            return receipt(doc)
