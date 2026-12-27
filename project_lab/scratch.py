"""Disposable, single-owner study of public examples. No automatic teaching or export.

A pending interpretation lives only as a reference. Every read recomputes the rule
and its supports. Source changes invalidate outstanding references.
"""

from contextlib import closing, contextmanager
import sqlite3

from media_lab.portable import digest, encoded, label, number, require
from media_lab.transient import _Session
from . import citations, review


class _Desk:
    def __init__(self, db, purpose):
        self._scope = purpose
        self._store = _Session(db)
        self._closed = False
        self._memory_only()

    @property
    def current(self):
        require(not self._closed, "session closed")
        return self._store.current()

    def _check(self, expected):
        # The connection is private to this thread. Recheck before each operation.
        require(type(expected) is str and self.current == expected, "stale session")

    def add(self, kind, data, *, expected, subtitles=None):
        """Only a bounded, explicit bytes snapshot. No paths, lazy streams or URLs."""
        self._check(expected)
        require(
            type(kind) is str and kind in {"txt", "png", "jpg", "jpeg", "mp4", "mov"}
        )
        require(type(data) is bytes and 0 < len(data) <= 4 << 20)
        inputs = [(kind, data)]
        if subtitles is not None:
            require(
                kind in ("mp4", "mov")
                and type(subtitles) is bytes
                and 0 < len(subtitles) <= 65536
            )
            inputs.append(("srt", subtitles))
        with self._store.transaction() as (_, doc):
            used = sum(a["size"] for i in doc["items"].values() for a in i["assets"])
            require(
                len(doc["items"]) < 24
                and used + sum(len(b) for _, b in inputs) <= 16 << 20
            )
        assets = [dict(kind=k, size=len(b), sha=digest(b)) for k, b in inputs]
        return self._store._ingest(self._scope, assets, [b for _, b in inputs])

    def edit(self, key, unit, revision, text, *, expected, teach=False):
        """An independent owner edit. There is deliberately no bulk confirmation."""
        self._check(expected)
        require(type(key) is str)
        return self._store.correct(key, unit, revision, text, teach=teach)

    def withdraw(self, key, *, expected):
        self._check(expected)
        require(type(key) is str)
        return self._store.withdraw(key)

    def find(self, text, *, expected):
        self._check(expected)
        require(type(text) is str)
        return self._store.find(text)

    def sources(self, marks, *, expected):
        self._check(expected)
        return citations.issue(self._store, self._scope, marks)

    def locate(self, packet, *, expected):
        self._check(expected)
        return citations.resolve(self._store, self._scope, packet)

    def candidates(self, terms=(), *, expected, offset=0):
        """Bounded, text-free inventory of proposed changes, including disagreements."""
        self._check(expected)
        page = review.pending(self._store, self._scope, terms, offset=offset)
        return dict(
            page=page["page"],
            counts=page["counts"],
            more=page["more"],
            rows=[
                dict(item=r["item"], unit=r["unit"], status=r["status"])
                for r in page["rows"]
            ],
        )

    def inspect(self, terms, page, index, *, expected, offset=0):
        """Resolve one current suggestion with citations to every supporting unit."""
        self._check(expected)
        require(type(page) is str and number(index) and index < 20)
        result = review.pending(self._store, self._scope, terms, offset=offset)
        require(
            page == result["page"] and index < len(result["rows"]),
            "wrong proposal page",
        )
        row = result["rows"][index]
        require(len(row["alternatives"]) == 1, "conflicting alternatives")
        answer = row["alternatives"][0]
        refs = sorted(
            {tuple(ref) for rule in answer["evidence"] for ref in rule["support"]}
        )
        packet = self.sources([(row["item"], row["unit"], 0), *refs], expected=expected)
        return dict(
            text=answer["text"], sources=packet, committed=False, teaching_grants=0
        )

    def _finish(self):
        self._closed = True
        self._memory_only()

    def _memory_only(self):
        with self._store.transaction() as (db, _):
            require(
                all(name == "" for _, _, name in db.execute("PRAGMA database_list"))
            )
            require(db.execute("PRAGMA temp_store").fetchone() == (2,))
            require(db.execute("PRAGMA secure_delete").fetchone() == (1,))


@contextmanager
def temporary(purpose):
    """Open one memory database. Never reconnect it or accept an alternate database URI."""
    require(label(purpose, 64))
    with closing(sqlite3.connect(":memory:")) as db:
        desk = _Desk(db, purpose)
        try:
            yield desk
        finally:
            desk._finish()


def expected(first):
    require(type(first) is bool)
    return dict(first=first, evidence=3, stale_blocked=2, untaught=True, closed=True)


def exercise(tag):
    """Two synthetic conventions over the same text in isolated disposable contexts."""
    require(type(tag) is bytes and tag in (b"first", b"second"))
    first = tag == b"first"
    teacher = "North" if first else "South"
    term = "Echo"
    with temporary("test") as book:
        keys = []
        for n, text in enumerate(("next Echo", "Echo station", "near Echo")):
            k = book.add("txt", text.encode(), expected=book.current)
            keys.append(k)
            if n < 2:
                book.edit(
                    k,
                    0,
                    0,
                    text.replace(term, teacher),
                    expected=book.current,
                    teach=True,
                )
        stamp = book.current
        page = book.candidates([term], expected=stamp)
        require(len(page["rows"]) == 1 and page["rows"][0]["item"] == keys[-1])
        require(teacher.encode() not in encoded(page))
        answer = book.inspect([term], page["page"], 0, expected=stamp)
        require(
            answer["text"] == "near " + teacher
            and not answer["committed"]
            and answer["teaching_grants"] == 0
        )
        sources = book.locate(answer["sources"], expected=stamp)
        require(
            len(sources["items"]) == 3
            and not any("body" in a for a in sources["items"])
        )
        require(not book.find(answer["text"], expected=stamp))
        book.withdraw(keys[0], expected=stamp)
        failures = 0
        for op in (
            lambda: book.locate(answer["sources"], expected=book.current),
            lambda: book.inspect([term], page["page"], 0, expected=book.current),
        ):
            try:
                op()
            except ValueError:
                failures += 1
        require(
            failures == 2 and not book.candidates([term], expected=book.current)["rows"]
        )
        for key in keys[1:]:
            book.withdraw(key, expected=book.current)
        with book._store.transaction() as (db, doc):
            require(
                not doc["items"]
                and db.execute("SELECT count(*) FROM assets").fetchone() == (0,)
            )
    try:
        _ = book.current
    except ValueError:
        pass
    else:
        raise ValueError("expired session still readable")
    return dict(
        first=answer["text"] == "near North",
        evidence=len(sources["items"]),
        stale_blocked=failures,
        untaught=not answer["committed"],
        closed=book._closed,
    )
