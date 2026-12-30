"""Small, single-owner public evidence library. No network, no plugins loaded from data."""

import os
import re
import sqlite3
import uuid
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

from .portable import (
    MAX_MANIFEST,
    digest,
    inspect_bundle,
    _read_version,
    manifest_bytes,
    label,
    number,
    path_check,
    read,
    receipt,
    require,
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


def transferable(text):
    """Conservative abstention on literal quotations, including unmatched quotes.

    Preserve opposing corrections as vetoes, even when not eligible to teach.
    No attempt to guess intent, language or the matching closing delimiter.
    """
    return not any(
        c in "\"'`「」『』《》〈〉﹁﹂﹃﹄＂＇"
        or unicodedata.category(c) in ("Pi", "Pf")
        for c in text
    )


TRACK = "|pcm16="


def recording(item):
    """Legacy speech has no proof of independence and cannot supply votes."""
    profile, sep, key = item["profile"].partition(TRACK)
    if (
        sep
        and re.fullmatch(r"media-extract/2:[a-f0-9]{64}", profile)
        and re.fullmatch(r"[a-f0-9]{64}", key)
    ):
        return key
    return None


def origin(item):
    """One current opaque family, independent of asset or model versions."""
    return item["origins"][-1][1] if item.get("origins") else None


def source_groups(doc):
    """Conservatively combine same-origin declarations and identical speech tracks.

    Group maps apply to one snapshot only. All channels use owner declarations.
    Speech also uses transitive track equality and needs a verified PCM identity.
    """
    items = doc["items"]
    groups = {
        k: ("origin", origin(v)) if origin(v) else ("item", k) for k, v in items.items()
    }
    audio = dict(groups)
    tracks = {}
    missing = set()
    for k, item in items.items():
        track = recording(item)
        if track is None:
            missing.add(k)
            continue
        other = tracks.setdefault((item["scope"], track), k)
        a, b = audio[k], audio[other]
        if a != b:
            # 128-item catalog cap. Keep the components explicit and local.
            audio = {i: b if g == a else g for i, g in audio.items()}
    for k in missing:
        audio[k] = None
    return groups, audio


def independent(doc, target, channel, keys, *, groups=None):
    """One representative per origin. Never allow the target's own family."""
    normal, audio = groups if groups is not None else source_groups(doc)
    ids = audio if channel == "speech" else normal
    own = ids[target]
    if own is None:
        return set()
    chosen = {}
    for key in sorted(set(keys)):
        group = ids[key]
        if group is not None and group != own:
            chosen.setdefault(group, key)
    return set(chosen.values())


EXACT_MIN_SOURCES = 2


def _exact_votes(doc, only=None):
    """Keep even non-teaching answers as vetoes. Count each item at most once."""
    groups = {}
    for key, item in doc["items"].items():
        if only is not None and item["scope"] != only[0]:
            continue
        for n, u in enumerate(item["units"]):
            if not u["history"] or not u["raw"]:
                continue
            group = (item["scope"], u["channel"], u["raw"])
            if only is not None and group != only:
                continue
            h = u["history"][-1]
            votes = groups.setdefault(group, {})
            refs = votes.setdefault(h["value"], {})
            if h["teach"]:
                refs[key] = (n, h["revision"])
    return groups


def _agreement(raw, votes):
    """Resolve a single group before doing the target-relative source check."""
    if not raw:
        return "empty", None
    if not transferable(raw):
        return "quoted_input", None
    if not votes:
        return "unseen", None
    if len(votes) != 1:
        return "conflict", None
    answer, refs = next(iter(votes.items()))
    if answer == raw:
        return "unchanged", None
    if not transferable(answer):
        return "quoted_answer", None
    if not refs:
        return "not_taught", None
    return None, (answer, refs)


def rules(doc):
    """Collect compatible corrections. Independence still depends on the target."""
    result = {}
    for group, votes in _exact_votes(doc).items():
        _, rule = _agreement(group[2], votes)
        if rule and len(rule[1]) >= EXACT_MIN_SOURCES:
            result[group] = rule
    return result


def exact_status(doc, key, index):
    """One snapshot, one target. No source identifiers or text leave this check."""
    item = doc["items"][key]
    u = item["units"][index]
    if u["history"]:
        return dict(reason="reviewed")
    group = (item["scope"], u["channel"], u["raw"])
    if u["channel"] == "speech" and recording(item) is None:
        return dict(reason="unknown_track")
    votes = _exact_votes(doc, only=group).get(group, {})
    reason, rule = _agreement(u["raw"], votes)
    if reason:
        return dict(reason=reason)
    _, refs = rule
    count = len(independent(doc, key, u["channel"], refs))
    return dict(reason="available" if count >= EXACT_MIN_SOURCES else "insufficient",
                items=len(refs), sources=count)


def proposals(doc):
    validated = rules(doc)
    sources = source_groups(doc)
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            group = (item["scope"], u["channel"], u["raw"])
            if u["history"] or group not in validated:
                continue
            candidate, refs = validated[group]
            support = {
                k: refs[k]
                for k in sorted(
                    independent(doc, key, u["channel"], refs, groups=sources)
                )
            }
            if len(support) >= EXACT_MIN_SOURCES:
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
        **({"region": u["ocr"][3]} if "ocr" in u else {}),
        **extra,
    )


