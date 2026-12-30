"""Full, byte-preserving cold copies of new synthetic workspaces only."""
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive as archive
from mini_center import attach, jobs, workspace


class ArchiveJobs(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", tmp))
        self.handle = workspace.create()
        self.root = workspace._root(self.handle.split(".")[0])
        with workspace.reopen(self.handle) as (desk, slots):
            self.project, other = slots
            self.key = jobs.register(desk, self.project, desk.preview(self.project, 0, "booking3", "blue"))
            self.done = jobs.register(desk, other, desk.preview(other, 0, "catalog", "jade"))
            self.receipt = jobs.process(desk, other, self.done, "run")
            self.other = other

    def check_advisory(self, expected):
        backup, restored = self.root.parent / "cold", self.root.parent / "restored"
        anchor = archive.build(self.root, backup)
        before = archive.inventory(backup)
        with patch.object(workspace, "reopen", side_effect=AssertionError), \
                patch.object(jobs, "process", side_effect=AssertionError):
            _, studio = archive.preflight(backup, anchor, require_studio=True)
            match = archive.compare_studio(self.root, backup, anchor)
            self.assertEqual(match["state"], "matched")
            self.assertEqual(studio["unresolved"], 0)
            self.assertEqual(match["mini_changes"], studio["mini_changes"])
            self.assertEqual(studio["mini_changes"], dict(expected, execution_authority=False))
        with patch.object(archive, "_change_summary", side_effect=AssertionError):
            self.assertEqual(archive.build(backup, restored, anchor, require_studio=True), anchor)
        self.assertEqual(archive.inventory(backup), before)
        self.assertEqual(archive.inventory(restored / "data"), archive.inventory(self.root))
        return backup, anchor

    def test_deferred_job_and_saved_history_are_distinct_from_core(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.save(self.other, 1, "booking", "blue")
        with patch("mini_center.jobs.time.time", return_value=9999999999):
            self.check_advisory(dict(status="recorded", registered_queued=1, saved=1, closed=0))
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, self.project, self.key, "status")["state"], "queued")

    def test_cancelled_is_closed_not_pending(self):
        with workspace.reopen(self.handle) as (desk, slots):
            jobs.process(desk, self.project, self.key, "cancel")
        self.check_advisory(dict(status="recorded", registered_queued=0, saved=1, closed=1))

    def test_changed_state_does_not_produce_partial_counts(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='cancelled' WHERE id=?", (self.key,))
        self.check_advisory(dict(status="unconfirmed"))

    def test_missing_saved_version_cannot_count_as_finished(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("UPDATE mini_versions SET seal='wrong' WHERE project=?", (self.other,))
        self.check_advisory(dict(status="unconfirmed"))

    def test_legitimate_old_digest_cannot_prove_state(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                fields, _, _ = jobs._record(db, self.project, self.key)
                db.execute("UPDATE recipe_jobs SET stamp=? WHERE id=?", (jobs._digest(*fields), self.key))
        self.check_advisory(dict(status="unconfirmed"))

    def test_swapped_workspace_identity_not_accepted(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                fields, _, state = jobs._record(db, self.project, self.key)
                generation = "f" * 64 + fields[4][64:]
                stamp = jobs._receipt((*fields[:4], generation), state)
                db.execute("UPDATE recipe_jobs SET generation=?, stamp=? WHERE id=?",
                           (generation, stamp, self.key))
        self.check_advisory(dict(status="unconfirmed"))

    def test_missing_ledger_is_not_a_clean_receipt(self):
        other = workspace.create()
        self.root = workspace._root(other.split(".")[0])
        self.check_advisory(dict(status="no_ledger"))

    def test_bounded_checks_never_report_a_partial_total(self):
        with patch("mini_center.archive_review.MAX_JOBS", 1):
            self.check_advisory(dict(status="unconfirmed"))

    def test_optional_component_unavailable_still_preserves_bytes(self):
        with patch.dict("sys.modules", {"mini_center.archive_review": None}):
            self.check_advisory(dict(status="unconfirmed"))

    def test_ambiguous_file_never_binds_to_original(self):
        from shutil import copyfile
        alias = self.root / "SYNTHETIC.MARKER"
        if alias.exists():
            self.skipTest("case-insensitive filesystem")
        copyfile(self.root / "synthetic.marker", alias)
        with patch("mini_center.archive_review.summarize", side_effect=AssertionError):
            self.check_advisory(dict(status="unconfirmed"))

    def test_empty_malformed_table_not_evidence_of_no_pending_work(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("ALTER TABLE recipe_jobs RENAME TO prior")
                db.execute("CREATE TABLE recipe_jobs(project TEXT, id TEXT)")
        self.check_advisory(dict(status="unconfirmed"))

    def test_empty_valid_table_has_no_ledger_evidence(self):
        other = workspace.create()
        with workspace.reopen(other) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute(jobs.TABLE)
        self.root = workspace._root(other.split(".")[0])
        self.check_advisory(dict(status="no_ledger"))

    def test_malformed_marker_is_advisory_only(self):
        (self.root / "synthetic.marker").write_bytes(b"not a workspace")
        self.check_advisory(dict(status="unconfirmed"))

    def test_normal_and_quarantined_rescue_never_require_optional_inspection(self):
        old = self.root.parent / "prior"
        anchor = archive.build(self.root, old)
        for damaged in (False, True):
            rescue = self.root.parent / f"rescue-{damaged}"
            target = self.root.parent / f"restored-{damaged}"
            if damaged:
                (self.root / ".cognitive-os/mini-packs-v1.sqlite3").write_bytes(b"broken")
            with patch.object(archive, "_change_summary", side_effect=AssertionError):
                result = archive.rollback(self.root, old, anchor, rescue, target,
                                          damaged=damaged, require_studio=True)
                self.assertEqual(result["previous"], anchor)
                self.assertEqual(archive.resume_rollback(self.root, old, anchor, rescue, target,
                                                        damaged=damaged)["state"], "already_verified")
            branch = "unverified" if damaged else "data"
            self.assertEqual(archive.inventory(self.root), archive.inventory(rescue / branch))

    def test_changed_backup_during_ledger_review_is_rejected(self):
        backup = self.root.parent / "backup"
        anchor = archive.build(self.root, backup)
        original = archive._change_summary

        def changed(root, files):
            result = original(root, files)
            (root / "synthetic.marker").write_bytes(b"changed during review")
            return result

        with patch.object(archive, "_change_summary", side_effect=changed), self.assertRaises(ValueError):
            archive.preflight(backup, anchor)

    def test_copy_keeps_receipt_but_not_execution(self):
        backup, restored = (self.root.parent / name for name in ("backup", "restore"))
        anchor = archive.build(self.root, backup)
        self.assertEqual(archive.build(backup, restored, anchor), anchor)
        config = restored / "data" / "instance.toml"
        desk = attach(workspace.Rehearsal(config), config)
        self.assertEqual(jobs.process(desk, self.other, self.done, "status"), self.receipt)
        result = jobs.process(desk, self.project, self.key, "run")
        self.assertEqual(result["state"], "stale")
        self.assertEqual(jobs.recent(desk, self.project)[0], result)
        self.assertEqual(desk.version(self.project)[0], 0)
        archive.checked(restored, anchor)
        archive.checked(backup, anchor)
        with workspace.reopen(self.handle) as (original, slots):
            self.assertEqual(jobs.process(original, slots[0], self.key, "run")["state"], "saved")

    def test_released_desk_cannot_register_or_consume(self):
        with workspace.reopen(self.handle) as (desk, slots):
            plan = desk.preview(self.project, 0, "catalog", "blue")
        with self.assertRaises(ValueError):
            jobs.register(desk, self.project, plan)
        self.assertEqual(jobs.process(desk, self.project, self.key, "run")["state"], "stale")
        with workspace.reopen(self.handle) as (active, slots):
            self.assertEqual(jobs.process(active, self.project, self.key, "status")["state"], "queued")

    def test_legacy_queue_requires_new_review_before_dispatch(self):
        from mini_center import host
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                created, plan = db.execute("SELECT created,plan FROM recipe_jobs WHERE id=?", (self.key,)).fetchone()
                old = jobs._generation(desk, db)
                stamp = jobs._digest(self.key, self.project, created, plan, old)
                db.execute("UPDATE recipe_jobs SET generation=?,stamp=? WHERE id=?", (old, stamp, self.key))
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.key)["state"], "stale")
            worker.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(self.project)[0], 0)
            fresh = jobs.register(desk, self.project, desk.preview(self.project, 0, "booking3", "blue"))
            self.assertNotEqual(fresh, self.key)
            self.assertEqual(jobs.process(desk, self.project, fresh, "run")["state"], "saved")

    def test_rollback_does_not_revive_cancelled_work(self):
        old, rescue, target = (self.root.parent / name for name in ("old", "rescue", "target"))
        anchor = archive.build(self.root, old)
        with workspace.reopen(self.handle) as (desk, slots):
            cancelled = jobs.process(desk, self.project, self.key, "cancel")
            self.assertEqual(cancelled["state"], "cancelled")
        copies = archive.rollback(self.root, old, anchor, rescue, target)
        for folder, state, digest in ((target, "stale", copies["previous"]),
                                      (rescue, "cancelled", copies["rescue"])):
            config = folder / "data" / "instance.toml"
            copy = attach(workspace.Rehearsal(config), config)
            self.assertEqual(jobs.process(copy, self.project, self.key, "run")["state"], state)
            self.assertEqual(copy.version(self.project)[0], 0)
            archive.checked(folder, digest)
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, self.project, self.key, "run"), cancelled)
