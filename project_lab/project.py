"""Single-owner synthetic project. Two SQLite files reuse the existing commit gate.

The owner chooses a root and a version before a bounded operation. No project
registry, service, model or media input gets to discover neighboring roots.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import re
from uuid import uuid4

from media_lab.library import Library, _FileReview, remove_active, suspend_review
from media_lab.portable import (
    HEX,
    ID,
    MAX_MANIFEST,
    digest,
    encoded,
    label,
    pack_item,
    unpack_item,
    receipt,
    require,
    unique,
    validate,
)


class _Store(Library):
    # Do not allow the ordinary media CLI to bypass retention checks.
    _identity_file = "project.id"


def _read_retained(db, doc):
    hidden = {}
    # Bound the entire set before SQLite returns any bodies to Python.
    sizes = db.execute(
        "SELECT typeof(body),length(body) FROM retained LIMIT 129"
    ).fetchall()
    require(
        len(sizes) <= 128
        and all(t == "blob" for t, _ in sizes)
        and sum(n for _, n in sizes) <= MAX_MANIFEST,
        "retained evidence budget",
    )
    for key, body in db.execute(
        "SELECT item,body FROM retained ORDER BY item LIMIT 129"
    ):
        require(key not in doc["items"])
        item = json.loads(body, object_pairs_hook=unique)
        require(encoded(item) == body, "invalid retained evidence")
        hidden[key] = unpack_item(item)
    return hidden


def _inventory(db, combined):
    sizes = {
        a["sha"]: a["size"] for i in combined["items"].values() for a in i["assets"]
    }
    require(
        dict(db.execute("SELECT sha,length(data) FROM assets LIMIT 257")) == sizes,
        "asset inventory mismatch",
    )


def _retained(db, doc):
    """Check even a mutable or reconstructed catalog against the whole budget."""
    hidden = _read_retained(db, doc)
    _inventory(db, _combined(doc, hidden))
    return hidden


def _combined(doc, hidden):
    require(type(hidden) is dict and len(hidden) <= 128)
    reserved = set()
    for key, item in hidden.items():
        require(key not in doc["items"])
        for asset in item["assets"]:
            sha = asset["sha"]
            require(sha in doc["denied"] and sha not in reserved, "unreserved asset")
            reserved.add(sha)
    combined = dict(
        doc,
        items={**doc["items"], **hidden},
        denied=sorted(set(doc["denied"]) - reserved),
    )
    validate(combined)
    return combined


def _seal(doc, hidden, authority=None):
    if authority is None:
        return digest(encoded(["project-public/1", receipt(doc), hidden]))
    return digest(encoded(["project-public/2", authority, receipt(doc), hidden]))


@dataclass(frozen=True)
class _Gate:
    seal: str
    origin: str | None
    protected: bool

    def expected(self, doc, hidden):
        return _seal(doc, hidden, self.origin if self.protected else None)

    def verify(self, doc, hidden):
        require(
            self.seal == self.expected(doc, hidden), "retention checkpoint mismatch"
        )


def _gate(db, *, standalone=False):
    """Use the same owner check during live transactions and catalog-free recovery."""
    alias = "main" if standalone else "gate"
    columns = [r[1] for r in db.execute(f"PRAGMA {alias}.table_info(retention)")]
    # The first two experimental formats remain readable in place. Neither
    # included the origin in its content seal. Never retry v1 after a v2 error.
    require(
        columns
        in (
            ["id", "seal"],
            ["id", "seal", "review_origin"],
            ["id", "seal", "authority_id"],
        ),
        "unknown retention gate",
    )
    rows = db.execute(f"SELECT * FROM {alias}.retention LIMIT 2").fetchall()
    require(len(rows) == 1 and rows[0][0] == 1, "invalid retention gate")
    seal = rows[0][1]
    require(type(seal) is str and re.fullmatch(HEX, seal), "invalid retention seal")
    origin = None
    if len(columns) == 3:
        origin = rows[0][2]
        require(type(origin) is str and re.fullmatch(ID, origin), "invalid authority")
    return _Gate(seal, origin, columns[-1] == "authority_id")


def _plan_gate(doc, hidden, *, successor=False):
    """Mint a fresh origin locally, even if a handle must be saved before commit."""
    # Never copy this ID into an export. A legacy reader must fail its v1
    # comparison even when both the portable manifest and vectors are identical.
    alias = "successor" if successor else "gate"
    origin = uuid4().hex
    seal = _seal(doc, hidden, origin)

    def install(db):
        db.execute(
            f"CREATE TABLE {alias}.retention(id INTEGER PRIMARY KEY CHECK(id=1),"
            "seal TEXT NOT NULL, authority_id TEXT NOT NULL)"
        )
        db.execute(f"INSERT INTO {alias}.retention VALUES(1,?,?)", (seal, origin))

    return origin, install


def _create_gate(db, doc, hidden, *, successor=False):
    _, install = _plan_gate(doc, hidden, successor=successor)
    install(db)


def _check(db, doc, gate=None):
    if gate is None:
        gate = _gate(db)
    hidden = _retained(db, doc)
    gate.verify(doc, hidden)
    return hidden


def create(root):
    """An interrupted initialization is unusable. Never initialize over a project."""
    store = _Store.create(root)
    with store.transaction() as (db, doc):
        db.execute("CREATE TABLE retained(item TEXT PRIMARY KEY, body BLOB NOT NULL)")
        _create_gate(db, doc, {})
    return head(root)


def head(root):
    """Owner observation, not an authentication token or a grant to another process."""
    with _Store(root).transaction() as (db, doc):
        _check(db, doc)
        return receipt(doc)


class _View(_FileReview):
    def __init__(self, store, expected):
        self._store = store
        self.root = store.root
        self.expected = expected
        with self._snapshot() as (_, _, gate):
            self.authority = (gate.origin, gate.protected)

    @contextmanager
    def _snapshot(self):
        with self._store.transaction() as (db, doc):
            require(self.expected == receipt(doc), "wrong project or stale revision")
            gate = _gate(db)
            # This transaction just validated the canonical active catalog.
            # Before exposing it, only paused items can change its joint budget.
            hidden = _read_retained(db, doc)
            _inventory(db, _combined(doc, hidden) if hidden else doc)
            gate.verify(doc, hidden)
            yield db, doc, gate

    @contextmanager
    def transaction(self):
        with self._snapshot() as (db, doc, gate):
            require(self.authority == (gate.origin, gate.protected), "stale authority")
            yield db, doc

    @staticmethod
    def commit(db, doc):
        token = Library.commit(db, doc)
        seal = _gate(db).expected(doc, _retained(db, doc))
        require(
            db.execute("UPDATE gate.retention SET seal=? WHERE id=1", (seal,)).rowcount
            == 1
        )
        return token


class Project:
    """Version-bound owner API. Reopen explicitly after any persistent change."""

    def __init__(self, root, expected):
        require(label(expected, 128), "expected version required")
        self._view = _View(_Store(root), expected)

    def add(
        self,
        files,
        scope="public",
        *,
        speech=None,
        speech_model_id=None,
        scene_marks=False,
    ):
        """The media loader rechecks the bound version after decoding."""
        self._view.current()
        return self._view.add(
            files,
            scope=scope,
            speech=speech,
            speech_model_id=speech_model_id,
            scene_marks=scene_marks,
        )

    def speech_context(self, scope, key, start, stop, folder, *, lead=24000):
        from .speech_context import review

        return review(self._view, scope, key, start, stop, folder, lead=lead)

    def review_queue(self, scope, terms=(), *, offset=0, limit=20):
        from .review import pending

        return pending(self._view, scope, terms, offset=offset, limit=limit)

    def review_evidence(self, scope, terms, page, index, *, offset=0, limit=20,
                        source_offset=0, source_limit=8):
        from .review import evidence

        return evidence(self._view, scope, terms, page, index, offset=offset, limit=limit,
                        source_offset=source_offset, source_limit=source_limit)

    def review_picks(
        self, scope, terms, page, picks, *, offset=0, limit=20, apply=False
    ):
        from .review import decide

        return decide(
            self._view,
            scope,
            terms,
            page,
            picks,
            offset=offset,
            limit=limit,
            apply=apply,
        )

    def propose(self, term):
        from media_lab.transfer import propose_term

        return propose_term(self._view, term)

    def confirm(self, term, key, unit, text):
        from media_lab.transfer import confirm

        return confirm(self._view, term, key, unit, text, expected=self._view.expected)

    def add_recording(self, parts, reference, *, scope="public"):
        from .origins import add_recording

        return add_recording(self._view, parts, reference, scope)

    def traces(
        self,
        keys,
        queries,
        *,
        reference=None,
        pcm_proof=False,
        pcm_reference=None,
        threshold=10,
        window=None,
        pulse_origin=None,
        allow_full_decode=False,
    ):
        from .traces import run

        return run(
            self._view,
            keys,
            queries,
            reference=reference,
            pcm_proof=pcm_proof,
            pcm_reference=pcm_reference,
            threshold=threshold,
            window=window,
            pulse_origin=pulse_origin,
            allow_full_decode=allow_full_decode,
        )

    def bracket(self, key, first, last):
        from .brackets import inspect

        return inspect(self._view, key, first, last)

    def point(self, key, start, x, y, *, steps=120):
        from .points import inspect

        return inspect(self._view, key, start, x, y, steps=steps)

    def regions(self, key, start_ms, end_ms):
        from .regions import inspect

        return inspect(self._view, key, start_ms, end_ms)

    def action(
        self, key, start_ms, end_ms, task, make_model, *, peaks=False, make_sound=None
    ):
        from . import action, action_audio

        require(type(peaks) is bool)
        audio = peaks or make_sound is not None
        require(not audio or task in action_audio.SUPPORTED)
        result = action.review(self._view, key, start_ms, end_ms, task, make_model)
        return action_audio.review(self._view, result, make_sound) if audio else result

    def overlap(self, first, second, *, positions=None):
        from .overlap import review

        return review(self._view, first, second, positions=positions)

    def origins(self, key):
        from .origins import describe

        return describe(self._view, key)

    def relate(self, keys, *, reference=None, preview=False, term=None):
        from .origins import change

        return change(self._view, keys, reference=reference, preview=preview, term=term)

    def separate(self, keys, *, preview=False, term=None):
        from .origins import change

        return change(self._view, keys, split=True, preview=preview, term=term)

    def bind_note(self, scope, mark, packet):
        from .links import bind

        return bind(self._view, scope, mark, packet)

    def refresh_note(self, scope, note):
        from .links import refresh

        return refresh(self._view, scope, note)

    def linked_notes(self, scope, notes):
        from .links import page

        return page(self._view, scope, notes)

    def note_sheet(
        self, scope, notes, destination, *, include_text=False, neighbors=False
    ):
        from .links import export

        return export(
            self._view,
            scope,
            notes,
            destination,
            include_text=include_text,
            neighbors=neighbors,
        )

    def cite(self, scope, marks):
        from .citations import issue

        return issue(self._view, scope, marks)

    def resolve(self, scope, packet, *, include_text=False):
        from .citations import resolve

        return resolve(self._view, scope, packet, include_text=include_text)

    def refresh_citations(self, scope, packet):
        from .citations import refresh

        return refresh(self._view, scope, packet)

    def screen(self, key, n, language, data):
        from media_lab.screen import read_screen

        return read_screen(self._view, key, n, language, data)

    def lookup(self, scope, *, text=None, sample=None, profile=None, offset=0, limit=8):
        from .retrieval import lookup

        return lookup(
            self._view,
            scope,
            text=text,
            sample=sample,
            profile=profile,
            offset=offset,
            limit=limit,
        )

    def find(self, text, *, suggest=False):
        return self._view.find(text, suggest=suggest)

    def correct(self, key, unit, revision, text, *, teach=False):
        return self._view.correct(key, unit, revision, text, teach=teach)

    def teaching_grants(self, scope, *, offset=0, limit=20):
        from .teaching import grants

        return grants(self._view, scope, offset=offset, limit=limit)

    def stop_teaching(self, scope, key, unit, revision, *, term=None, confirm=None):
        from .teaching import stop

        return stop(self._view, scope, key, unit, revision, term=term, confirm=confirm)

    def preview(self, key, unit, revision, text, *, teach=False, term=None):
        from .impact import preview

        return preview(self._view, key, edit=(unit, revision, text, teach), term=term)

    def preview_removal(self, key, *, term=None):
        from .impact import preview

        return preview(self._view, key, edit=None, term=term)

    def sheet(self, destination, marks, *, include_text=False, neighbors=False):
        from .sheet import export

        return export(
            self._view,
            destination,
            marks,
            include_text=include_text,
            neighbors=neighbors,
        )

    def marker(self, key, unit, revision, *, include_text=False):
        from media_lab.marker import marker

        return marker(self._view, key, unit, revision, include_text=include_text)

    def align(
        self, key, channel, text, *, unit=None, revision=None, context_ms=1000, limit=16
    ):
        from media_lab.align import align

        return align(
            self._view,
            key,
            channel,
            text,
            unit=unit,
            revision=revision,
            context_ms=context_ms,
            limit=limit,
        )

    def reel(
        self,
        keys,
        *,
        reference=None,
        pcm_proof=False,
        pcm_reference=None,
        cues=None,
        window=None,
        threshold=10,
        offset=0,
        limit=32,
        repeats=False,
    ):
        from .reel import play

        return play(
            self._view,
            keys,
            reference=reference,
            pcm_proof=pcm_proof,
            pcm_reference=pcm_reference,
            cues=cues,
            window=window,
            threshold=threshold,
            offset=offset,
            limit=limit,
            repeats=repeats,
        )

    def reel_otio(self, keys, *, reference=None, round_us=False):
        from .reel_otio import timeline

        return timeline(self._view, keys, reference=reference, round_us=round_us)

    def impacts(self, key, *, model=None, offset=0, limit=32):
        from media_lab.impacts import inspect

        return inspect(self._view, key, model=model, offset=offset, limit=limit)

    def camera(self, key):
        from media_lab.camera import inspect

        return inspect(self._view, key)

    def changes(self, key, *, threshold=10, offset=0, limit=32):
        from media_lab.changes import inspect

        return inspect(self._view, key, threshold=threshold, offset=offset, limit=limit)

    def timeline(self, key, questions, *, suggest=False):
        from media_lab.locate import timeline

        return timeline(
            self._view, key, questions, suggest=suggest, expected=self._view.expected
        )

    def index(self, encoder, *, limit=1024, cancel=lambda: False):
        """An owner-selected encoder sees decoded images, never the project store."""
        from .indexes import build

        return build(self._view, encoder, limit=limit, cancel=cancel)

    def rank(self, encoder, query, *, limit=5, after=None, window=8):
        from media_lab.vision import rank

        return rank(
            self._view, encoder, query=query, limit=limit, after=after, window=window
        )

    def contrast(self, key, encoder, terms, *, margin=0.015):
        from media_lab.sequence import contrast

        return contrast(self._view, key, encoder, terms, margin=margin)

    def transition(self, key, first, last, encoder, examples, *, preview=False):
        from .transitions import suggest

        return suggest(self._view, encoder, key, first, last, examples, preview=preview)

    def visual_lesson(self, key, unit, encoder, examples):
        from .visual import suggest

        return suggest(self._view, encoder, key, unit, examples)

    def contrast_examples(self, key, encoder, examples, *, margin=0.05):
        from media_lab.sequence import contrast_examples

        return contrast_examples(self._view, key, encoder, examples, margin=margin)

    def lesson_effects(self, profile, examples, cases):
        from .growth import inspect

        return inspect(self._view, profile, examples, cases)

    def event_frames(
        self,
        scope,
        key,
        events,
        *,
        allow_full_decode=False,
        expires=None,
        pcm_proof=False,
        pcm_reference=None,
        expected_binding=None,
        cancel=lambda: False,
    ):
        from .event_frames import check

        return check(
            self._view,
            scope,
            key,
            events,
            allow_full_decode=allow_full_decode,
            expires=expires,
            pcm_proof=pcm_proof,
            pcm_reference=pcm_reference,
            expected_binding=expected_binding,
            cancel=cancel,
        )

    def event_lessons(
        self,
        scope,
        key,
        events,
        baseline,
        candidate,
        examples,
        *,
        allow_full_decode=False,
        expires=None,
        allow_local_encode=False,
        challenges=None,
        cross_sample=False,
        expected_binding=None,
        cancel=lambda: False,
    ):
        """Review complete event frames with two trusted local encoder objects."""
        from .event_review import suggest

        return suggest(
            self._view,
            scope,
            key,
            events,
            (baseline, candidate),
            examples,
            allow_full_decode=allow_full_decode,
            expires=expires,
            allow_local_encode=allow_local_encode,
            challenges=challenges,
            cross_sample=cross_sample,
            expected_binding=expected_binding,
            cancel=cancel,
        )

    def preview_scene_lessons(
        self,
        scope,
        baseline,
        candidate,
        examples,
        additions,
        cases,
        *,
        allow_full_decode=False,
        strict_frames=False,
        expires=None,
        expected_binding=None,
        cancel=lambda: False,
    ):
        """Compare selected teaching sets before using them. No changes are saved."""
        from .lesson_preview import preview

        return preview(
            self._view,
            scope,
            baseline,
            candidate,
            examples,
            additions,
            cases,
            allow_full_decode=allow_full_decode,
            strict_frames=strict_frames,
            expires=expires,
            expected_binding=expected_binding,
            cancel=cancel,
        )

    def scene_lessons(
        self,
        scope,
        baseline,
        candidate,
        examples,
        targets,
        *,
        expected_binding=None,
        strict_frames=False,
        cross_sample=False,
    ):
        from .scenes import suggest

        return suggest(
            self._view,
            scope,
            baseline,
            candidate,
            examples,
            targets,
            expected_binding=expected_binding,
            strict_frames=strict_frames,
            cross_sample=cross_sample,
        )

    def guard_lessons(self, baseline, candidate, examples, negatives, targets):
        """Compare active examples to explicitly selected out-of-scope observations."""
        from .guard import suggest

        return suggest(self._view, baseline, candidate, examples, negatives, targets)

    def agree_lessons(self, baseline, candidate, examples, targets):
        """Suggest only when both selected cached profiles independently clear every gate."""
        from .rehearsal import agree

        return agree(self._view, baseline, candidate, examples, targets)

    def compare_lessons(self, baseline, candidate, examples, cases):
        from .rehearsal import compare

        return compare(self._view, baseline, candidate, examples, cases)

    def indexes(self):
        from .indexes import inspect

        return inspect(self._view)

    def plan_retirement(self, ident, inventory):
        from .indexes import plan_retirement

        return plan_retirement(self._view, ident, inventory)

    def retire_index(self, ident, inventory, *, binding=None):
        from .indexes import retire

        return retire(self._view, ident, inventory, binding=binding)

    def drop_index(self, encoder):
        from .indexes import drop

        return drop(self._view, encoder)

    def export_active(self, folder):
        """Explicit plaintext copy. No retained assets, model vectors or authority."""
        return self._view.export(folder)

    def recovery_copy(self, destination, *, include_paused=False):
        from .recovery import save

        return save(self._view, destination, include_paused=include_paused)

    def handover(self, destination):
        from .move import move

        return move(self._view, destination)

    def pending(self):
        """Only opaque local item IDs. No retained text, titles, snippets or paths."""
        with self._view.transaction() as (db, _):
            return [k for (k,) in db.execute("SELECT item FROM retained ORDER BY item")]

    def trash(self, key):
        """Pause all uses, including new imports with the same asset digests."""
        with self._view.transaction() as (db, doc):
            item, _ = remove_active(doc, key)
            for asset in item["assets"]:
                self._view.asset(db, asset)
                doc["denied"].append(asset["sha"])
            doc["denied"].sort()
            db.execute("DELETE FROM cache WHERE item=?", (key,))
            # Append the loss of teaching permission without changing the audit
            # trail. Budget or history overflow rolls back the entire move.
            for u in item["units"]:
                history = u["history"]
                if history and history[-1]["teach"]:
                    suspend_review(history)
            db.execute(
                "INSERT INTO retained VALUES(?,?)", (key, encoded(pack_item(item)))
            )
            return self._view.commit(db, doc)

    def restore(self, key):
        """Restore to the same project and item ID. Never restore teaching grants."""
        with self._view.transaction() as (db, doc):
            item = _retained(db, doc)[key]
            for asset in item["assets"]:
                self._view.asset(db, asset)
                doc["denied"].remove(asset["sha"])
            doc["items"][key] = item
            db.execute("DELETE FROM retained WHERE item=?", (key,))
            return self._view.commit(db, doc)

    def withdraw(self, key):
        """Permanently veto this project's exact hashes. No claim of physical erasure."""
        with self._view.transaction() as (db, doc):
            if key in doc["items"]:
                item, _ = remove_active(doc, key)
                doc["denied"].extend(a["sha"] for a in item["assets"])
                doc["denied"].sort()
            else:
                item = _retained(db, doc)[key]
                db.execute("DELETE FROM retained WHERE item=?", (key,))
            db.execute("DELETE FROM cache WHERE item=?", (key,))
            for asset in item["assets"]:
                require(
                    db.execute(
                        "DELETE FROM assets WHERE sha=?", (asset["sha"],)
                    ).rowcount
                    == 1
                )
            return self._view.commit(db, doc)
