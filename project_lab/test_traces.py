"""Repeated subtitle, reviewed picture and adjacent-change events on a shared source pass."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import traces, reel
from project_lab.project import Project, head, create
from project_lab.test_changes import film
from project_lab.__main__ import run


A = ("subtitle", "once")
B = ("subtitle", "twice")
CUT = ("change", "any")
PEAK = ("pulse", "any")


class Rules(unittest.TestCase):
    def test_strict_options(self):
        for arg in [
            dict(cues=[A]),
            dict(cues=[A] * 7),
            dict(cues=[A, B], overlap=True),
            dict(cues=[A, CUT], overlap=1),
            dict(cues=[A, CUT], overlap=True, gaps=[(1, 2)]),
            dict(cues=[A, B], gaps=[(True, 3)]),
            dict(cues=[A, B], gaps=[(-1, 3)]),
            dict(cues=[A, B], gaps=[(4, 3)]),
            dict(cues=[A, B], gaps=[]),
            dict(cues=[A, B], limit=0),
            dict(cues=[A, B], offset=-1),
            dict(cues=[A, B], extra=True),
            dict(cues=[A, ("change", "custom")]),
            dict(cues=[("system", "open"), A]),
        ]:
            with self.assertRaises(ValueError):
                traces._rule(arg)


@unittest.skipUnless(DEPS, "video test dependencies")
class Timeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "temp"
        create(self.root)
        self.keys = [self.add(i) for i in (1, 2)]
        self.owner = self.live()

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, n, scope="public"):
        video = self.base / "moving.mp4"
        film(
            video,
            range(16),
            [22 + n] * 4 + [218 + n] * 4 + [32 + n] * 4 + [176 + n] * 4,
        )
        subs = self.base / "cues.srt"
        subs.write_text(f"""1
00:00:00,000 --> 00:00:00,125
once

2
00:00:00,240 --> 00:00:00,438
twice

3
00:00:00,560 --> 00:00:00,750
once

4
00:00:00,920 --> 00:00:01,000
end{n}
""")
        return self.live().add([video, subs], scope)

    def test_batch_joint_edges_and_playback_seam(self):
        with patch.object(reel, "video", wraps=reel.video) as calls:
            out = self.owner.traces(
                self.keys,
                [
                    dict(cues=[A, A]),
                    dict(cues=[B, CUT], overlap=True),
                    dict(cues=[A, B, A], gaps=[(115, 115), (122, 122)]),
                    dict(cues=[("subtitle", "end1"), A], gaps=[(0, 0)]),
                    dict(cues=[CUT, CUT]),
                ],
            )
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(out["excluded_seam_changes"], 1)
        self.assertEqual(out["decoded"], 32)
        self.assertEqual(
            [r["total"] for r in out["results"]], ["6", "2", "2", "1", "15"]
        )
        path = out["results"][1]["matches"][1]
        self.assertEqual(path[0]["frames"], dict(first=19, last=23, count=5))
        self.assertEqual(path[1]["frames"]["first"], 20)
        self.assertEqual(path[1]["status"], "candidate")
        self.assertEqual(out["results"][3]["status"], "unique")
        self.assertFalse(out["capture_continuity_verified"])
        self.assertEqual(
            self.owner.reel(self.keys)["display_digest"], out["display_digest"]
        )
        with self.assertRaises(ValueError):
            self.owner.traces(
                self.keys[::-1], [dict(cues=[A, B])], reference=out["display_digest"]
            )

    def test_cli_paging_and_restricted_window(self):
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "trace",
            *self.keys,
            "--cue",
            *A,
            "--cue",
            *A,
        ]
        rows = run(args)["results"][0]
        got = []
        for i in (0, 2, 4, 6):
            p = run(args + ["--offset", str(i), "--limit", "2"])["results"][0]
            self.assertEqual(p["binding"], rows["binding"])
            got.extend(p["matches"])
            self.assertEqual(p["more"], i < 4)
        self.assertEqual(got, rows["matches"])
        q = run(args + ["--window", "0", "750", "1000"])["results"][0]
        self.assertEqual(q["total"], "1")
        self.assertNotEqual(rows["binding"], q["binding"])
        self.assertEqual(
            run(args + ["--window", "0", "749", "1000"])["results"][0]["total"], "0"
        )
        before = self.owner.traces(
            self.keys[:1], [dict(cues=[CUT, A])], window=[4, 8, 16]
        )
        self.assertEqual(before["results"][0]["candidates"], [0, 0])

    def test_review_and_revoke_no_guess(self):
        k = self.keys[0]
        self.owner.correct(k, 0, 0, "card")
        new = self.live()
        q = [dict(cues=[("frame", "card"), B])]
        item = new.traces([k], q)["results"][0]["matches"][0][0]
        self.assertEqual(
            (item["unit"], item["revision"], item["status"]), (0, 1, "reviewed")
        )
        new.correct(k, 0, 1, "changed")
        self.assertEqual(self.live().traces([k], q)["results"][0]["status"], "none")
        with self.assertRaises(ValueError):
            new.traces([k], q)
        self.live().trash(k)
        with self.assertRaises(KeyError):
            self.live().traces([k], q)

    def test_midflight_edit(self):
        original = traces.page

        def interrupt(*a):
            self.live().correct(self.keys[0], 0, 0, "stale")
            return original(*a)

        with (
            patch.object(traces, "page", side_effect=interrupt),
            self.assertRaises(ValueError),
        ):
            self.owner.traces(self.keys, [dict(cues=[A, B])])

    def test_scope_duplicate_clock_audio_and_window(self):
        other = self.add(3, scope="other")
        p = self.live()
        q = [dict(cues=[A, B])]
        for keys in (self.keys + [other], self.keys * 2, [], self.keys * 7):
            with self.assertRaises(ValueError):
                p.traces(keys, q)
        for window in ((0, 3, 1), (0, 1, 0), (-1, 2, 1), (1, 1, 1)):
            with self.assertRaises(ValueError):
                p.traces(self.keys, q, window=window)
        with self.assertRaises(ValueError):
            p.traces(self.keys, [dict(cues=[A, PEAK])])
        with self.assertRaises(ValueError):
            p.traces(self.keys, q * 9)
