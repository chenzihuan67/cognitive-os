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

    def test_changed_owner_evidence_invalidates_old_receipts(self):
        original = r.read
        baseline = r.binding()
        for name in ("OWNER-REVIEW.json", "SOUND-SUPPORT-PLAN.json"):

            def changed(path, *args, **kwargs):
                data = original(path, *args, **kwargs)
                return data + b" " if Path(path).name == name else data

            with patch.object(r, "read", side_effect=changed):
                self.assertNotEqual(r.binding(), baseline)

    def test_complete_partition(self):
        self.assertEqual(len(r.binding()), 64)
        names = sorted(p.name for p in (r.ROOT / "project_lab").glob("test*.py"))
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
            self.assertEqual(final["totals"]["skipped"], len(r.audit.PROJECT_BATCHES))
            self.assertEqual(r.run(self.root)["ran"], 0)
            self.assertEqual(run.call_count, len(r.audit.PROJECT_BATCHES) - 1)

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

    def test_closed_project_batch_selection_and_legacy_globs(self):
        self.assertEqual(
            r.audit._selection("media_lab", None, None), ("discover", "-s", "media_lab")
        )
        for pattern in r.audit.GROUPS:
            self.assertEqual(
                r.audit._selection("project_lab", pattern, None),
                ("discover", "-s", "project_lab", "-p", pattern),
            )
        for i, modules in enumerate(r.audit.PROJECT_BATCHES):
            self.assertEqual(r.audit._selection("project_lab", None, i), modules)
            for name in modules:
                self.assertRegex(name, r"^project_lab\.test_[a-z0-9_]+$")
        for bad in (
            -1,
            len(r.audit.PROJECT_BATCHES),
            True,
            0.0,
            "test_origins",
            ["anything"],
        ):
            with self.assertRaises(ValueError):
                r.audit.run("project_lab", project_batch=bad)
        for suite, group in (("media_lab", None), ("project_lab", r.audit.GROUPS[0])):
            with self.assertRaises(ValueError):
                r.audit.run(suite, group=group, project_batch=0)

    def test_unreviewed_module_missing_file_or_duplicate_refused(self):
        names = sorted(p.name for p in (r.ROOT / "project_lab").glob("test*.py"))
        for files in (
            names[:-1],
            names + ["test_unapproved.py"],
            names + ["nested/test_nested.py"],
        ):
            with self.assertRaises(ValueError):
                r.groups(files)
        with (
            patch.object(r.audit, "PROJECT_BATCHES", r.audit.PROJECT_BATCHES * 2),
            self.assertRaises(ValueError),
        ):
            r.groups(names * 2)

    def test_timeout_is_not_a_receipt_and_does_not_expose_output(self):
        with patch.object(r, "binding", return_value="a"):
            for state in ("timeout", "cancelled", "output_limit", "other"):
                reason = state if state != "other" else "incomplete"
                with (
                    patch(
                        "compute_lab.providers.invoke",
                        return_value=(state, "user text", "note"),
                    ) as child,
                    self.assertRaises(ValueError) as err,
                ):
                    r.run(self.root, limit=1)
                self.assertEqual(str(err.exception), f"test not completed ({reason})")
                argv, payload, cwd, env, limit, _ = child.call_args.args
                self.assertEqual(argv[:5], [r.sys.executable, "-I", "-B", "-X", "utf8"])
                self.assertEqual(tuple(argv[7:]), r.audit.PROJECT_BATCHES[0])
                self.assertEqual(env["PATH"], r.os.defpath)
                self.assertEqual(limit, 180)
                self.assertEqual(payload, b"")
                self.assertEqual(cwd, r.ROOT)
            with patch.object(r.audit, "run", return_value=example()) as step:
                self.assertEqual(r.run(self.root, limit=1)["reused"], 0)
                step.assert_called_once_with("project_lab", project_batch=0)

    def test_group_order_system_node_and_bound_affect_binding(self):
        first = r.binding()
        with patch.object(r.audit, "PROJECT_BATCHES", r.audit.PROJECT_BATCHES[::-1]):
            self.assertNotEqual(first, r.binding())
        with patch.object(r.audit, "TIME_LIMIT", 120):
            self.assertNotEqual(first, r.binding())
        with patch.object(r, "_system_node", return_value=["fixture", 100, 1]):
            self.assertNotEqual(first, r.binding())

    def test_legacy_receipt_is_preserved(self):
        old = r.encoded(["project-regression-v1", 0, example()])
        with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
            db.execute(
                "CREATE TABLE result(part INTEGER PRIMARY KEY, body BLOB NOT NULL, checksum TEXT NOT NULL)"
            )
            db.execute("INSERT INTO result VALUES (0,?,?)", (old, r.digest(old)))
            db.commit()
        with (
            patch.object(r.audit, "run") as child,
            self.assertRaisesRegex(ValueError, "new dedicated directory"),
        ):
            r.run(self.root)
        child.assert_not_called()
        with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
            self.assertEqual(db.execute("SELECT body FROM result").fetchall(), [(old,)])

    def test_missing_first_receipt_never_starts_new_work(self):
        with (
            patch.object(r, "binding", return_value="token"),
            patch.object(r.audit, "run", return_value=example()),
        ):
            r.run(self.root, limit=2)
        with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
            db.execute("DELETE FROM result WHERE part=0")
            db.commit()
        with (
            patch.object(r, "binding", return_value="next"),
            patch.object(r.audit, "run", return_value=example()) as child,
        ):
            with self.assertRaises(ValueError):
                r.run(self.root)
            child.assert_not_called()
        with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
            self.assertEqual(db.execute("SELECT part FROM result").fetchall(), [(1,)])

    def test_test_package_cannot_replace_a_reviewed_module(self):
        lab = self.root / "project_lab"
        lab.mkdir()
        (lab / "test_dummy.py").write_text("# approved\n")
        package = lab / "test_dummy"
        package.mkdir()
        (package / "__init__.py").write_text("raise AssertionError()\n")
        with (
            patch.object(r, "ROOT", self.root),
            patch.object(r.audit, "PROJECT_BATCHES", (("project_lab.test_dummy",),)),
        ):
            (self.root / "init_instance.py").write_text("# public\n")
            for folder in ("media_lab", "compute_lab", "cognitive_os"):
                (self.root / folder).mkdir()
            with self.assertRaisesRegex(ValueError, "module"):
                r.binding()

    def test_optional_reader_never_searches_relative_directories(self):
        self.assertIsNone(
            r.audit.node_reader(r.os.pathsep.join(["", ".", "tools", "../bin"]))
        )
        fake = self.root / ("node.exe" if r.os.name == "nt" else "node")
        fake.write_text("placeholder")
        fake.chmod(0o700)
        self.assertEqual(r.audit.node_reader(str(self.root)), str(fake.resolve()))

    def test_preflight_rejects_stale_second_receipt_before_execution(self):
        with (
            patch.object(r, "binding", return_value="a"),
            patch.object(r.audit, "run", return_value=example()),
        ):
            r.run(self.root, limit=2)
        with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
            db.execute("UPDATE result SET checksum='invalid' WHERE part=1")
            db.commit()
        with (
            patch.object(r, "binding", return_value="a"),
            patch.object(r.audit, "run") as child,
        ):
            with self.assertRaisesRegex(ValueError, "damaged"):
                r.run(self.root)
            child.assert_not_called()


