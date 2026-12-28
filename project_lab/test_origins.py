from copy import deepcopy
import json
import os
import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest

from media_lab.audit import node_reader
from media_lab.library import independent, Library
from media_lab.portable import validate
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.project import Project, create, head


NODE = node_reader(os.environ.get("PATH", os.defpath))


class Origins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.root = self.folder / "a"
        create(self.root)
        self.a = self.add("请到", True)
        self.b = self.add("经过", True)
        self.c = self.add("下一站", False)

    def p(self):
        return Project(self.root, head(self.root))

    def add(self, label, teach=False, scope="demo"):
        file = self.folder / "public.txt"
        file.write_text(f"蓝海站\n{label}蓝海站", encoding="utf-8")
        key = self.p().add([file], scope)
        if teach:
            self.p().correct(key, 0, 0, "南海站", teach=True)
            self.p().correct(key, 1, 0, label + "南海站", teach=True)
        return key

    def hits(self):
        return [r for r in self.p().find("南海站", suggest=True) if r["item"] == self.c]

    def test_preview_and_new_independent_support(self):
        self.assertEqual(len(self.hits()), 1)
        self.assertEqual(len(self.p().propose("蓝海站")), 2)
        unchanged = head(self.root)
        old = self.p()
        result = old.relate([self.a, self.b], preview=True, term="蓝海站")
        self.assertFalse(result["committed"])
        self.assertEqual(result["exact"]["counts"]["removed"], 1)
        self.assertEqual(result["term"]["counts"]["removed"], 2)
        self.assertEqual(head(self.root), unchanged)
        old.relate([self.a, self.b])
        with self.assertRaises(ValueError):
            old.confirm("蓝海站", self.c, 0, "南海站")
        with self.assertRaises(ValueError):
            self.p().confirm("蓝海站", self.c, 0, "南海站")
        self.assertFalse(self.hits())
        self.assertFalse(self.p().propose("蓝海站"))
        d = self.add("确认", True)
        (hit,) = self.hits()
        self.assertEqual(len(hit["support"]), 2)
        self.assertIn(d, hit["support"])
        self.assertEqual(len(self.p().propose("蓝海站")), 2)
        self.p().correct(self.b, 0, 1, "反例")
        self.assertFalse(self.hits())
        self.assertFalse(self.p().propose("蓝海站"))

    def test_exclude_query_and_detach_does_not_vote(self):
        self.p().relate([self.a, self.c])
        self.assertFalse(self.hits())
        preview = self.p().separate([self.a, self.c], preview=True, term="蓝海站")
        self.assertEqual(preview["suspended"], 2)
        self.assertEqual(preview["after"]["unique"], 0)
        self.p().separate([self.a, self.c])
        self.assertEqual(
            self.p().origins(self.a)["revisions"], ["declared", "separated"]
        )
        self.assertFalse(self.hits())
        self.p().correct(self.a, 0, 2, "南海站", teach=True)
        self.assertTrue(self.hits())

    def test_pause_export_move_restore_withdraw(self):
        self.p().relate([self.a, self.b])
        dest = self.folder / "frozen"
        snapshot = self.p().export_active(dest)
        copied = Library.create(self.folder / "clone", restore=dest, expected=snapshot)
        self.assertFalse(
            [h for h in copied.find("南海站", suggest=True) if h["item"] == self.c]
        )
        self.p().trash(self.a)
        self.assertNotIn(self.a, str(self.p().origins(self.b)))
        with self.assertRaises(ValueError):
            self.p().relate([self.c, self.b])
        new = self.folder / "b"
        before = head(self.root)
        self.assertEqual(self.p().handover(new), before)
        self.root = new
        self.p().restore(self.a)
        self.assertEqual(self.p().origins(self.a)["members"], sorted([self.a, self.b]))
        self.assertFalse(self.hits())
        self.p().withdraw(self.b)
        self.assertEqual(self.p().origins(self.a)["members"], [self.a])
        self.p().relate([self.a, self.c])
        self.assertEqual(
            self.p().origins(self.a)["revisions"], ["declared", "declared"]
        )

    def test_mixed_scope_stale_subset_and_duplicate(self):
        d = self.add("另一个", scope="other")
        with self.assertRaises(ValueError):
            self.p().relate([self.a, d])
        self.p().relate([self.a, self.b])
        before = head(self.root)
        for keys in (
            [self.a, self.b],
            [self.b, self.c],
            [self.c, self.c],
            [self.a],
            ["one", "two"],
        ):
            with self.assertRaises(ValueError):
                self.p().relate(keys)
        with self.assertRaises(ValueError):
            self.p().separate([self.a, self.b, self.c])
        self.assertEqual(before, head(self.root))
        self.p().relate([self.c, self.b, self.a])
        self.assertEqual(len(self.p().origins(self.a)["members"]), 3)

    @unittest.skipUnless(NODE, "independent Node reader")
    def test_portable_group_and_incomplete_transition(self):
        from media_lab.portable import receipt, encoded

        self.p().relate([self.a, self.b])
        self.p().relate([self.a, self.b, self.c])
        expected = self.p().origins(self.a)
        dest = self.folder / "portable"
        token = self.p().export_active(dest)
        js = self.folder / "reader.mjs"
        shutil.copyfile(
            Path(__file__).resolve().parent.parent / "media_lab" / "read-export.mjs", js
        )

        def readback(v):
            return subprocess.run(
                [NODE, str(js), str(dest), v, "--origins", self.a],
                cwd=self.folder,
                capture_output=True,
                timeout=12,
            )

        valid = readback(token)
        self.assertEqual(valid.returncode, 0)
        self.assertEqual(json.loads(valid.stdout), expected)
        data = dest / "evidence.json"
        altered = json.loads(data.read_bytes())
        altered["items"][self.a]["origins"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete origin transition"):
            validate(altered)
        data.write_bytes(encoded(altered))
        invalid = readback(receipt(altered))
        self.assertEqual(invalid.returncode, 2)
        self.assertFalse(invalid.stdout)

        # Check the independent reader against an actual packed export too.
        from media_lab.portable import digest

        view = self.p()._view
        with view.transaction() as (db, doc):
            h = doc["items"][self.a]["units"][0]["history"]
            h.extend(dict(h[0], revision=i) for i in range(2, 65))
            view.commit(db, doc)
        self.p().separate([self.a, self.b, self.c])
        dest = self.folder / "compact"
        token = self.p().export_active(dest)
        data = dest / "evidence.json"
        self.assertEqual(json.loads(readback(token).stdout), self.p().origins(self.a))
        raw = json.loads(data.read_bytes())
        self.assertEqual(raw["cos"], 2)
        row = raw["items"][self.a]["units"][0]
        for invalid in ("", "\u0085", 3):
            row["history"][-1] = {"suspended": invalid}
            payload = encoded(raw)
            data.write_bytes(payload)
            result = readback(token.rsplit(".", 1)[0] + "." + digest(payload))
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)

    def test_validation(self):
        with self.p()._view.transaction() as (_, doc):
            snap = deepcopy(doc)
        for value in (
            None,
            [],
            [{}],
            [["wrong", "a" * 32]],
            [["declared", "x"]],
            [["separated", None]],
            [["display", "a" * 32]] * 2,
            [["declared", f"{n:032x}"] for n in range(65)],
        ):
            snap["items"][self.a]["origins"] = value
            with self.assertRaises(ValueError):
                validate(snap)
        snap["items"][self.a]["origins"] = [["display", "a" * 32]]
        snap["items"][self.b]["origins"] = [["declared", "a" * 32]]
        with self.assertRaises(ValueError):
            validate(snap)

    def test_separation_stops_a_full_teaching_history(self):
        self.p().relate([self.a, self.b])
        view = self.p()._view
        with view.transaction() as (db, doc):
            reviews = doc["items"][self.b]["units"][0]["history"]
            reviews.extend(dict(reviews[0], revision=i) for i in range(2, 65))
            view.commit(db, doc)
        before = head(self.root)
        planned = self.p().separate([self.a, self.b], preview=True)
        self.assertEqual(head(self.root), before)
        self.assertEqual(planned["suspended"], 4)
        self.p().separate([self.a, self.b])
        self.assertFalse(self.p().origins(self.a)["linked"])
        with self.p()._view.transaction() as (_, doc):
            h = doc["items"][self.b]["units"][0]["history"]
            self.assertEqual(h[:-1], reviews)
            self.assertEqual(h[-1], dict(revision=65, teach=False, value="南海站"))
        self.assertFalse(self.hits())

    def test_cli(self):
        def cli(*args):
            return run([str(self.root), "--expected", head(self.root), *args])

        self.assertFalse(cli("relate", self.a, self.b, "--preview")["committed"])
        self.assertTrue(cli("relate", self.a, self.b)["committed"])
        self.assertTrue(cli("origins", self.a)["linked"])
        self.assertEqual(cli("separate", self.b, self.a)["suspended"], 4)

    @unittest.skipUnless(DEPS, "public media")
    def test_source_reference(self):
        from project_lab.test_changes import film

        keys = []
        path = self.folder / "shot.mp4"
        for i in (20, 120):
            film(path, [0, 1], [i, i])
            keys.append(self.p().add([path]))
        shown = self.p().reel(keys)["display_digest"]
        old = head(self.root)
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.p().relate(keys[::-1], reference=shown)
        self.assertEqual(head(self.root), old)
        self.p().relate(keys, reference=shown)
        self.assertEqual(self.p().origins(keys[0])["revisions"], ["display"])


