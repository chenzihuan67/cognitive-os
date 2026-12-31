"""Cold synthetic recovery only. Interruptions use a separate, disposable process."""
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive as archive
from cognitive_os.studio import Studio
from init_instance import initialize


ROOT = Path(__file__).resolve().parents[1]
PYTHON = [sys.executable, "-E", "-B", "-S", "-X", "utf8"]
CSV = b"id,amount\nA,37\nA,-9\n"


class Resume(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.current, self.old, self.rescue, self.target = (
            self.base / name for name in ("fixture-current", "old", "rescue", "previous"))
        self.app = Studio(initialize(self.current))
        self.project = self.app.project("fixture not for display")

    def submit(self, letter="a"):
        return self.app.submit(self.project, letter * 32, "report", CSV)

    def accept(self, key):
        result = self.app.result(key, True)[1]
        self.app.decide(key, "accept", sha256(result).hexdigest())
        return result

    def backup(self):
        self.anchor = archive.build(self.current, self.old)
        self.args = (self.current, self.old, self.anchor, self.rescue, self.target)

    def cli(self, *options, code=0, target=None):
        result = subprocess.run(
            [*PYTHON, "-m", "cognitive_os.instance_archive", "--offline-research-copy",
             "resume-rollback", *options, *self.args[:-1], target or self.target],
            cwd=ROOT, capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("fixture", result.stdout)
        data = json.loads(result.stdout)
        self.assertIs(data["activated"], False)
        if code:
            self.assertEqual(data["studio"]["status"], "blocked")
        return data

    def interrupt(self, phase):
        # Terminate after writing a real rescue, either inside the old copy
        # or after its directory sync but before the caller receives a reply.
        script = """
import os, sys
from pathlib import Path
from cognitive_os import instance_archive as a
current, old, h, rescue, target, phase = sys.argv[1:]
copy = a.copy_tree
def stopped(src, data, files):
    copy(src, data, files)
    if data.parent == Path(target) and phase == 'copy':
        os._exit(42)
a.copy_tree = stopped
a.rollback(current, old, h, rescue, target, require_studio=True)
os._exit(43)
"""
        result = subprocess.run([*PYTHON, "-c", script, *self.args, phase], cwd=ROOT,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 42 if phase == "copy" else 43, result.stderr)
        self.assertEqual(result.stdout, b"")

    def test_interrupted_target_kept_then_copy_once_and_reopen(self):
        accepted = self.submit()
        self.app.run(accepted)
        output = self.accept(accepted)
        self.backup()
        pending = self.submit("b")
        self.app.run(pending)
        review = self.app.result(pending, True)[1]
        self.interrupt("copy")
        before = archive.inventory(self.base)
        self.assertTrue((self.target / "INCOMPLETE").is_file())
        for options in ((), ("--copy-previous",)):
            self.assertEqual(self.cli(*options, code=1)["studio"]["reason"], "target_unconfirmed")
        fresh = self.base / "fresh"
        plan = self.cli(target=fresh)
        self.assertEqual(plan["state"], "ready_to_copy")
        self.assertNotIn("previous", plan)
        self.assertFalse(fresh.exists())
        self.assertEqual(archive.inventory(self.base), before)
        copied = self.cli("--copy-previous", target=fresh)
        self.assertEqual(copied["state"], "copied")
        self.assertEqual(copied["previous"], self.anchor)
        self.assertEqual(copied["rescue"], plan["rescue"])
        self.assertEqual(self.cli("--copy-previous", target=fresh)["state"], "already_verified")
        after = archive.inventory(self.base)
        self.assertEqual({k: v for k, v in after.items() if k.split("/")[0] != "fresh"}, before)
        restored = Studio(fresh / "data/instance.toml")
        self.assertEqual(restored.result(accepted)[1], output)
        with self.assertRaises(ValueError):
            restored.run(accepted)
        self.assertEqual([r["id"] for r in restored.snapshot()["tasks"]], [accepted])
        saved = Studio(self.rescue / "data/instance.toml")
        self.assertEqual(saved.result(pending, True)[1], review)
        with self.assertRaises(ValueError):
            saved.result(pending)

    def test_lost_response_after_completion_is_read_only(self):
        self.backup()
        self.interrupt("reply")
        before = archive.inventory(self.base)
        for flags in ((), ("--copy-previous",)):
            self.assertEqual(self.cli(*flags)["state"], "already_verified")
        with patch.object(archive, "copy_tree", side_effect=AssertionError):
            self.assertEqual(archive.resume_rollback(*self.args, copy_previous=True)["previous"], self.anchor)
        self.assertEqual(archive.inventory(self.base), before)

    def stop_after_rescue(self, damaged=False):
        with patch.object(archive, "_previous", side_effect=InterruptedError), \
                self.assertRaises(InterruptedError):
            archive.rollback(*self.args, damaged=damaged, require_studio=True)

    def test_resume_cannot_switch_to_another_verified_old_archive(self):
        self.backup()
        self.app.project("newer")
        self.stop_after_rescue()
        alt = self.base / "other"
        Studio(initialize(alt)).project("separate")
        wrong = self.base / "other-archive"
        wrong_anchor = archive.build(alt, wrong)
        self.assertNotEqual(self.anchor, wrong_anchor)
        self.assertEqual(archive.preflight(wrong, wrong_anchor)[1]["status"], "verified")
        before = archive.inventory(self.base)
        correct = self.args
        self.args = (self.current, wrong, wrong_anchor, self.rescue, self.target)
        for options in ((), ("--copy-previous",)):
            self.assertEqual(self.cli(*options, code=1)["studio"]["reason"], "pair_unconfirmed")
        self.assertEqual(archive.inventory(self.base), before)
        self.args = correct
        self.assertEqual(self.cli("--copy-previous")["state"], "copied")

    def test_existing_target_changed_while_other_copies_rechecked(self):
        self.backup()
        archive.rollback(*self.args, require_studio=True)
        check = archive._check_pair
        calls = []
        def alter(*args):
            files = check(*args)
            calls.append(True)
            if len(calls) == 2:
                (self.target / "data/projects/late").touch()
            return files
        with patch.object(archive, "_check_pair", alter), \
                self.assertRaisesRegex(archive.StudioUnavailable, "target_unconfirmed"):
            archive.resume_rollback(*self.args, copy_previous=True)
        self.assertTrue((self.target / "data/projects/late").exists())

    def test_matching_bytes_in_another_rescue_are_not_a_completed_destination(self):
        self.backup()
        other = self.base / "other"
        Studio(initialize(other)).project("unrelated")
        second = self.base / "second"
        ref = archive.build(other, second)
        result = archive.rollback(self.current, second, ref, self.target, self.base / "other-target",
                                  require_studio=True)
        self.assertEqual(result["rescue"], self.anchor)
        self.assertNotEqual(self.anchor, ref)
        self.app.project("later")
        self.stop_after_rescue()
        before = archive.inventory(self.base)
        for flags in ((), ("--copy-previous",)):
            self.assertEqual(self.cli(*flags, code=1)["studio"]["reason"], "target_unconfirmed")
        self.assertEqual(archive.inventory(self.base), before)
        self.assertEqual(self.cli("--copy-previous", target=self.base / "clean")["state"], "copied")

    def test_pair_appearing_during_resume_does_not_confirm_the_destination(self):
        self.backup()
        archive.rollback(*self.args, require_studio=True)
        check = archive._check_pair
        calls = []
        def change(*args):
            files = check(*args)
            calls.append(True)
            if len(calls) == 2:
                archive.put(self.target / archive.PAIR, (self.rescue / archive.PAIR).read_bytes())
            return files
        with patch.object(archive, "_check_pair", change), self.assertRaisesRegex(
                archive.StudioUnavailable, "target_unconfirmed"):
            archive.resume_rollback(*self.args, copy_previous=True)
        self.assertEqual(len(calls), 2)
        self.assertTrue((self.target / archive.PAIR).is_file())

    def test_late_changes_during_source_check_leave_previous_unpublished(self):
        self.backup()
        self.app.project("later")
        original = archive.inventory
        for damaged in (False, True):
            for part in ("payload", "manifest", "layout"):
                with self.subTest(damaged=damaged, part=part):
                    folder = self.base / f"check-{damaged}-{part}"
                    folder.mkdir()
                    rescue, target = folder / "rescue", folder / "old"
                    changes = []
                    def drift(path, **kwargs):
                        result = original(path, **kwargs)
                        if path == self.current and (target / "INCOMPLETE").exists() and not changes:
                            changes.append(True)
                            payload = rescue / ("unverified" if damaged else "data") / "instance.toml"
                            index = rescue / ("QUARANTINE.json" if damaged else "index.json")
                            if part == "layout":
                                (rescue / "INCOMPLETE").touch()
                            else:
                                item = payload if part == "payload" else index
                                data = item.read_bytes()
                                item.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
                        return result
                    with patch.object(archive, "inventory", drift), self.assertRaises(ValueError):
                        archive.rollback(*self.args[:3], rescue, target, damaged=damaged, require_studio=True)
                    self.assertEqual(changes, [True])
                    self.assertTrue((rescue / archive.PAIR).is_file())
                    self.assertTrue((target / "INCOMPLETE").is_file())
                    with self.assertRaises(ValueError):
                        archive.checked(target, self.anchor)

    def test_pair_cannot_be_added_to_ordinary_destination_at_seal(self):
        self.backup()
        put = archive.put
        def change(path, data):
            put(path, data)
            if path == self.target / "index.json":
                put(self.target / archive.PAIR, (self.rescue / archive.PAIR).read_bytes())
        with patch.object(archive, "put", change), self.assertRaises(ValueError):
            archive.rollback(*self.args, require_studio=True)
        self.assertTrue((self.target / "INCOMPLETE").is_file())

    def test_plain_backup_or_unpaired_quarantine_is_not_a_rollback_receipt(self):
        self.backup()
        saved = archive.build(self.current, self.rescue)
        self.assertEqual(archive.checked(self.rescue, saved), archive.inventory(self.current))
        self.assertEqual(self.cli("--copy-previous", code=1)["studio"]["reason"], "pair_unconfirmed")
        quarantine = self.base / "plain"
        archive.quarantine_copy(self.current, quarantine)
        with self.assertRaisesRegex(archive.StudioUnavailable, "pair_unconfirmed"):
            archive.resume_rollback(*self.args[:3], quarantine, self.target, damaged=True, copy_previous=True)
        self.assertFalse(self.target.exists())

    def test_damaged_pair_must_match_original_anchor_and_mode(self):
        self.backup()
        self.app.project("changed")
        alt = self.base / "alt"
        different = archive.build(self.current, alt)
        (self.current / archive.STUDIO).write_bytes(b"broken")
        self.stop_after_rescue(damaged=True)
        raw = archive.inventory(self.rescue / "unverified", quarantine=True)
        with self.assertRaisesRegex(archive.StudioUnavailable, "pair_unconfirmed"):
            archive.resume_rollback(self.current, alt, different, self.rescue,
                                    self.target, damaged=True, copy_previous=True)
        self.assertEqual(self.cli(code=1)["studio"]["reason"], "pair_unconfirmed")
        record = self.rescue / archive.PAIR
        record.write_bytes(record.read_bytes()[:-1] + b"!")
        self.assertEqual(self.cli("--damaged", code=1)["studio"]["reason"], "pair_unconfirmed")
        self.assertFalse(self.target.exists())
        self.assertEqual(archive.inventory(self.rescue / "unverified", quarantine=True), raw)

    def test_pair_corruption_before_publication_keeps_rescue_marker(self):
        self.backup()
        put = archive.put
        def alter(path, body):
            put(path, body)
            if path == self.rescue / archive.PAIR:
                path.write_bytes(b"x" * len(body))
        with patch.object(archive, "put", alter), self.assertRaisesRegex(archive.StudioUnavailable, "pair_unconfirmed"):
            archive.rollback(*self.args, require_studio=True)
        self.assertTrue((self.rescue / "INCOMPLETE").is_file())
        self.assertFalse(self.target.exists())

    def test_pair_cannot_be_moved_to_a_different_rescue_or_linked(self):
        self.backup()
        self.stop_after_rescue()
        self.app.project("later")
        second = self.base / "second"
        archive.build(self.current, second)
        record = self.rescue / archive.PAIR
        other = second / archive.PAIR
        other.write_bytes(record.read_bytes())
        with self.assertRaisesRegex(archive.StudioUnavailable, "pair_unconfirmed"):
            archive.resume_rollback(*self.args[:3], second, self.target, copy_previous=True)
        (self.base / "alias").hardlink_to(record)
        with self.assertRaisesRegex(archive.StudioUnavailable, "pair_unconfirmed"):
            archive.resume_rollback(*self.args, copy_previous=True)
        self.assertFalse(self.target.exists())

    def test_drift_during_previous_copy_keeps_marker(self):
        self.backup()
        copy = archive.copy_tree
        for name in ("source", "rescue"):
            rescue, target = self.base / (name + "-save"), self.base / name
            def alter(src, data, files):
                copy(src, data, files)
                if data.parent == target:
                    folder = self.current if name == "source" else rescue / "data"
                    (folder / ("drift-" + name)).write_bytes(b"x")
            with self.subTest(name=name), patch.object(archive, "copy_tree", alter), self.assertRaises(ValueError):
                archive.rollback(*self.args[:3], rescue, target, require_studio=True)
            self.assertTrue((target / "INCOMPLETE").is_file())
            with self.assertRaises(ValueError):
                archive.checked(target, self.anchor)

    def test_manifest_or_payload_changed_at_seal(self):
        put = archive.put
        for damaged in (True, False):
            for change in ("manifest", "payload", "extra"):
                dest = self.base / f"{damaged}-{change}"
                def written(path, body):
                    put(path, body)
                    if path.name == "INCOMPLETE":
                        return
                    if change == "manifest":
                        path.write_bytes(body[:-1] + b"!")
                    elif change == "extra":
                        (dest / "unexpected").touch()
                    else:
                        folder = "unverified" if damaged else "data"
                        (dest / folder / "instance.toml").write_bytes(b"schema_version = 2\n")
                save = archive.quarantine_copy if damaged else archive.build
                with self.subTest(change=change, damaged=damaged), patch.object(archive, "put", written), \
                        self.assertRaises(ValueError):
                    save(self.current, dest)
                self.assertTrue((dest / "INCOMPLETE").is_file())

    def test_rescue_missing_partial_changed_or_not_same_source(self):
        self.backup()
        self.cli("--copy-previous", code=1)
        archive.build(self.current, self.rescue)
        (self.rescue / "INCOMPLETE").touch()
        self.cli("--copy-previous", code=1)
        other = self.base / "other"
        archive.build(self.current, other)
        (other / "data" / "instance.toml").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            archive.resume_rollback(*self.args[:3], other, self.target, copy_previous=True)
        alternate = self.base / "complete"
        archive.build(self.current, alternate)
        self.app.project("different")
        with self.assertRaises(ValueError):
            archive.resume_rollback(*self.args[:3], alternate, self.target, copy_previous=True)
        self.assertFalse(self.target.exists())

    def test_wrong_archive_or_occupied_destination_never_overwritten(self):
        self.backup()
        self.app.project("different")
        self.stop_after_rescue()
        with self.assertRaises(ValueError):
            archive.resume_rollback(self.current, self.old, "0"*64, self.rescue, self.target, copy_previous=True)
        self.assertFalse(self.target.exists())
        archive.build(self.current, self.target)
        before = archive.inventory(self.base)
        for path in (self.target, self.current / "target", self.rescue, self.old / "data"):
            self.cli("--copy-previous", target=path, code=1)
        self.assertEqual(archive.inventory(self.base), before)

    def test_unknown_or_running_readable_not_restored_or_upgraded(self):
        self.submit()
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='running'")
        for state in ("running", "unknown"):
            folder = self.base / state
            anchor = archive.build(self.current, folder)
            self.assertEqual(archive.preflight(folder, anchor)[1]["unresolved"], 1)
            for upgrade in (True, False):
                with self.assertRaisesRegex(archive.StudioUnavailable, "unresolved_tasks"):
                    archive.build(folder, self.target, anchor, upgrade=upgrade)
                self.assertFalse(self.target.exists())
            self.app.recover()

    def test_unknown_in_current_retains_rescue_and_blocks_previous(self):
        self.backup()
        self.submit()
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='running'")
        self.app.recover()
        with self.assertRaisesRegex(archive.StudioUnavailable, "unresolved_tasks"):
            archive.rollback(*self.args, require_studio=True)
        self.assertEqual(archive.inventory(self.rescue / "data"), archive.inventory(self.current))
        self.assertEqual(self.cli("--copy-previous", code=1)["studio"]["reason"], "unresolved_tasks")
        self.assertFalse(self.target.exists())

    def test_old_queue_cannot_revive_decided_or_attempted_tasks(self):
        key = self.submit()
        self.backup()
        self.app.run(key)
        for state in ("review", "accepted"):
            if state == "accepted":
                self.accept(key)
            rescue = self.base / state
            with self.assertRaisesRegex(archive.StudioUnavailable, "pending_tasks_changed"):
                archive.rollback(*self.args[:3], rescue, self.target)
            with self.assertRaisesRegex(archive.StudioUnavailable, "pending_tasks_changed"):
                archive.resume_rollback(*self.args[:3], rescue, self.target, copy_previous=True)
            self.assertFalse(self.target.exists())

    def test_cancelled_queue_and_unverified_damage_cannot_restore_permission(self):
        key = self.submit()
        self.backup()
        self.app.decide(key, "revoke")
        for damaged, reason in ((True, "pending_tasks_unconfirmed"), (False, "pending_tasks_changed")):
            rescue = self.base / str(damaged)
            with self.assertRaisesRegex(archive.StudioUnavailable, reason):
                archive.rollback(*self.args[:3], rescue, self.target, damaged=damaged)
            self.assertTrue(rescue.is_dir())
            self.assertFalse(self.target.exists())

    def test_old_review_cannot_be_accepted_twice(self):
        key = self.submit()
        self.app.run(key)
        self.backup()
        self.accept(key)
        with self.assertRaisesRegex(archive.StudioUnavailable, "pending_tasks_changed"):
            archive.rollback(*self.args)
        self.cli("--copy-previous", code=1)
        self.assertFalse(self.target.exists())

    def test_same_pending_receipts_can_be_recovered_without_dispatch(self):
        key = self.submit()
        self.app.run(key)
        self.submit("b")
        self.backup()
        self.app.project("more")
        with patch.object(Studio, "run", side_effect=AssertionError):
            archive.rollback(*self.args, require_studio=True)
            self.assertEqual(archive.resume_rollback(*self.args)["state"], "already_verified")
        status = archive.preflight(self.target, self.anchor)[1]
        self.assertEqual(status, dict(status="verified", unresolved=0, pending_review=1))

    def test_same_queue_id_with_different_input_is_not_same_receipt(self):
        self.submit()
        self.backup()
        other = self.base / "different"
        config = initialize(other)
        app = Studio(config)
        with app.transaction() as db:
            db.execute("INSERT INTO projects(id,title) VALUES(?, 'fixture')", (self.project,))
        app.submit(self.project, "a"*32, "report", CSV + b"B,7\n")
        with self.assertRaisesRegex(archive.StudioUnavailable, "pending_tasks_changed"):
            archive.rollback(other, *self.args[1:])

    def test_damaged_rescue_preserves_journal_requires_explicit_mode(self):
        self.backup()
        (self.current / archive.STUDIO).write_bytes(b"broken")
        (self.current / (archive.STUDIO + "-wal")).write_bytes(b"pending")
        self.stop_after_rescue(damaged=True)
        before = archive.inventory(self.rescue, quarantine=True)
        self.cli("--copy-previous", code=1)
        self.assertFalse(self.target.exists())
        result = self.cli("--copy-previous", "--damaged")
        self.assertTrue(result["quarantined"])
        self.assertEqual(result["state"], "copied")
        self.assertEqual(archive.inventory(self.rescue, quarantine=True), before)
        self.assertEqual(archive.inventory(self.rescue / "unverified", quarantine=True),
                         archive.inventory(self.current, quarantine=True))
        (self.rescue / "QUARANTINE.json").write_bytes(b"{}")
        self.cli("--damaged", code=1)

    def test_unresolved_old_source_does_not_prevent_raw_salvage(self):
        self.submit()
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='running'")
        self.backup()
        (self.current / archive.STUDIO).write_bytes(b"broken")
        with self.assertRaisesRegex(archive.StudioUnavailable, "unresolved_tasks"):
            archive.rollback(*self.args, damaged=True)
        self.assertEqual(archive.inventory(self.rescue / "unverified"), archive.inventory(self.current))
        self.assertFalse(self.target.exists())

    def test_owner_change_cannot_restore_the_previous_queue_permission(self):
        key = self.submit()
        self.backup()
        (self.current / "owner.toml").write_text(
            'subject="owner"\ngoal="changed"\nhubs=[]\nexecutors=[]\n', encoding="utf8")
        with self.assertRaisesRegex(ValueError, "所有者策略变化"):
            self.app.run(key)
        with self.assertRaisesRegex(archive.StudioUnavailable, "pending_policy_changed"):
            archive.rollback(*self.args)
        self.assertEqual(self.cli("--copy-previous", code=1)["studio"]["reason"], "pending_policy_changed")
        self.assertFalse(self.target.exists())

    def test_never_take_shortened_or_truthy_flags_as_consent(self):
        self.backup()
        archive.build(self.current, self.rescue)
        for option in ("--cop", "--copy", "--copy-p"):
            result = subprocess.run(
                [*PYTHON, "-m", "cognitive_os.instance_archive", "--offline-research-copy",
                 "resume-rollback", option, *self.args], cwd=ROOT, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 2)
        for option in ("false", 1, None):
            with self.assertRaises(ValueError):
                archive.resume_rollback(*self.args, copy_previous=option)
        self.assertFalse(self.target.exists())

    def test_existing_empty_staging_area_cannot_be_overwritten(self):
        self.backup()
        self.stop_after_rescue()
        self.target.mkdir()
        (self.target / "INCOMPLETE").touch()
        before = archive.inventory(self.base)
        with self.assertRaises(archive.StudioUnavailable):
            archive.resume_rollback(*self.args, copy_previous=True)
        self.assertEqual(archive.inventory(self.base), before)

    def blocked_entries(self, root):
        from cognitive_os import existing_ship, ship
        from cognitive_os.ship_update import ReleaseStore
        config = root / "instance.toml"
        before = archive.inventory(self.base, quarantine=True)
        for action in (lambda: existing_ship.inspect_instance(root),
                       lambda: ship.instance_config(root),
                       lambda: Studio(config),
                       lambda: ReleaseStore(config),
                       lambda: archive.build(root, self.base / "repack")):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "隔离抢救"):
                action()
        with patch.object(existing_ship, "prerequisites", side_effect=AssertionError), \
                redirect_stderr(StringIO()) as message:
            self.assertEqual(existing_ship.main(["--instance", str(root), "--check"]), 1)
        self.assertIn("核对冷备", message.getvalue())
        self.assertNotIn(str(root), message.getvalue())
        self.assertEqual(archive.inventory(self.base, quarantine=True), before)

    def test_staging_cannot_launch_or_be_repackaged(self):
        self.backup()
        self.interrupt("copy")
        self.blocked_entries(self.target / "data")
        self.assertEqual(archive.preflight(self.old, self.anchor)[1]["status"], "verified")

    def test_quarantined_valid_bytes_cannot_be_mistaken_for_a_workspace(self):
        self.submit()
        archive.quarantine_copy(self.current, self.rescue)
        self.blocked_entries(self.rescue / "unverified")

    def test_no_runtime_database_created_under_marker(self):
        from cognitive_os import ship
        from cognitive_os.private_state import state_database
        parent = self.base / "half-written"
        parent.mkdir()
        (parent / "INCOMPLETE").touch()
        with self.assertRaisesRegex(ValueError, "隔离抢救"):
            ship.instance_config(parent / "data")
        self.assertFalse((parent / "data").exists())
        config = initialize(parent / "DATA")
        with self.assertRaisesRegex(ValueError, "隔离抢救"):
            state_database(config, "studio.sqlite3")
        self.assertFalse((config.parent / ".cognitive-os").exists())

    def test_normal_data_directory_and_complete_archives_still_open(self):
        from cognitive_os import existing_ship, ship
        directory = self.base / "data"
        config = ship.instance_config(directory)
        Studio(config)
        self.assertIsNone(existing_ship.inspect_instance(directory))
        anchor = archive.build(directory, self.old)
        archive.build(self.old, self.target, anchor, require_studio=True)
        self.assertEqual(Studio(self.target / "data/instance.toml").snapshot()["tasks"], [])
