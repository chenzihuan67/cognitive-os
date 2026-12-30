"""Use unmodified Cognitive OS Studio with throwaway public measurements only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from cognitive_os.private_state import state_database
from cognitive_os.studio import tools

from media_lab.pilot_fixtures import srt
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.coverage import session
from project_lab.project import Project, create, head
from project_lab.test_changes import film


class Coverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a, self.b = self.root / "a", self.root / "b"
        self.source = self.root / "name.txt"
        self.source.write_text("off limits text\nsecond line", encoding="utf-8")
        self.first_key = Project(self.a, create(self.a)).add([self.source])
        self.key = Project(self.b, create(self.b)).add([self.source])
        self.first = Project(self.a, head(self.a))
        self.second = Project(self.b, head(self.b))

    def test_same_title_reopen_and_separate_previews(self):
        with session() as queue:
            scratch = queue._config.parent
            with patch.object(tools, "api", side_effect=AssertionError("no API")):
                a = queue.submit(self.first)
                b = queue.submit(self.second)
                self.assertNotEqual(a, b)
                self.assertEqual(a, queue.submit(self.first))
                self.assertEqual(queue.state(self.first, a), "queued")
                snap = queue._app.snapshot()
                self.assertEqual(len(snap["projects"]), 2)
                self.assertEqual(len({x["title"] for x in snap["projects"]}), 1)
                self.assertEqual(len(snap["tasks"]), 2)
                with self.assertRaisesRegex(ValueError, "unrelated"):
                    queue.run(self.second, a)
                queue.run(self.first, a)
                queue.reopen()
                self.assertEqual(queue.state(self.first, a), "review")
                self.assertEqual(queue.submit(self.first), a)
                with self.assertRaisesRegex(ValueError, "repeat"):
                    queue.run(self.first, a)
                with self.assertRaisesRegex(ValueError, "accepted"):
                    queue.result(self.first, a)
                queue.accept(self.first, a)
                self.assertEqual(queue.result(self.first, a)["totals"]["units"], 2)
                with self.assertRaisesRegex(ValueError, "unrelated"):
                    queue.result(self.second, a)
                queue.cancel(self.second, b)
                with self.assertRaises(ValueError):
                    queue.run(self.second, b)
                self.assertEqual(queue.state(self.second, b), "cancelled")
            for f in scratch.rglob("*"):
                if f.is_file():
                    data = f.read_bytes()
                    for term in (
                        b"off limits",
                        b"second line",
                        b"name.txt",
                        str(self.root).encode(),
                        head(self.a).encode(),
                    ):
                        self.assertNotIn(term, data)
        self.assertFalse(scratch.exists())

    def test_selection_checks_all_members_before_any_asset_read(self):
        self.source.write_text("different project purpose", encoding="utf-8")
        other = self.first.add([self.source], "other")
        p = Project(self.a, head(self.a))
        with session() as queue:
            with patch.object(p._view, "asset", side_effect=AssertionError("payload")):
                for chosen in (
                    [],
                    None,
                    [self.first_key, other],
                    [self.first_key, "0" * 32],
                    [self.first_key, self.first_key],
                    [self.first_key] * 129,
                    [self.first_key, []],
                    self.first_key,
                ):
                    with self.assertRaises(ValueError):
                        queue.submit_selected(p, "public", chosen)
                with self.assertRaises(ValueError):
                    queue.submit_selected(p, "other", [self.first_key])
            self.assertFalse(queue._app.snapshot()["tasks"])
            with patch.object(p._view, "asset", wraps=p._view.asset) as access:
                q = queue.submit_selected(p, "public", [self.first_key])
                self.assertEqual(access.call_count, 1)
                self.assertEqual(
                    queue.submit_selected(p, "public", [self.first_key]), q
                )
                self.assertEqual(access.call_count, 1)
            self.assertNotEqual(queue.submit(p), q)
            pending = queue.submit_selected(p, "other", [other])
            self.assertNotEqual(pending, q)
            with self.assertRaises(ValueError):
                queue.run(self.second, q)
            queue.run(p, q)
            queue.reopen()
            queue.accept(p, q)
            self.assertEqual(queue.result(p, q)["active_items"], 1)
            p.withdraw(self.first_key)
            with self.assertRaisesRegex(ValueError, "stale"):
                queue.result(p, q)
            with self.assertRaises(ValueError):
                queue.submit_selected(
                    Project(self.a, head(self.a)), "public", [self.first_key]
                )
            with self.assertRaises(ValueError):
                queue.run(p, pending)
            queue.cancel(p, pending)
            self.assertEqual(queue.state(p, pending), "cancelled")

    def test_selection_identity_and_no_partial_submission(self):
        self.source.write_text("second public item", encoding="utf-8")
        other = self.first.add([self.source])
        p = Project(self.a, head(self.a))
        with session() as queue:
            items = [self.first_key, other]
            q = queue.submit_selected(p, "public", items)
            self.assertEqual(queue.submit_selected(p, "public", items[::-1]), q)
            self.assertNotEqual(queue.submit_selected(p, "public", [other]), q)
            self.assertNotEqual(queue.submit(p), q)
            self.assertEqual(len(queue._app.snapshot()["tasks"]), 3)
        args = [
            str(self.a),
            "--expected",
            head(self.a),
            "coverage-selected",
            "public",
            other,
        ]
        result = run(args)
        self.assertEqual(result["active_items"], 1)
        self.assertEqual(result["totals"]["units"], 1)
        self.assertNotIn(other, json.dumps(result))
        with session() as queue:

            def stale():
                Project(self.a, head(self.a)).trash(other)
                return False

            with patch.object(
                p._view, "asset", side_effect=AssertionError("late read")
            ):
                with self.assertRaisesRegex(ValueError, "stale"):
                    queue.submit_selected(p, "public", items, cancel=stale)
            self.assertFalse(queue._app.snapshot()["tasks"])

    def test_same_version_move_does_not_transfer_requests(self):
        self._check_transfer(recover_copy=False)

    def test_same_version_recovery_does_not_transfer_requests(self):
        self._check_transfer(recover_copy=True)

    def _check_transfer(self, *, recover_copy):
        from project_lab.recovery import recover

        dest = self.root / "other"
        key = self.first_key
        expected = head(self.a)
        with session() as q:
            accepted = q.submit_selected(self.first, "public", [key])
            q.run(self.first, accepted)
            q.accept(self.first, accepted)
            waiting = q.submit(self.first)
            if recover_copy:
                copy = self.root / "backup"
                self.first.recovery_copy(copy)
                recover(self.a, expected, copy, destination=dest)
            else:
                self.first.handover(dest)
            self.assertEqual(head(dest), expected)
            q.reopen()
            current = Project(dest, expected)
            with self.assertRaises(ValueError):
                q.result(self.first, accepted)
            for action, old in (
                (q.result, accepted),
                (q.state, accepted),
                (q.run, waiting),
                (q.cancel, waiting),
            ):
                with self.assertRaisesRegex(ValueError, "unrelated"):
                    action(current, old)
            # The original owner may still discard a pending job.
            q.cancel(self.first, waiting)
            self.assertNotEqual(q.submit(current), waiting)
            new = q.submit_selected(current, "public", [key])
            self.assertNotEqual(new, accepted)
            again = Project(dest, expected)
            self.assertEqual(q.submit_selected(again, "public", [key]), new)
            q.run(again, new)
            q.accept(current, new)
            self.assertEqual(q.result(again, new)["active_items"], 1)

    def test_count_veto_even_with_valid_studio_digest(self):
        with session() as queue:
            a = queue.submit(self.first)
            with patch.object(tools, "report", return_value=b'{"fake":12}'):
                queue.run(self.first, a)
            with self.assertRaisesRegex(ValueError, "mismatch"):
                queue.accept(self.first, a)
            self.assertEqual(queue.state(self.first, a), "review")
            queue.cancel(self.first, a)

    def test_revision_after_acceptance_blocks_previous_results(self):
        with session() as queue:
            p = self.second
            q = queue.submit(p)
            queue.run(p, q)
            queue.accept(p, q)
            self.assertEqual(queue.result(p, q)["totals"]["reviewed"], 0)
            newer = Project(self.b, p.correct(self.key, 0, 0, "revised"))
            with self.assertRaisesRegex(ValueError, "stale"):
                queue.result(p, q)
            with self.assertRaisesRegex(ValueError, "unrelated"):
                queue.result(newer, q)
            b = queue.submit(newer)
            self.assertNotEqual(q, b)
            queue.run(newer, b)
            queue.accept(newer, b)
            self.assertEqual(queue.result(newer, b)["totals"]["reviewed"], 1)
            newer.withdraw(self.key)
            with self.assertRaisesRegex(ValueError, "stale"):
                queue.result(newer, b)

    def test_withdrawal_at_return_disposes_preview(self):
        with session() as queue:
            p = self.second
            q = queue.submit(p)
            original = tools.report

            def change(raw):
                value = original(raw)
                p.withdraw(self.key)
                return value

            with (
                patch.object(tools, "report", side_effect=change),
                self.assertRaisesRegex(ValueError, "stale"),
            ):
                queue.run(p, q)
            self.assertEqual(queue.state(p, q), "cancelled")
            with self.assertRaises(ValueError):
                queue._app.result(q, preview=True)

    def test_cancel_in_progress_and_conflicting_lane(self):
        with session() as queue:
            a = queue.submit(self.first)
            b = queue.submit(self.second)
            started, release = threading.Event(), threading.Event()
            original = tools.report

            def wait(data):
                started.set()
                self.assertTrue(release.wait(10))
                return original(data)

            with (
                patch.object(tools, "report", side_effect=wait),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                task = pool.submit(queue.run, self.first, a)
                try:
                    self.assertTrue(started.wait(10))
                    with self.assertRaises(ValueError):
                        queue.run(self.second, b)
                    queue.cancel(self.first, a)
                finally:
                    release.set()
                self.assertEqual(task.result(), "cancelled")
            self.assertEqual(queue.run(self.second, b), "review")
            with self.assertRaises(ValueError):
                queue.result(self.first, a)

    def test_preparation_cancel_or_recursion_queues_nothing(self):
        with session() as queue:
            with self.assertRaisesRegex(ValueError, "cancelled"):
                queue.submit(self.first, cancel=lambda: True)
            with self.assertRaisesRegex(ValueError, "already measuring"):
                queue.submit(self.first, cancel=lambda: queue.submit(self.first))
            self.assertFalse(queue._app.snapshot()["tasks"])

    def test_confirmed_child_exit_stays_unknown_on_recovery(self):
        # Simulate process loss only inside the fresh fixture. The child has
        # already exited before we acquire Studio's exclusive recovery lease.
        code = """import os,sys