class LocalStudio(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(r, "binding", return_value="pinned"))

    def test_review_batches_cover_each_original_method_once(self):
        from project_lab import (
            test_studio_review as review,
            test_studio_panels as panels,
        )

        def ids(suite):
            for test in suite:
                if isinstance(test, unittest.TestCase):
                    yield test.id()
                else:
                    yield from ids(test)

        loader = unittest.TestLoader()
        expected = [
            name
            for item in vars(review).values()
            if isinstance(item, type) and issubclass(item, unittest.TestCase)
            for name in ids(loader.loadTestsFromTestCase(item))
        ]
        a, b = [
            list(ids(loader.loadTestsFromModule(module))) for module in (review, panels)
        ]
        self.assertTrue(a and b)
        self.assertEqual(len(a + b), len(set(a + b)))
        self.assertCountEqual(a + b, expected)
        self.assertFalse(loader.errors)

    def test_local_resume_reuses_only_the_matching_profile(self):
        with patch.object(
            r.audit, "run", side_effect=[example(), KeyboardInterrupt()]
        ) as jobs:
            with self.assertRaises(KeyboardInterrupt):
                r.run(self.root, profile="studio")
            self.assertEqual(
                [q.kwargs["project_batch"] for q in jobs.call_args_list], [2, 10]
            )
        with patch.object(r.audit, "run", return_value=example()) as jobs:
            with self.assertRaisesRegex(ValueError, "stale receipt"):
                r.run(self.root)
            jobs.assert_not_called()
            part = r.run(self.root, 1, profile="studio")
            self.assertFalse(part["profile_complete"])
            self.assertEqual((part["ran"], part["reused"]), (1, 1))
            done = r.run(self.root, profile="studio")
            self.assertEqual(done["batches"], [3, 11, 15, 17, 18])
            self.assertEqual(
                [q.kwargs["project_batch"] for q in jobs.call_args_list],
                [10, 14, 16, 17],
            )
            self.assertTrue(done["profile_complete"])
            self.assertFalse(done["complete"])
            self.assertEqual(done["totals"]["skipped"], 5)
            again = r.run(self.root, profile="studio")
            self.assertEqual((again["ran"], again["reused"]), (0, 5))
            self.assertEqual(jobs.call_count, 4)

    def test_full_receipt_and_unrecognized_profiles_never_select_work(self):
        with patch.object(r.audit, "run", return_value=example()) as jobs:
            r.run(self.root, limit=1)
            for name in ("studio", "project_lab.test_studio_review", "", 0, None):
                with self.assertRaises(ValueError):
                    r.run(self.root, profile=name)
            self.assertEqual(jobs.call_count, 1)

    def test_batch_substitution_is_rejected_even_with_recomputed_checksum(self):
        with patch.object(r.audit, "run", return_value=example()) as jobs:
            row = r.run(self.root, limit=1, profile="studio")
            altered = r.encoded([row["fingerprint"], 0, example()])
            with r.closing(sqlite3.connect(r.check_db(self.root))) as db:
                db.execute(
                    "UPDATE result SET body=?,checksum=? WHERE part=0",
                    (altered, r.digest(altered)),
                )
                db.commit()
            with self.assertRaisesRegex(ValueError, "stale receipt"):
                r.run(self.root, profile="studio")
            self.assertEqual(jobs.call_count, 1)

    def test_empty_interrupted_directory_still_pins_selection(self):
        for source, other in (("studio", "full"), ("full", "studio")):
            root = self.root / source
            root.mkdir()
            with patch.object(r.audit, "run", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    r.run(root, profile=source)
            with patch.object(r.audit, "run", return_value=example()) as jobs:
                with self.assertRaisesRegex(ValueError, "stale receipt"):
                    r.run(root, profile=other)
                jobs.assert_not_called()
                self.assertEqual(r.run(root, 1, profile=source)["ran"], 1)

    def test_missing_selection_row_stops_before_next_batch(self):
        with patch.object(r.audit, "run", return_value=example()) as jobs:
            r.run(self.root, 1, profile="studio")
            with r.closing(sqlite3.connect(self.root / "regression.sqlite3")) as db:
                db.execute("DELETE FROM selection")
                db.commit()
            with self.assertRaisesRegex(ValueError, "stale receipt"):
                r.run(self.root, profile="studio")
            self.assertEqual(jobs.call_count, 1)
