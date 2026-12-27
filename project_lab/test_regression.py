import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_lab import regression as r


def example():
    counts = dict(
        format="unittest", passed=7, failed=0, total=8, skipped=1, expected_or_todo=0
    )
    return dict(
        completed=2,
        reopened=True,
        temporary_removed=True,
        model_calls=0,
        suite=dict(status="ok", counts=counts),
    )


class Batches(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_complete_partition(self):
        self.assertEqual(len(r.binding()), 64)
        names = ["test_" + c + ".py" for c in "azglsvqr"]
        self.assertEqual(sorted(sum(r.groups(names), [])), sorted(names))
        for unexpected in ("test.py", "test_0.py", names[0]):
            with self.assertRaises(ValueError):
                r.groups(names + [unexpected])

    def test_optional_signal_solver_version_invalidates_cached_skips(self):
        original = r.version

        def unavailable(name):
            if name == "scipy":
                raise r.PackageNotFoundError(name)
            return original(name)

        with patch.object(r, "version", side_effect=unavailable):
            before = r.binding()
        with patch.object(
            r,
            "version",
            side_effect=lambda n: "1.18.1" if n == "scipy" else original(n),
        ):
            self.assertNotEqual(before, r.binding())

    def test_resume_after_interruption_and_no_repeat(self):
        with (
            patch.object(r, "binding", return_value="a"),
            patch.object(
                r.audit, "run", side_effect=[example(), KeyboardInterrupt()]
            ) as run,
        ):
            with self.assertRaises(KeyboardInterrupt):
                r.run(self.root)
            self.assertEqual(run.call_count, 2)
        with (
            patch.object(r, "binding", return_value="a"),
            patch.object(r.audit, "run", return_value=example()) as run,
        ):
            partial = r.run(self.root, limit=1)
            self.assertEqual(
                (partial["reused"], partial["ran"], partial["complete"]), (1, 1, False)
            )
            final = r.run(self.root)
            self.assertTrue(final["complete"])
            self.assertEqual(final["totals"]["skipped"], 4)
            self.assertEqual(r.run(self.root)["ran"], 0)
            self.assertEqual(run.call_count, 3)

    def test_simultaneous_reopen_fails_and_stale_inputs_refused(self):
        def compete(*a, **kw):
            with self.assertRaises(sqlite3.OperationalError):
                r.run(self.root)
            return example()

        with (
            patch.object(r, "binding", return_value="a"),
            patch.object(r.audit, "run", side_effect=compete),
        ):
            self.assertEqual(r.run(self.root, 1)["ran"], 1)
        with (
            patch.object(r, "binding", return_value="b"),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            r.run(self.root, 1)

    def test_tamper_and_rejected_results(self):
        with patch.object(r, "binding", return_value="a"):
            with (
                patch.object(
                    r.audit, "run", return_value=dict(example(), model_calls=1)
                ),
                self.assertRaises(ValueError),
            ):
                r.run(self.root, 1)
            with patch.object(r.audit, "run", return_value=example()):
                self.assertEqual(r.run(self.root, 1)["reused"], 0)
            with r.closing(sqlite3.connect(self.root / "regression.sqlite3")) as db:
                db.execute("UPDATE result SET checksum='broken'")
                db.commit()
            with self.assertRaisesRegex(ValueError, "damaged"):
                r.run(self.root, 1)

    def test_changed_during_run_and_nonempty_dir(self):
        with (
            patch.object(r, "binding", side_effect=["a", "b"]),
            patch.object(r.audit, "run", return_value=example()),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            r.run(self.root, 1)
        with (
            patch.object(r, "binding", return_value="b"),
            patch.object(r.audit, "run", return_value=example()),
        ):
            self.assertEqual(r.run(self.root, 1)["reused"], 0)
        (self.root / "notes").write_text("hold")
        with self.assertRaises(ValueError):
            r.check_db(self.root)