class AudioBridge(unittest.TestCase):
    """Different containers connect through equal PCM or a declared family."""

    def setUp(self):
        from unittest.mock import patch
        from media_lab.library import unit

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = Path(d.name).resolve()
        self.root = self.base / "lab"
        create(self.root)
        self.keys = []
        with patch("importlib.metadata.version", return_value="fixture"):
            for i, track in enumerate("112234"):
                p = self.base / "clip.wav"
                p.write_bytes(bytes([i + 1]))

                def decode(*args, a=track, track=None, **kwargs):
                    track.append(a * 64)
                    return [
                        unit("speech", "蓝海站", [0, 10, 1, 10]),
                        unit("speech", f"第{i}次蓝海站", [10, 20, 1, 10]),
                    ]

                with patch("media_lab.decode.extract", side_effect=decode):
                    self.keys.append(self.live().add([p], speech=self.base))
        self.a, self.b, self.c, self.d, self.target, self.external = self.keys
        for n in [0, 3, 5]:
            self.live().correct(self.keys[n], 0, 0, "南海站", teach=n != 5)
            self.live().correct(self.keys[n], 1, 0, f"第{n}次南海站", teach=True)
        self.live().relate([self.b, self.c])

    def live(self):
        return Project(self.root, head(self.root))

    def grants(self):
        with self.live()._view.transaction() as (_, doc):
            return {
                k: [
                    u["history"][-1]["teach"] if u["history"] else None
                    for u in item["units"]
                ]
                for k, item in doc["items"].items()
            }

    def new_votes(self):
        return [
            r
            for r in self.live().find("南海站", suggest=True)
            if r["item"] == self.target
        ]

    def test_preview_pause_restore_and_reauthorization(self):
        before = self.grants()
        self.assertFalse(self.new_votes())
        result = self.live().preview_removal(self.b, term="蓝海站")
        self.assertEqual(result["exact"]["counts"]["added"], 0)
        self.assertEqual(result["term"]["counts"]["added"], 0)
        self.assertEqual(result["suspended_speech"], 4)
        self.assertEqual(self.grants(), before)
        self.live().trash(self.b)
        after = self.grants()
        self.assertEqual(after[self.a], [False, False])
        self.assertEqual(after[self.d], [False, False])
        self.assertEqual(after[self.external], before[self.external])
        self.assertFalse(self.new_votes())
        self.live().restore(self.b)
        self.assertFalse(self.new_votes())
        self.live().withdraw(self.b)
        self.assertFalse(self.new_votes())
        for k in (self.a, self.d):
            self.live().correct(k, 0, 2, "南海站", teach=True)
        self.assertEqual(len(self.new_votes()), 1)

    def test_media_only_import_cannot_regain_a_vote_on_removal(self):
        dest = self.base / "copy"
        stamp = self.live().export_active(dest)
        copy = Library.create(self.base / "standalone", restore=dest, expected=stamp)
        copy.withdraw(self.b)
        self.assertFalse(
            [r for r in copy.find("南海站", suggest=True) if r["item"] == self.target]
        )
        with copy.transaction() as (_, doc):
            history = doc["items"][self.d]["units"][0]["history"]
            self.assertEqual([h["teach"] for h in history], [True, False])
            self.assertEqual(history[0]["value"], history[1]["value"])
        self.assertTrue(self.grants()[self.d][0])

    def test_permanent_and_explicit_separation(self):
        before = self.live()
        preview = before.separate([self.b, self.c], preview=True, term="蓝海站")
        self.assertEqual(preview["suspended"], 4)
        self.assertEqual(preview["exact"]["counts"]["added"], 0)
        actual = before.separate([self.b, self.c])
        self.assertEqual(actual["suspended"], 4)
        self.assertFalse(self.new_votes())
        self.assertEqual(self.grants()[self.external], [False, True])

    def test_active_withdrawal_is_atomic(self):
        old = self.live()
        old.withdraw(self.c)
        self.assertFalse(self.new_votes())
        with self.assertRaises(ValueError):
            old.find("南海站", suggest=True)
        self.assertEqual(self.grants()[self.a], [False, False])
        self.assertFalse(self.live().pending())

    def test_removing_non_bridge_keeps_grants(self):
        self.live().withdraw(self.target)
        self.assertEqual(self.grants()[self.a], [True, True])
        self.assertEqual(self.grants()[self.d], [True, True])

    def seed_speech_revisions(self, count):
        view = self.live()._view
        with view.transaction() as (db, doc):
            history = doc["items"][self.a]["units"][0]["history"]
            history.extend(dict(history[0], revision=i) for i in range(2, count + 1))
            view.commit(db, doc)

    def test_speech_last_revision_reserved_for_suspension(self):
        self.seed_speech_revisions(62)
        self.live().correct(self.a, 0, 62, "南海站", teach=True)
        owner = self.live()
        mark = head(self.root)
        for edit in (owner.preview, owner.correct):
            with self.assertRaisesRegex(ValueError, "reserve.*suspension"):
                edit(self.a, 0, 63, "南海站", teach=True)
            self.assertEqual(head(self.root), mark)
        self.assertEqual(owner.preview_removal(self.b)["suspended_speech"], 4)
        owner.withdraw(self.b)
        with self.live()._view.transaction() as (_, doc):
            history = doc["items"][self.a]["units"][0]["history"]
            self.assertEqual(len(history), 64)
            self.assertTrue(history[-2]["teach"])
            self.assertFalse(history[-1]["teach"])
            self.assertEqual(history[-1]["value"], "南海站")
        self.assertFalse(self.new_votes())

    def test_last_speech_edit_may_save_without_teaching(self):
        self.seed_speech_revisions(63)
        dest = self.base / "before-final-edit"
        stamp = self.live().export_active(dest)
        other = Library.create(self.base / "other", restore=dest, expected=stamp)
        with self.assertRaisesRegex(ValueError, "reserve.*suspension"):
            other.correct(self.a, 0, 63, "南海站", teach=True)
        self.assertEqual(other.current(), stamp)
        self.assertFalse(self.live().preview(self.a, 0, 63, "东海站")["committed"])
        for owner in (other, self.live()):
            owner.correct(self.a, 0, 63, "东海站")
        other.withdraw(self.b)
        self.live().trash(self.b)
        self.live().restore(self.b)
        for owner in (other, self.live()):
            self.assertTrue(owner.find("东海站"))
        self.assertEqual(self.grants()[self.a], [False, False])

    def test_legacy_full_grant_is_suspended_without_rewriting_history(self):
        from media_lab.portable import inspect_bundle, load_manifest, encoded

        self.seed_speech_revisions(64)
        owner = self.live()
        with owner._view.transaction() as (_, doc):
            old = doc["items"][self.a]["units"][0]["history"]
        mark = head(self.root)
        self.assertEqual(owner.preview_removal(self.b)["suspended_speech"], 4)
        self.assertEqual(mark, head(self.root))
        with self.assertRaisesRegex(ValueError, "review limit"):
            owner.correct(self.a, 0, 64, "南海站")
        owner.withdraw(self.b)
        dest = self.base / "export"
        stamp = self.live().export_active(dest)
        doc = inspect_bundle(dest, stamp)
        h = doc["items"][self.a]["units"][0]["history"]
        self.assertEqual(h[:-1], old)
        self.assertEqual(h[-1], dict(revision=65, teach=False, value="南海站"))
        self.assertFalse(self.new_votes())
        self.assertNotIn(self.b, doc["items"])
        wire = json.loads((dest / "evidence.json").read_bytes())
        self.assertEqual(wire["cos"], 2)
        physical = wire["items"][self.a]["units"][0]["history"]
        self.assertEqual(len(physical), 64)
        self.assertEqual(physical[-1], {"suspended": "南海站"})
        # No literal 65th row, invented payload, extra field or nonterminal code.
        for invalid in (
            h,
            old,
            [{"suspended": ""}],
            [{"suspended": 1}],
            [{"suspended": "x", "teach": True}],
            [{"suspended": "x"}, h[1]],
        ):
            wire["items"][self.a]["units"][0]["history"] = invalid
            with self.assertRaises(ValueError):
                load_manifest(encoded(wire))
        for invalid in (dict(h[-1], teach=True), dict(h[-1], value="other")):
            h[-1] = invalid
            with self.assertRaises(ValueError):
                validate(doc)
        self.assertEqual(head(self.root), stamp)

    def test_byte_full_manifest_suspends_split_grants(self):
        from unittest.mock import patch
        from media_lab.portable import encoded, manifest_bytes, load_manifest
        from media_lab import portable

        # Scale the same wire cap down so the normal CPU queue exercises it.
        view = self.live()._view
        with view.transaction() as (db, doc):
            for key in (self.a, self.d):
                for u in doc["items"][key]["units"]:
                    u["history"][0]["value"] = "海" * 1024
            doc["epoch"] = 98
            view.commit(db, doc)
        cap = len(encoded(doc))
        self.assertEqual(manifest_bytes(doc), encoded(doc))
        with patch.object(portable, "MAX_MANIFEST", cap):
            owner = self.live()
            self.assertEqual(owner.preview_removal(self.b)["suspended_speech"], 4)
            owner.trash(self.b)
            self.assertEqual(self.live().pending(), [self.b])
            self.live().restore(self.b)
            with self.live()._view.transaction() as (_, after):
                self.assertGreater(len(encoded(after)), cap)
                self.assertEqual(after["epoch"], 101)
                raw = manifest_bytes(after)
                self.assertLessEqual(len(raw), cap)
                self.assertEqual(load_manifest(raw), after)
                self.assertEqual(json.loads(raw)["cos"], 2)
                self.assertEqual(
                    portable._read_version(raw), (after, portable.receipt(after))
                )
                with self.assertRaises(ValueError):
                    portable._read_version(raw + b" ")
            self.assertEqual(self.grants()[self.a], [False, False])
            current = head(self.root)
            with self.assertRaisesRegex(ValueError, "library budget"):
                self.live().correct(self.target, 0, 0, "山" * 2048)
            self.assertEqual(head(self.root), current)

    def test_denial_list_limit_does_not_erase_or_regrant(self):
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["denied"] = [f"{i:064x}" for i in range(4096)]
            view.commit(db, doc)
        owner = self.live()
        old = head(self.root)
        grants = self.grants()
        for op in (owner.trash, owner.withdraw):
            with self.assertRaises(ValueError):
                op(self.b)
            self.assertEqual(head(self.root), old)
            self.assertEqual(self.grants(), grants)
            self.assertFalse(owner.pending())

    def test_clock_carry_cannot_spend_its_reserve(self):
        from unittest.mock import patch
        from media_lab import portable
        from media_lab.portable import encoded, load_manifest, manifest_bytes

        with self.live()._view.transaction() as (_, doc):
            doc["epoch"] = 99
            size = len(encoded(doc))
            with patch.object(portable, "MAX_MANIFEST", size):
                self.assertEqual(manifest_bytes(doc), encoded(doc))
                doc["epoch"] = 100
                compact = manifest_bytes(doc)
                self.assertLessEqual(len(compact) + 16, size)
                self.assertEqual(load_manifest(compact), doc)
                too_long = deepcopy(doc)
                too_long["items"][self.target]["units"][0]["raw"] += "x" * 10
                # This would still fit physically. It would exhaust future carries.
                with self.assertRaisesRegex(ValueError, "library budget"):
                    validate(too_long)
                doc["epoch"] = 2**62 - 1
                self.assertEqual(load_manifest(manifest_bytes(doc)), doc)
        with self.assertRaisesRegex(ValueError, "noncanonical"):
            load_manifest(compact)


