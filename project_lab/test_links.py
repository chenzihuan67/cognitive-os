"""Public, explicitly linked lines and revalidation across owner actions."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.pilot_fixtures import srt
from media_lab.test_media import DEPS
from project_lab import sheet
from project_lab.__main__ import run
from project_lab.project import Project, head, create
from project_lab.test_changes import film


class Setup:
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name).resolve()
        self.root = self.base / "project"
        self.out = self.base / "review"
        create(self.root)
        self.prefix = "标题📖\r\n\r\n"
        self.line = "同一行e\u0301"
        self.d = self.text(
            self.prefix + self.line + "\r\n" + self.line + "\r\n禁止披露"
        )
        self.b = self.text("source material\nsource material")
        self.note = self.bind(1)

    def text(self, s, scope="p"):
        f = self.base / "same.txt"
        f.write_bytes(s.encode("utf-8-sig"))
        return self.live().add([f], scope)

    def live(self):
        return Project(self.root, head(self.root))

    def bind(self, n, marks=None):
        p = self.live()
        return p.bind_note("p", (self.d, n, 0), p.cite("p", marks or [(self.b, 1, 0)]))


class Links(Setup, unittest.TestCase):
    def test_two_equal_lines_choose_original_codepoint_positions(self):
        p = self.live()
        notes = [self.bind(2), self.note]
        with patch.object(p._view, "asset", wraps=p._view.asset) as assets:
            page = p.linked_notes("p", notes)
            self.assertEqual(assets.call_count, 2)
            self.assertEqual(p.linked_notes("p", notes[::-1]), page)
            self.assertEqual(assets.call_count, 4)
        a, b = page["items"]
        self.assertNotEqual(a["id"], b["id"])
        for item, start in zip(
            (a, b), (len(self.prefix), len(self.prefix + self.line) + 2)
        ):
            self.assertEqual(
                item["target"]["selector"],
                dict(
                    type="TextPositionSelector", start=start, end=start + len(self.line)
                ),
            )
            self.assertEqual(item["motivation"], "linking")
            self.assertEqual(item["body"][0]["selector"]["start"], 16)
        out = json.dumps([page, notes], ensure_ascii=False)
        for term in (self.line, "source material", "same.txt", "禁止披露"):
            self.assertNotIn(term, out)

    def test_tamper_unknown_gloss_reversed_roles_and_duplicate(self):
        p = self.live()
        bad = deepcopy(self.note)
        bad["locations"]["references"].reverse()
        new = p.cite("p", [(self.b, 0, 0), (self.d, 2, 0)])
        for invalid in (
            bad,
            dict(self.note, text="evil"),
            dict(self.note, locations=new),
            new,
            [],
            None,
        ):
            with self.assertRaises(ValueError):
                p.refresh_note("p", invalid)
        with self.assertRaises(ValueError):
            p.linked_notes("p", [self.note, self.note])
        with self.assertRaises(ValueError):
            self.bind(0, [(self.d, 1, 0)])
        with self.assertRaises(ValueError):
            p.linked_notes(
                "p",
                [
                    self.note,
                    p.bind_note("p", (self.b, 0, 0), p.cite("p", [(self.d, 0, 0)])),
                ],
            )

    def test_wrong_scope_project_and_stale_lookup(self):
        sources = self.live().lookup("p", text="source material")["sources"]
        k = self.text("foreign", "elsewhere")
        p = self.live()
        for scope in ("elsewhere", "p"):
            with self.assertRaises(ValueError):
                p.bind_note(scope, (self.d, 1, 0), p.cite("elsewhere", [(k, 0, 0)]))
        with self.assertRaises(ValueError):
            p.bind_note("p", (self.d, 1, 0), sources)
        with self.assertRaises(ValueError):
            p.linked_notes("p", [self.note])
        self.assertEqual(p.refresh_note("p", self.note), self.bind(1))
        other = self.base / "other"
        with self.assertRaises(ValueError):
            Project(other, create(other)).refresh_note("p", self.note)

    def test_source_correction_invalidates_even_another_line(self):
        self.live().correct(self.b, 0, 0, "corrected")
        with self.assertRaises(ValueError):
            self.live().refresh_note("p", self.note)
        self.assertNotEqual(self.bind(1), self.note)

    def test_draft_correction_never_reattaches_to_identical_text(self):
        self.live().correct(self.d, 1, 0, "other")
        with self.assertRaises(ValueError):
            self.live().refresh_note("p", self.note)
        with self.assertRaises(ValueError):
            self.bind(1)

    def test_transfer_trash_restoration_and_withdrawal(self):
        p = self.live()
        expected = p.linked_notes("p", [self.note])
        self.root = self.base / "moved"
        p.handover(self.root)
        with self.assertRaises(ValueError):
            p.linked_notes("p", [self.note])
        self.assertEqual(expected, self.live().linked_notes("p", [self.note]))
        self.live().trash(self.b)
        with self.assertRaises(ValueError):
            self.live().refresh_note("p", self.note)
        self.live().restore(self.b)
        with self.assertRaises(ValueError):
            self.live().linked_notes("p", [self.note])
        fresh = self.live().refresh_note("p", self.note)
        self.live().withdraw(self.d)
        with self.assertRaises(ValueError):
            self.live().refresh_note("p", fresh)

    def test_cli_bom_and_strict_keys(self):
        p = self.live()
        file = self.base / "input.json"
        file.write_bytes(json.dumps(p.cite("p", [(self.b, 1, 0)])).encode("utf-8-sig"))

        def args():
            return [str(self.root), "--expected", head(self.root)]

        got = run(args() + ["bind-note", "p", self.d, "1", "0", str(file)])
        self.assertEqual(got, self.note)
        file.write_text(json.dumps(got), encoding="utf8")
        self.assertEqual(
            run(args() + ["linked-notes", "p", str(file)]), p.linked_notes("p", [got])
        )
        self.text("new")
        self.assertEqual(run(args() + ["refresh-note", "p", str(file)]), self.bind(1))
        file.write_text('{"format":"a","format":"b"}', encoding="utf8")
        with self.assertRaises(ValueError):
            run(args() + ["refresh-note", "p", str(file)])

    def test_source_and_line_bounds(self):
        key = self.text("\n".join(map(str, range(10))))
        p = self.live()
        marks = [(key, i, 0) for i in range(9)]
        self.assertEqual(
            len(p.linked_notes("p", [self.bind(0, marks[:8])])["items"][0]["body"]), 8
        )
        with self.assertRaises(ValueError):
            self.bind(0, marks)
        for batch in [[], [self.note] * 9]:
            with self.assertRaises(ValueError):
                p.linked_notes("p", batch)


@unittest.skipUnless(DEPS, "synthetic video dependencies")
class Timed(Setup, unittest.TestCase):
    def setUp(self):
        super().setUp()
        v, sub = self.base / "test.mp4", self.base / "same.srt"
        film(v, range(16), range(16))
        srt(sub, 125, 750, "<script>unsafe</script> cue")
        self.k = self.live().add([v, sub], "p")
        self.m = (self.k, self.live().find("unsafe")[0]["unit"], 0)
        self.note = self.bind(1, [self.m])

    def test_shared_video_once_and_no_body_by_default(self):
        page = self.live().linked_notes("p", [self.note])
        self.assertEqual(
            page["items"][0]["body"][0]["selector"]["type"], "FragmentSelector"
        )
        r = self.live().note_sheet("p", [self.note, self.bind(2, [self.m])], self.out)
        self.assertEqual((r["marks"], r["decoded"]), (1, 16))
        data = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertEqual(data.count("草稿单元"), 2)
        for text in ("unsafe", self.line, self.k, self.d, "禁止披露"):
            self.assertNotIn(text, data)

    def test_html_uses_only_reviewed_draft_and_escapes_bidi(self):
        self.live().correct(self.d, 1, 0, "<img>\u202e& done")
        # pysubs2 normalizes tags on import. A review can carry literal markup.
        self.live().correct(*self.m, "<script>review</script>")
        p = self.live()
        mark = (self.k, self.m[1], 1)
        note = p.bind_note("p", (self.d, 1, 1), p.cite("p", [mark]))
        p.note_sheet("p", [note], self.out, include_text=True)
        data = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;img&gt;[U+202E]&amp; done", data)
        self.assertIn("&lt;script&gt;", data)
        for term in ("<script>", self.line, "禁止披露"):
            self.assertNotIn(term, data)

    def test_mixed_modalities_not_silently_omitted(self):
        p = self.live()
        refs = [self.m, (self.b, 0, 0)]
        note = self.bind(0, refs)
        self.assertEqual(len(p.linked_notes("p", [note])["items"][0]["body"]), 2)
        with self.assertRaises(ValueError):
            p.note_sheet("p", [note], self.out)
        with self.assertRaises(ValueError):
            p.bind_note("p", self.m, p.cite("p", [(self.b, 0, 0)]))
        self.assertFalse(self.out.exists())

    def test_revoke_draft_after_render_never_publishes(self):
        original = sheet.render

        def interrupt(*args):
            data = original(*args)
            self.live().withdraw(self.d)
            return data

        with patch.object(sheet, "render", side_effect=interrupt):
            with self.assertRaises(ValueError):
                self.live().note_sheet("p", [self.note], self.out, include_text=True)
        self.assertFalse(self.out.exists())