def search(doc, q, *, suggest=False, limit=20):
    require(number(limit, 1) and limit <= 100)
    return _search_rows(doc, q, suggest=suggest, limit=limit)


def _search_rows(doc, q, *, suggest=False, limit=-1):
    """Use the complete bounded manifest for joins before truncating a result page."""
    require(label(q, 128))
    rows = []
    for key, item in doc["items"].items():
        for n, u in enumerate(item["units"]):
            if value(u):
                rows.append(
                    hit(
                        key,
                        n,
                        u,
                        value(u),
                        "reviewed"
                        if u["history"]
                        else (
                            "candidate"
                            if u["channel"] in ("ocr", "speech")
                            else "source"
                        ),
                    )
                )
    if suggest:
        for k, n, v, refs in proposals(doc):
            rows.append(
                hit(k, n, doc["items"][k]["units"][n], v, "suggestion", support=refs)
            )

    # Some OCR engines separate every CJK character. Search an alternate derived
    # string without altering the original transcript or quoting it as exact.
    def text_for_index(row):
        raw = row["text"]
        if row["channel"] == "ocr" and row["status"] == "candidate":
            compact = re.sub(r"(?<=[一-鿿ぁ-ヿ]) +(?=[一-鿿ぁ-ヿ。、！？])", "", raw)
            if compact != raw and q not in raw and q in compact:
                row["match"] = "ocr_spacing"
                return compact
        return raw

    # Same FTS5 / short literal strategy as Cognitive OS knowledge_index.
    # Ephemeral to avoid a second persistent copy of corrections.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute(
            "CREATE VIRTUAL TABLE f USING fts5(text, tokenize='trigram case_sensitive 1')"
        )
        db.executemany("INSERT INTO f VALUES(?)", ((text_for_index(r),) for r in rows))
        if len(q) < 3:
            sql, term = "instr(text,?)>0", q
        else:
            sql, term = "f MATCH ?", '"' + q.replace('"', '""') + '"'
        matches = db.execute(
            f"SELECT rowid FROM f WHERE {sql} ORDER BY rowid LIMIT ?", (term, limit)
        )
        return [rows[i - 1] for (i,) in matches]


def append_review(doc, key, n, revision, text, *, teach):
    """Apply the same edit to an authorized transaction or a disposable copy."""
    require(number(n) and number(revision) and label(text) and type(teach) is bool)
    u = doc["items"][key]["units"][n]
    require(len(u["history"]) == revision, "revision conflict")
    require(revision < 64, "review limit")
    # Removing a different recording can split this speech family. Leave
    # room for its non-teaching revision even when this item stays active.
    if teach and u["channel"] == "speech":
        require(revision + 1 < 64, "reserve last speech revision for suspension")
    u["history"].append(dict(revision=revision + 1, value=text, teach=teach))


def suspend_review(history):
    """The only operation allowed to follow a full 64th teaching grant."""
    require(1 <= len(history) <= 64 and history[-1]["teach"] is True)
    history.append(
        dict(revision=len(history) + 1, value=history[-1]["value"], teach=False)
    )