from cognitive_os.studio import Studio,tools
def stop(_):
    os._exit(19)
tools.report=stop
Studio(sys.argv[1]).run(sys.argv[2])"""
        with session() as queue:
            p = self.first
            q = queue.submit(p)
            b = queue.submit(self.second)
            config = queue._config
            child = subprocess.run(
                [sys.executable, "-B", "-c", code, str(config), q],
                timeout=30,
                cwd=Path(__file__).resolve().parents[1],
            )
            self.assertEqual(child.returncode, 19)
            path = state_database(config, "studio-session.sqlite3")
            with closing(sqlite3.connect(path, timeout=0)) as lease:
                lease.execute("BEGIN IMMEDIATE")
                queue.reopen()
                queue._app.recover()
                self.assertEqual(queue.state(p, q), "unknown")
                with self.assertRaises(ValueError):
                    queue.run(p, q)
                with self.assertRaises(ValueError):
                    queue.run(self.second, b)
                queue._app.decide(
                    q, "stopped", "Fixture worker exited with status 19 and was reaped"
                )
                self.assertEqual(queue.state(p, q), "abandoned")
                self.assertEqual(queue.run(self.second, b), "review")

    @unittest.skipUnless(DEPS, "public video wheels")
    def test_selected_scan_stops_before_audio_and_reopens_without_tasks(self):
        from media_lab import changes
        from project_lab import coverage

        clip = self.root / "sample.mp4"
        film(clip, range(36), [20, 200] * 18)
        key = self.first.add([clip])
        owner = Project(self.a, head(self.a))
        original = changes.video
        with session() as queue:
            for mode in ("cancel", "withdraw"):
                with self.subTest(mode=mode):
                    counts = []

                    def video(*args, **kwargs):
                        for row in original(*args, **kwargs):
                            counts.append(1)
                            yield row

                    def stop():
                        if len(counts) == 3:
                            if mode == "cancel":
                                return True
                            owner.withdraw(key)
                        return False

                    with (
                        patch.object(changes, "video", video),
                        patch.object(coverage, "_verify_audio") as audio,
                        self.assertRaisesRegex(
                            ValueError, "cancelled" if mode == "cancel" else "stale"
                        ),
                    ):
                        queue.submit_selected(owner, "public", [key], cancel=stop)
                    self.assertEqual(len(counts), 3)
                    audio.assert_not_called()
                    queue.reopen()
                    self.assertFalse(queue._app.snapshot()["tasks"])
            fresh = Project(self.a, head(self.a))
            new = queue.submit_selected(fresh, "public", [self.first_key])
            self.assertEqual(queue.run(fresh, new), "review")
            self.assertEqual(queue.preview(fresh, new)["totals"]["movies"], 0)
            queue.cancel(fresh, new)

    @unittest.skipUnless(DEPS, "public video wheels")
    def test_no_reuse_of_hidden_footage(self):
        clip = self.root / "clip.mp4"
        side = self.root / "cue.srt"
        film(clip, range(64), [0] * 32 + [230] * 32)
        srt(side, 100, 501, "local caption")
        key = self.first.add([clip, side])
        p = Project(self.a, head(self.a))
        visible = run([str(self.a), "--expected", head(self.a), "coverage"])
        self.assertEqual(visible["active_items"], 2)
        self.assertEqual(visible["totals"]["movies"], 1)
        self.assertEqual(visible["totals"]["decoded_frames"], 64)
        self.assertEqual(visible["totals"]["change_candidates"], 1)
        self.assertEqual(visible["totals"]["subtitles"], 1)
        p.trash(key)
        hidden = run([str(self.a), "--expected", head(self.a), "coverage"])
        self.assertEqual(hidden["active_items"], 1)
        self.assertEqual(hidden["totals"]["decoded_frames"], 0)