class Audio(unittest.TestCase):
    def test_transitive_tracks_and_families(self):
        def src(track=None, group=None):
            data = dict(scope="sample", profile="media-extract/2:" + "a" * 64)
            if track:
                data["profile"] += "|pcm16=" + track * 64
            if group:
                data["origins"] = [["declared", group * 32]]
            return data

        doc = dict(
            items=dict(
                a=src("1"),
                b=src("1", "b"),
                c=src("2", "b"),
                d=src("2"),
                e=src("3"),
                unknown=src(),
            )
        )
        self.assertEqual(
            independent(doc, "a", "speech", ["a", "b", "c", "d", "e", "unknown"]), {"e"}
        )
        self.assertEqual(
            independent(doc, "e", "speech", ["a", "b", "c", "d", "unknown"]), {"a"}
        )
        self.assertFalse(independent(doc, "unknown", "speech", ["a", "e"]))
        self.assertEqual(
            independent(doc, "e", "subtitle", ["a", "b", "c", "d"]), {"a", "b", "d"}
        )


@unittest.skipUnless(DEPS, "public clips")
class AtomicRecording(unittest.TestCase):
    def setUp(self):
        from project_lab.test_changes import film

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "owner"
        self.start = create(self.root)
        self.owner = Project(self.root, self.start)
        other = self.base / "fixture"
        create(other)
        self.parts = []
        keys = []
        for n, level in enumerate((16, 223)):
            f = self.base / (str(n) + ".mp4")
            film(f, [0, 1, 2], [level] * 3)
            self.parts.append([f])
            keys.append(Project(other, head(other)).add([f]))
        self.digest = Project(other, head(other)).reel(keys)["display_digest"]

    def test_all_or_none_and_denial(self):
        from unittest.mock import patch

        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.owner.add_recording(self.parts[::-1], self.digest)
        self.assertEqual(self.start, head(self.root))
        with (
            patch.object(
                self.owner._view, "commit", side_effect=RuntimeError("before commit")
            ),
            self.assertRaisesRegex(RuntimeError, "before commit"),
        ):
            self.owner.add_recording(self.parts, self.digest)
        with self.owner._view.transaction() as (db, doc):
            self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone(), (0,))
            self.assertFalse(doc["items"])
        whole = self.owner.add_recording(self.parts, self.digest)
        self.assertEqual(
            int(whole["head"].split(".")[1]), int(self.start.split(".")[1]) + 1
        )
        a, b = whole["items"]
        current = Project(self.root, whole["head"])
        self.assertEqual(current.origins(a)["members"], sorted((a, b)))
        with self.assertRaisesRegex(ValueError, "duplicate or revoked"):
            current.add_recording(self.parts, self.digest)
        current.withdraw(a)
        with self.assertRaisesRegex(ValueError, "duplicate or revoked"):
            Project(self.root, head(self.root)).add_recording(self.parts, self.digest)

    def test_concurrent_revision(self):
        from unittest.mock import patch
        from project_lab.reel import play

        f = self.base / "different.txt"
        f.write_text("revision")

        def review(*args, **kwargs):
            result = play(*args, **kwargs)
            self.owner.add([f])
            return result

        with (
            patch("project_lab.reel.play", review),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.owner.add_recording(self.parts, self.digest)
        with Project(self.root, head(self.root))._view.transaction() as (db, doc):
            self.assertEqual(len(doc["items"]), 1)
            self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone(), (1,))

    def test_bad_references_and_budget(self):
        from unittest.mock import patch

        for ref in (None, False, "invalid", "a" * 63):
            with self.assertRaises(ValueError):
                self.owner.add_recording(self.parts, ref)
        with (
            patch("media_lab.portable.MAX_TOTAL", 100),
            self.assertRaisesRegex(ValueError, "budget"),
        ):
            self.owner.add_recording(self.parts, self.digest)
        with self.assertRaises(ValueError):
            self.owner.add_recording([self.parts[0], self.parts[0]], self.digest)
        self.assertEqual(self.start, head(self.root))