def suspend_split_speech(doc, previous):
    """An active audio family losing a bridge cannot mint extra votes.

    A removed item is never kept as hidden evidence. In the same transaction,
    append non-teaching revisions on each surviving part of a split family.
    Use membership partitions, not the incidental representative ID.
    """
    _, current = source_groups(doc)
    parts = {}
    for key, group in current.items():
        if group is not None and previous[key] is not None:
            parts.setdefault(previous[key], set()).add(group)
    changed = 0
    for key, item in doc["items"].items():
        if len(parts.get(previous[key], ())) < 2:
            continue
        for u in item["units"]:
            h = u["history"]
            if u["channel"] == "speech" and h and h[-1]["teach"]:
                suspend_review(h)
                changed += 1
    return changed


def remove_active(doc, key):
    """Also used on a private preview copy. The caller owns rollback."""
    _, before = source_groups(doc)
    item = doc["items"].pop(key)
    return item, suspend_split_speech(doc, before)


def _empty():
    return dict(
        format="cos-media-public/1",
        library=uuid.uuid4().hex,
        epoch=0,
        items={},
        denied=[],
    )


def _tables(db):
    db.executescript("""
        CREATE TABLE live(id INTEGER PRIMARY KEY CHECK(id=1), head TEXT, manifest BLOB);
        CREATE TABLE assets(sha TEXT PRIMARY KEY, data BLOB NOT NULL);
        CREATE TABLE cache(item TEXT, profile TEXT, n INTEGER, vec BLOB NOT NULL, checksum TEXT,
                            PRIMARY KEY(item,profile,n));
    """)


class _Review:
    """Shared evidence operations. Only the persistent owner has file methods."""

    def _checked(self, db):
        row = db.execute(
            "SELECT head,manifest FROM live WHERE id=1 "
            "AND typeof(manifest)='blob' AND length(manifest)<=?",
            (MAX_MANIFEST,),
        ).fetchone()
        require(row is not None, "missing or oversized manifest")
        head, raw = row
        require(
            db.execute("SELECT head,active FROM gate.authority WHERE id=1").fetchone()
            == (head, 1),
            "missing, retired or divergent authority",
        )
        doc, version = _read_version(raw)
        require(
            self.identity == doc["library"] and head == version,
            "foreign or corrupted state",
        )
        return doc

    @staticmethod
    def commit(db, doc):
        doc["epoch"] += 1
        validate(doc)
        db.execute(
            "UPDATE live SET head=?,manifest=? WHERE id=1",
            (receipt(doc), manifest_bytes(doc)),
        )
        require(
            db.execute(
                "UPDATE gate.authority SET head=? WHERE id=1 AND active=1",
                (receipt(doc),),
            ).rowcount
            == 1
        )
        return receipt(doc)

    def current(self):
        with self.transaction() as (_, doc):
            return receipt(doc)

    def find(self, q, *, suggest=False):
        with self.transaction() as (_, doc):
            return search(doc, q, suggest=suggest)

    def _ingest(self, scope, assets, blobs, **options):
        from .decode import extract, profile

        recipe = profile(assets, **options)
        with self.transaction() as (_, doc):
            old = receipt(doc)
            for k, i in doc["items"].items():
                if (
                    i["assets"] == assets
                    and i["scope"] == scope
                    and i["profile"].partition(TRACK)[0] == recipe
                ):
                    return k
            existing = {a["sha"] for i in doc["items"].values() for a in i["assets"]}
            require(
                not ({a["sha"] for a in assets} & (existing | set(doc["denied"]))),
                "duplicate or revoked",
            )
        # No transaction or write privilege while a decoder/model is working.
        track = []
        records = extract(assets, blobs, track=track, **options)
        if track:
            require(len(track) == 1)
            recipe += TRACK + track[0]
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
        with self.transaction() as (db, doc):
            append_review(doc, key, n, revision, text, teach=teach)
            return self.commit(db, doc)

    def withdraw(self, key):
        with self.transaction() as (db, doc):
            item, _ = remove_active(doc, key)
            db.execute("DELETE FROM cache WHERE item=?", (key,))
            for asset in item["assets"]:
                db.execute("DELETE FROM assets WHERE sha=?", (asset["sha"],))
                doc["denied"].append(asset["sha"])
            doc["denied"].sort()
            return self.commit(db, doc)

    @staticmethod
    def asset(db, a):
        row = db.execute(
            "SELECT data FROM assets WHERE sha=? AND typeof(data)='blob' AND length(data)=?",
            (a["sha"], a["size"]),
        ).fetchone()
        require(row is not None and digest(row[0]) == a["sha"], "corrupt asset")
        return row[0]


