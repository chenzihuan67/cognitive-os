"""The catalog may outlive the feature extractors. Inspect or retire it without them."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from media_lab.portable import digest
from media_lab.test_media import DEPS
from media_lab.vision import profile
from project_lab import indexes
from project_lab.__main__ import run
from project_lab.project import Project, create, head


class Fixed:
    def __init__(self, dim=2, name="first"):
        self.identity = name
        self.dimension = dim
        self.calls = 0

    def image(self, im):
        self.calls += 1
        red = im.getpixel((0, 0))[0]
        return [red, 256 - red] + [0] * (self.dimension - 2)


class Bare(unittest.TestCase):
    def test_transient_generation_requires_own_live_memory_only_session(self):
        from contextlib import closing
        from media_lab.transient import _Session

        with (
            closing(sqlite3.connect(":memory:")) as db,
            closing(sqlite3.connect(":memory:")) as other,
            tempfile.TemporaryDirectory() as folder,
        ):
            view = _Session(db)
            second = _Session(other)
            with self.assertRaisesRegex(ValueError, "invalid transient"):
                indexes.local_generation(view, db)
            with view.transaction(), second.transaction():
                self.assertNotEqual(
                    indexes.local_generation(view, db),
                    indexes.local_generation(second, other),
                )
                with self.assertRaisesRegex(ValueError, "invalid transient"):
                    indexes.local_generation(view, other)
                with self.assertRaisesRegex(ValueError, "unknown retention"):
                    indexes.local_generation(object(), db)
            db.execute("ATTACH DATABASE ? AS extra", (str(Path(folder) / "file"),))
            with (
                view.transaction(),
                self.assertRaisesRegex(ValueError, "invalid transient"),
            ):
                indexes.local_generation(view, db)

    def test_file_review_never_downgrades_to_memory_after_gate_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / "project"
            owner = Project(root, create(root))
            with self.assertRaisesRegex(ValueError, "unknown retention"):
                with owner._view.transaction() as (db, _):
                    db.execute("DROP TABLE gate.retention")
                    indexes.local_generation(owner._view, db)
            self.assertEqual(owner.indexes()["profiles"], {})

    def test_empty_no_vision_dependencies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve() / "area"
            owner = Project(root, create(root))
            self.assertEqual(owner.indexes()["profiles"], {})
            with self.assertRaises(ValueError):
                owner.retire_index("f" * 64, owner.indexes()["inventory"])


@unittest.skipUnless(DEPS, "public image stack")
class Catalog(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name).resolve()
        self.root = self.base / "work"
        create(self.root)
        self.models = [Fixed(), Fixed(5, "second")]
        self.keys = [self.picture(i) for i in (17, 75, 139, 229)]
        self.owner = self.live()
        self.mark = head(self.root)
        self.codes = [profile(x) for x in self.models]
        self.owner.index(self.models[0])
        self.owner.index(self.models[1], limit=1)
        self.start = self.owner.indexes()
        self.plans = {
            code: self.owner.plan_retirement(code, self.start["inventory"])
            for code in self.codes
        }

    def live(self):
        return Project(self.root, head(self.root))

    def picture(self, n):
        from PIL import Image

        path = self.base / "tile.png"
        im = Image.new("RGB", (16, 16), (n, 20, 120))
        im.putpixel((1, 1), (0, 0, 0))
        im.save(path)
        return self.live().add([path])

    def test_cold_process_without_weights_numpy_or_pillow(self):
        import json

        first, other = self.codes
        self.assertEqual(self.start["profiles"][first]["status"], "ready")
        self.assertEqual(self.start["profiles"][other]["missing"], 3)
        self.assertEqual(self.start["profiles"][other]["status"], "partial")

        def command(*tail):
            cmd = [
                sys.executable,
                "-S",
                "-B",
                "-m",
                "project_lab",
                str(self.root),
                "--expected",
                self.mark,
                *tail,
            ]
            res = subprocess.run(
                cmd,
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                timeout=30,
                check=True,
            )
            return json.loads(res.stdout)

        self.assertEqual(command("indexes"), self.start)
        plan = command("plan-retirement", other, "--inventory", self.start["inventory"])
        self.assertEqual(plan, self.plans[other])
        after = command(
            "retire-index",
            other,
            "--inventory",
            self.start["inventory"],
            "--binding",
            plan["binding"],
        )
        self.assertEqual((after["removed"], after["removed_payload_bytes"]), (1, 20))
        self.assertEqual(after["profiles"], {first: self.start["profiles"][first]})
        self.assertEqual(self.mark, head(self.root))
        self.assertEqual(self.owner.index(self.models[0])["encoded"], 0)
        self.assertEqual(self.owner.index(self.models[1])["encoded"], 4)

    def test_stale_or_wrong_version_or_id(self):
        self.owner.index(self.models[1])
        for bad in (self.codes[0], "x", "f" * 64, self.codes[0].upper(), None):
            with self.assertRaises(ValueError):
                self.owner.retire_index(
                    bad,
                    self.start["inventory"],
                    binding=self.plans[self.codes[0]]["binding"],
                )
        self.assertEqual(len(self.owner.indexes()["profiles"]), 2)
        other = self.base / "other"
        other_owner = Project(other, create(other))
        with self.assertRaises(ValueError):
            other_owner.retire_index(**self.plans[self.codes[0]])
        self.owner.correct(self.keys[0], 0, 0, "new")
        with self.assertRaises(ValueError):
            self.owner.indexes()
        with self.assertRaises(ValueError):
            self.live().retire_index(**self.plans[self.codes[0]])

    def test_retire_and_identically_rebuild_in_another_process(self):
        model = self.models[1]
        original = model.image

        def replace(im):
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "from pathlib import Path\n"
                    "import sys\n"
                    "from project_lab.project import Project\n"
                    "from project_lab.test_indexes import Fixed\n"
                    "p=Project(Path(sys.argv[1]),sys.argv[2])\n"
                    "p.retire_index(sys.argv[3],sys.argv[4],binding=sys.argv[5])\n"
                    "p.index(Fixed(5,'second'),limit=1)\n",
                    str(self.root),
                    self.mark,
                    self.codes[1],
                    self.start["inventory"],
                    self.plans[self.codes[1]]["binding"],
                ],
                cwd=Path(__file__).resolve().parents[1],
                timeout=30,
                check=True,
            )
            return original(im)

        with patch.object(model, "image", side_effect=replace):
            with self.assertRaisesRegex(ValueError, "index changed"):
                self.owner.index(model)
        self.assertEqual(self.owner.indexes(), self.start)
        self.assertEqual(self.live().index(model)["encoded"], 3)

    def test_drop_before_first_commit_and_duplicate_builder(self):
        for mode in ("empty", "removed", "overlap"):
            model = Fixed(2, mode)
            other = Fixed(2, mode)
            original = model.image

            def change(im):
                owner = self.live()
                if mode != "empty":
                    owner.index(other, limit=1)
                if mode != "overlap":
                    self.assertEqual(owner.drop_index(other), int(mode == "removed"))
                return original(im)

            with self.subTest(mode=mode):
                with (
                    patch.object(model, "image", side_effect=change),
                    self.assertRaisesRegex(
                        ValueError, "index (changed|write conflict)"
                    ),
                ):
                    self.owner.index(model)
                row = self.live().indexes()["profiles"].get(profile(model))
                self.assertEqual(
                    row and row["vectors"], 1 if mode == "overlap" else None
                )
                self.assertEqual(self.live().index(model)["stop"], "complete")

    def test_failed_removal_rolls_back_cache_and_fence(self):
        with patch.object(indexes, "retirement", side_effect=[0, 2]):
            with self.assertRaisesRegex(ValueError, "retirement failed"):
                self.owner.drop_index(self.models[0])
        self.assertEqual(self.owner.indexes(), self.start)
        with self.owner._view.transaction() as (db, _):
            self.assertEqual(indexes.retirement(db), 0)

    def test_damage_repair_and_wrong_dimension(self):
        first, other = self.codes
        old = self.start["inventory"]
        with self.owner._view.transaction() as (db, _):
            for slot, raw in enumerate((b"\0" * 8, b"\0" * 12, b"bad")):
                db.execute(
                    "UPDATE cache SET vec=?,checksum=? WHERE profile=? AND item=?",
                    (raw, digest(raw), first, self.keys[slot]),
                )
            db.execute(
                "UPDATE cache SET vec=? WHERE profile=? AND item=?",
                (b"*" * 8, first, self.keys[-1]),
            )
        result = self.owner.indexes()
        self.assertEqual(result["profiles"][first]["status"], "damaged")
        self.assertEqual(result["profiles"][first]["invalid_vectors"], 4)
        self.assertEqual(result["profiles"][other], self.start["profiles"][other])
        with self.assertRaises(ValueError):
            self.owner.retire_index(first, old, binding=self.plans[first]["binding"])
        self.owner.retire_index(
            **self.owner.plan_retirement(first, result["inventory"])
        )
        self.owner.index(self.models[0])
        self.assertEqual(self.start, self.owner.indexes())

    def test_malformed_profile_rejected(self):
        with self.owner._view.transaction() as (db, _):
            db.execute(
                "UPDATE cache SET vec=zeroblob(16385) WHERE profile=?", (self.codes[1],)
            )
        with self.assertRaises(ValueError):
            self.owner.indexes()

    def test_single_winner_and_rollback(self):
        def attempt(code):
            try:
                return self.owner.retire_index(**self.plans[code])["removed"]
            except ValueError:
                return 0

        original = indexes.snapshot
        count = []

        def fail_second(*a):
            count.append(1)
            if len(count) == 2:
                raise sqlite3.OperationalError("interrupted before commit")
            return original(*a)

        with (
            patch.object(indexes, "snapshot", side_effect=fail_second),
            self.assertRaises(sqlite3.OperationalError),
        ):
            attempt(self.codes[0])
        self.assertEqual(self.start, self.owner.indexes())
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(attempt, self.codes))
        self.assertEqual(rows.count(0), 1)
        self.assertEqual(len(self.owner.indexes()["profiles"]), 1)

    def test_trash_restore_and_handover(self):
        self.owner.trash(self.keys[-1])
        before = self.live().indexes()
        self.assertEqual(before["units"], 3)
        self.live().restore(self.keys[-1])
        self.assertEqual(self.live().indexes()["profiles"][self.codes[0]]["missing"], 1)
        self.live().index(self.models[0])
        location = self.base / "target"
        new = self.live().handover(location)
        self.assertEqual(
            run([str(location), "--expected", new, "indexes"])["profiles"], {}
        )
        with self.assertRaises(ValueError):
            self.live()

    def test_old_drop_command_cannot_erase_new_vectors(self):
        from contextlib import redirect_stderr
        from io import StringIO

        old = [
            str(self.root),
            "--expected",
            self.mark,
            "drop-index",
            "siglip",
            str(self.base),
        ]
        self.owner.retire_index(**self.plans[self.codes[1]])
        self.owner.index(self.models[1], limit=1)
        self.assertEqual(self.owner.indexes(), self.start)
        with (
            patch("media_lab.vision.Onnx", return_value=self.models[1]) as factory,
            redirect_stderr(StringIO()),
            self.assertRaises(SystemExit) as err,
        ):
            run(old)
        self.assertEqual(err.exception.code, 2)
        factory.assert_not_called()
        self.assertEqual(self.owner.indexes(), self.start)

    def test_content_rebuild_never_reactivates_retirement(self):
        key = self.codes[1]
        plan = self.plans[key]
        self.assertEqual(self.owner.retire_index(**plan)["removed"], 1)
        self.assertEqual(self.owner.index(self.models[1], limit=1)["encoded"], 1)
        self.assertEqual(self.owner.indexes(), self.start)
        with self.assertRaisesRegex(ValueError, "stale retirement"):
            self.live().retire_index(**plan)
        self.assertEqual(self.owner.indexes(), self.start)
        new = self.live().plan_retirement(key, self.start["inventory"])
        self.assertNotEqual(plan["binding"], new["binding"])
        self.assertEqual(self.owner.retire_index(**new)["removed"], 1)
        self.assertIn(self.codes[0], self.owner.indexes()["profiles"])

    def test_profile_and_inventory_are_both_required(self):
        first, second = self.codes
        inventory = self.start["inventory"]
        with self.assertRaisesRegex(ValueError, "binding required"):
            self.owner.retire_index(first, inventory)
        for wrong in (self.plans[second]["binding"], inventory, "000", False, None):
            with self.assertRaises(ValueError):
                self.owner.retire_index(first, inventory, binding=wrong)
        self.assertEqual(self.owner.indexes(), self.start)
        self.owner.index(self.models[1])
        with self.assertRaises(ValueError):
            self.owner.plan_retirement(first, inventory)
        with self.assertRaises(ValueError):
            self.owner.retire_index(**self.plans[first])

    def test_removal_then_rebuild_other_index_ends_prior_plan(self):
        first, second = self.codes
        self.owner.drop_index(self.models[1])
        self.owner.index(self.models[1], limit=1)
        with self.assertRaisesRegex(ValueError, "stale retirement"):
            self.owner.retire_index(**self.plans[first])
        self.assertEqual(self.start, self.owner.indexes())

    def test_recovery_preserves_evidence_without_retirement_authority(self):
        from project_lab.recovery import recover

        dest = self.base / "restored"
        backup = self.base / "backup"
        self.owner.recovery_copy(backup)
        recover(self.root, self.mark, backup, destination=dest)
        other = Project(dest, self.mark)
        self.assertEqual(other.indexes()["profiles"], {})
        other.index(self.models[0])
        other.index(self.models[1], limit=1)
        self.assertEqual(other.indexes(), self.start)
        for token in self.plans.values():
            with self.assertRaisesRegex(ValueError, "stale retirement"):
                other.retire_index(**token)
        self.assertEqual(other.indexes(), self.start)
        self.assertEqual(
            other.retire_index(
                **other.plan_retirement(self.codes[0], self.start["inventory"])
            )["removed"],
            4,
        )

    def test_cli_rejects_duplicate_or_unbound_arguments(self):
        from contextlib import redirect_stderr
        from io import StringIO

        ident = self.codes[1]
        args = [str(self.root), "--expected", self.mark, "retire-index", ident]
        stamp = ["--inventory", self.start["inventory"]]
        proof = ["--binding", self.plans[ident]["binding"]]
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(args + stamp)
        for duplicate in (stamp, proof):
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                run(args + stamp + proof + duplicate)
        self.assertEqual(self.owner.indexes(), self.start)

    def test_recovery_back_to_the_same_path_also_changes_the_binding(self):
        from project_lab.recovery import recover

        away = self.base / "away"
        self.owner.handover(away)
        self.root.rename(self.base / "archived")
        self.root.with_name("work.head.sqlite3").rename(
            self.base / "archived.head.sqlite3"
        )
        current = Project(away, self.mark)
        backup = self.base / "copy"
        current.recovery_copy(backup)
        recover(away, self.mark, backup, destination=self.root)
        latest = self.live()
        latest.index(self.models[0])
        latest.index(self.models[1], limit=1)
        self.assertEqual(latest.indexes(), self.start)
        with self.assertRaisesRegex(ValueError, "stale retirement"):
            latest.retire_index(**self.plans[self.codes[0]])
        with self.assertRaisesRegex(ValueError, "stale authority"):
            self.owner.retire_index(**self.plans[self.codes[0]])
        self.assertEqual(latest.indexes(), self.start)

    def test_two_senders_cannot_consume_the_same_plan_twice(self):
        ident = self.codes[1]
        plan = self.plans[ident]

        def apply(_):
            try:
                return self.live().retire_index(**plan)["removed"]
            except ValueError:
                return 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(apply, range(2))), [0, 1])
        self.assertEqual(
            self.live().indexes()["profiles"],
            {self.codes[0]: self.start["profiles"][self.codes[0]]},
        )