def file_assets(files):
    """Read only the owner's bounded local files, no callbacks from media."""
    require(1 <= len(files) <= 2)
    assets = []
    blobs = []
    for f in files:
        path = Path(f)
        kind = path.suffix[1:].lower()
        data = read(path)
        assets.append(dict(sha=digest(data), size=len(data), kind=kind))
        blobs.append(data)
    return assets, blobs


class _FileReview(_Review):
    """Explicit owner-selected inputs for disk-backed catalogs only."""

    def add(self, files, scope="public", **options):
        require(1 <= len(files) <= 2 and label(scope, 64))
        assets, blobs = file_assets(files)
        return self._ingest(scope, assets, blobs, **options)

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
            publish_file(base / "evidence.json", manifest_bytes(doc))
            inspect_bundle(base, receipt(doc))
            return receipt(doc)


class Library(_FileReview):
    """Caller holds an owner-selected root. Neither models nor media select a root."""

    _identity_file = "library.id"

    def __init__(self, root):
        self.root = path_check(root, True)
        self.db = path_check(self.root / "catalog.sqlite3")
        self.guard = path_check(self.root.with_name(self.root.name + ".head.sqlite3"))
        self.identity = read(self.root / self._identity_file, 32).decode("ascii")

    @classmethod
    def create(cls, root, *, restore=None, expected=None, _pending=False):
        if restore is not None:
            doc = inspect_bundle(restore, expected)
        else:
            doc = _empty()
        p = Path(root).absolute()
        path_check(p.parent, True)
        guard = p.with_name(p.name + ".head.sqlite3")
        require(not os.path.lexists(guard), "existing authority")
        p.mkdir(mode=0o700)
        with closing(sqlite3.connect(p / "catalog.sqlite3")) as db, db:
            _tables(db)
            for item in doc["items"].values():
                for asset in item["assets"]:
                    blob = read(Path(restore) / asset["sha"])
                    require(digest(blob) == asset["sha"])
                    db.execute("INSERT INTO assets VALUES(?,?)", (asset["sha"], blob))
            db.execute(
                "INSERT INTO live VALUES(1,?,?)", (receipt(doc), manifest_bytes(doc))
            )
        # Independent sibling checkpoint. Never copied by export or restored from data.
        with guard.open("xb"):
            pass
        with closing(sqlite3.connect(guard)) as db, db:
            db.execute(
                "CREATE TABLE authority(id INTEGER PRIMARY KEY CHECK(id=1),head TEXT,active INTEGER)"
            )
            db.execute(
                "INSERT INTO authority VALUES(1,?,?)", (receipt(doc), int(not _pending))
            )
        publish_file(p / cls._identity_file, doc["library"].encode())
        return cls(p)

    @contextmanager
    def transaction(self):
        for file in (self.db, self.guard):
            path_check(file)
            for suffix in ("-journal", "-shm", "-wal"):
                p = Path(str(file) + suffix)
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
            db.execute("ATTACH DATABASE ? AS gate", (self.guard.as_uri() + "?mode=rw",))
            for name in ("main", "gate"):
                require(
                    db.execute(f"PRAGMA {name}.journal_mode").fetchone() == ("delete",),
                    "rollback journal required",
                )
                db.execute(f"PRAGMA {name}.synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            doc = self._checked(db)
            yield db, doc

    def handover(self, destination):
        """Cold reconstruction then one atomic switch between same-volume owner labs.

        An incomplete target stays inactive. No grant to an arbitrary backup.
        """
        import tempfile

        dest = Path(destination).absolute()
        parent = path_check(dest.parent, True)
        require(
            parent.stat().st_dev == self.root.stat().st_dev
            and not dest.is_relative_to(self.root),
            "handover requires separate same-volume destination",
        )
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            folder = Path(tmp) / "copy"
            token = self.export(folder)
            next_lib = Library.create(
                dest, restore=folder, expected=token, _pending=True
            )
        with self.transaction() as (db, doc):
            require(receipt(doc) == token, "changed during handover")
            db.execute(
                "ATTACH DATABASE ? AS successor",
                (next_lib.guard.as_uri() + "?mode=rw",),
            )
            require(
                db.execute("PRAGMA successor.journal_mode").fetchone() == ("delete",)
            )
            require(
                db.execute(
                    "UPDATE gate.authority SET active=0 WHERE id=1 AND active=1 AND head=?",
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
        return next_lib
