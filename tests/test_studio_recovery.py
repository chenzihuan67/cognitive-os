"""Only synthetic, isolated instances and the original ephemeral loopback handler."""
import base64
from contextlib import closing, contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from init_instance import initialize
from cognitive_os import instance_archive as archive
from cognitive_os.studio import Studio
from cognitive_os.studio_server import server


CSV = b"id,amount\nA,37\nA,-9\n"


@contextmanager
def local_api(app):
    http, url = server(app)
    origin, session = url.split("/#")
    worker = Thread(target=http.serve_forever, args=(0.02,), daemon=True)
    worker.start()

    def post(method, expected=200, **args):
        with closing(HTTPConnection(*http.server_address, timeout=5)) as conn:
            conn.request("POST", "/api", json.dumps(dict(action=method, args=args)),
                         {"Origin": origin, "X-Session": session, "Content-Type": "application/json"})
            response = conn.getresponse()
            body = json.loads(response.read())
            if response.status != expected:
                raise AssertionError((method, expected, response.status))
            return body

    try:
        yield post
    finally:
        http.shutdown()
        http.server_close()
        worker.join()


class Recovery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / "fresh"
        self.config = initialize(self.root)
        self.package = self.base / "backup"
        self.target = self.base / "restore"

    def verify_cli(self, anchor):
        return subprocess.run(
            [sys.executable, "-E", "-B", "-S", "-X", "utf8", "-m", "cognitive_os.instance_archive",
             "--offline-research-copy", "verify", "--require-studio", str(self.package), anchor],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf8", timeout=20)

    def test_missing_studio_optional_only_for_generic_copies(self):
        anchor = archive.build(self.root, self.package)
        self.assertEqual(archive.preflight(self.package, anchor)[1], {"status": "absent"})
        self.assertNotEqual(self.verify_cli(anchor).returncode, 0)
        with self.assertRaisesRegex(archive.StudioUnavailable, "missing"):
            archive.build(self.package, self.target, anchor, require_studio=True)
        self.assertFalse(self.target.exists())
        self.assertEqual(archive.build(self.package, self.target, anchor), anchor)
        self.assertFalse((self.target / "data" / archive.STUDIO).exists())

    def test_cold_model_index_errors_are_fixed_and_do_not_initialize_a_library(self):
        from cognitive_os.model_assets import Assets
        studio = Studio(self.config)
        library = Assets(studio.path.parent, studio)
        with library.db() as db:
            db.execute("ALTER TABLE verification RENAME COLUMN valid TO private_fixture_detail")
        anchor = archive.build(self.root, self.package)
        before = archive.inventory(self.package)
        p = self.verify_cli(anchor)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stderr, "")
        self.assertEqual(json.loads(p.stdout), dict(activated=False,studio=dict(
            status="blocked",reason="invalid_model_index")))
        self.assertEqual(archive.inventory(self.package), before)
        library.path.rename(self.base / "saved-index")
        dest = self.base / "missing-index"
        anchor = archive.build(self.root, dest)
        with self.assertRaisesRegex(archive.StudioUnavailable, "invalid_model_index"):
            archive.preflight(dest, anchor)
        self.assertFalse((dest / "data" / archive.MODEL_INDEX).exists())

    def test_cold_model_index_rejects_ambiguous_spelling(self):
        app = Studio(self.config)
        (app.path.parent / "MODEL-ASSETS").mkdir()
        anchor = archive.build(self.root, self.package)
        with self.assertRaisesRegex(archive.StudioUnavailable, "ambiguous_path"):
            archive.preflight(self.package, anchor)

    def test_preserve_bytes_but_stop_before_restore_upgrade_or_rollback(self):
        app = Studio(self.config)
        with app.transaction() as db:
            db.execute("DROP INDEX occupied")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        anchor = archive.build(self.root, self.package)
        before = archive.inventory(self.package)
        self.assertEqual(archive.checked(self.package, anchor), archive.inventory(self.root))
        failed = self.verify_cli(anchor)
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(failed.stderr, "")
        self.assertEqual(json.loads(failed.stdout), {
            "activated": False, "studio": {"status": "blocked", "reason": "invalid_database_or_receipts"}})
        for upgrade in (False, True):
            with self.assertRaisesRegex(ValueError, "Studio"):
                archive.build(self.package, self.target, anchor, upgrade)
        rescue = self.base / "rescue"
        with self.assertRaisesRegex(ValueError, "Studio"):
            archive.rollback(self.root, self.package, anchor, rescue, self.target)
        self.assertFalse(rescue.exists())
        self.assertFalse(self.target.exists())
        self.assertEqual(archive.inventory(self.package), before)

    def test_schema_and_receipts_must_match_before_reopening(self):
        app = Studio(self.config)
        project = app.project("fixture")
        key = app.submit(project, "a"*32, "report", CSV)
        app.run(key)
        for i, sql in enumerate((
                "PRAGMA user_version=2",
                "ALTER TABLE projects RENAME COLUMN title TO renamed",
                "DROP INDEX occupied; CREATE INDEX occupied ON tasks(lane)",
                "UPDATE tasks SET input=x'00'",
                "UPDATE tasks SET output=x'00'",
                "UPDATE tasks SET state='accepted'",
                "UPDATE tasks SET state='queued'",
                "UPDATE tasks SET state='queued', output=NULL, hash=NULL",
                "UPDATE events SET note='wrong' WHERE action='queued'",
                "UPDATE events SET note='wrong' WHERE action='review'",
                "UPDATE tasks SET spec='do-not-print-fixture'")):
            with self.subTest(sql=sql):
                directory = self.base / str(i)
                archive.build(self.root, directory)
                altered = Studio(directory / "data" / "instance.toml")
                with altered.transaction() as db:
                    db.executescript(sql)
                package = self.base / ("resealed-" + str(i))
                anchor = archive.build(directory / "data", package)
                with self.assertRaisesRegex(archive.StudioUnavailable, "invalid_database_or_receipts"):
                    archive.preflight(package, anchor)

    def test_previous_attempt_after_preflight_blocks_dispatch(self):
        app = Studio(self.config)
        key = app.submit(app.project("fixture"), "a"*32, "report", CSV)

        def changed(_spec):
            with app.transaction() as db:
                db.execute("INSERT INTO events(task,stamp,action) VALUES(?, 'fixture', 'running')", (key,))

        with patch("cognitive_os.studio_tools.preflight", side_effect=changed) as probe, \
                patch("cognitive_os.studio_tools.execute") as execute:
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "排队状态"):
                    app.run(key)
            probe.assert_called_once()
            execute.assert_not_called()

    def pending(self):
        app = Studio(self.config)
        project = app.project("synthetic")
        key = app.submit(project, "e"*32, "report", CSV)
        app.run(key)
        return app, project, key, sha256(app.result(key, True)[1]).hexdigest()

    def test_changed_review_cannot_be_promoted_via_old_preview(self):
        app, project, key, checksum = self.pending()
        with local_api(app) as post:
            post("result", ident=key, preview=True)
            with app.transaction() as db:
                db.execute("UPDATE events SET note='damaged' WHERE task=? AND action='review'", (key,))
            post("decide", 400, ident=key, action="accept", note=checksum)
            post("result", 400, ident=key, preview=True)
            post("result", 400, ident=key)
            post("run", 400, ident=key)
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "review")
        self.assertFalse(any(row["action"] == "accept" for row in app.snapshot()["events"]))
        with self.assertRaises(ValueError):
            Studio(self.config)
        with self.assertRaises(ValueError):
            app.close_project(project)

    def test_accepted_state_rewound_cannot_be_accepted_twice(self):
        app, _, key, checksum = self.pending()
        app.decide(key, "accept", checksum)
        with app.transaction() as db:
            db.execute("UPDATE tasks SET state='review' WHERE id=?", (key,))
        with self.assertRaises(ValueError):
            app.result(key, True)
        for _ in range(2):
            with self.assertRaises(ValueError):
                app.decide(key, "accept", checksum)
        self.assertEqual(sum(e["action"] == "accept" for e in app.snapshot()["events"]), 1)
        with self.assertRaises(ValueError):
            Studio(self.config)

    def test_guard_mutation_rolls_back_and_owner_can_recheck(self):
        app, _, key, checksum = self.pending()
        for sql in ("UPDATE events SET note='bad' WHERE action='review'",
                    "UPDATE tasks SET revoked=1"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                app.decide(key, "accept", checksum, guard=lambda db: db.execute(sql))
            self.assertEqual(sha256(app.result(key, True)[1]).hexdigest(), checksum)
        app.decide(key, "accept", checksum)
        self.assertEqual(sha256(Studio(self.config).result(key)[1]).hexdigest(), checksum)

    def test_damaged_chain_stops_result_close_and_cold_restore_without_erasing_input(self):
        app, project, key, checksum = self.pending()
        app.decide(key, "accept", checksum)
        for i, sql in enumerate((
                "UPDATE events SET note='different' WHERE action='review'",
                "UPDATE events SET action='trace' WHERE action='running'",
                "UPDATE events SET seq=100 WHERE action='queued'",
                "UPDATE events SET seq=100 WHERE action='review'",
                "INSERT INTO events(task,stamp,action,note) SELECT task,stamp,action,note "
                "FROM events WHERE action='accept'",
                "INSERT INTO events(task,stamp,action) SELECT id,'fixture','unknown' FROM tasks",
                "UPDATE tasks SET revoked=1",
                "UPDATE projects SET closed=1")):
            with self.subTest(sql=sql):
                directory = self.base / f"altered-{i}"
                archive.build(self.root, directory)
                config = directory / "data" / "instance.toml"
                altered = Studio(config)
                with altered.transaction() as db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    altered.result(key)
                with self.assertRaises(ValueError):
                    altered.close_project(project)
                with altered.transaction(False) as db:
                    self.assertEqual(db.execute("SELECT input FROM tasks").fetchone()[0], CSV)
                with self.assertRaises(ValueError):
                    Studio(config)
                copy = self.base / f"saved-{i}"
                anchor = archive.build(config.parent, copy)
                with self.assertRaises(archive.StudioUnavailable):
                    archive.preflight(copy, anchor, require_studio=True)
                with self.assertRaises(archive.StudioUnavailable):
                    archive.build(copy, self.target, anchor, require_studio=True)
                self.assertFalse(self.target.exists())
                self.assertEqual(archive.checked(copy, anchor), archive.inventory(config.parent))

    def test_missing_steps_explained_without_inventing_a_result_or_authority(self):
        from cognitive_os.studio import IncompleteReceipts
        app, project, key, checksum = self.pending()
        # The original report is valid and already saved. Remove only the
        # transition label in this disposable ledger, preserving both hashes.
        with app.transaction() as db:
            db.execute("UPDATE events SET action='fixture_trace' WHERE action='running'")
        before = archive.inventory(self.root)
        with self.assertRaises(IncompleteReceipts):
            Studio(self.config)
        with self.assertRaises(IncompleteReceipts):
            app.result(key, True)
        with self.assertRaises(IncompleteReceipts):
            app.decide(key, "accept", checksum)
        anchor = archive.build(self.root, self.package)
        saved = archive.inventory(self.package)
        response = self.verify_cli(anchor)
        self.assertEqual(response.returncode, 1)
        self.assertEqual(response.stderr, "")
        self.assertEqual(json.loads(response.stdout), {
            "activated":False, "studio":{"status":"blocked","reason":"incomplete_receipts"}})
        with self.assertRaisesRegex(archive.StudioUnavailable, "incomplete_receipts"):
            archive.build(self.package, self.target, anchor, upgrade=True, require_studio=True)
        self.assertFalse(self.target.exists())
        self.assertEqual(before, archive.inventory(self.root))
        self.assertEqual(saved, archive.inventory(self.package))

    def test_only_an_ordered_subset_with_both_endpoints_gets_the_incomplete_reason(self):
        app, project, key, checksum = self.pending()
        app.decide(key, "accept", checksum)
        app.close_project(project)
        for i, (alter, incomplete) in enumerate((
                ("UPDATE events SET action='trace' WHERE action='closed'", True),
                ("UPDATE events SET action='trace' WHERE action IN ('running','review')", True),
                ("UPDATE events SET action='trace' WHERE action='accept'", False),
                ("UPDATE events SET action='trace' WHERE action='queued'", False),
                ("UPDATE events SET action='trace' WHERE action='running';"
                 "UPDATE events SET note='private-fixture' WHERE action='review'", False),
                ("UPDATE events SET action='trace' WHERE action='closed';"
                 "UPDATE events SET seq=100 WHERE action='review'", False),
                ("UPDATE events SET action='trace' WHERE action IN ('closed','running');"
                 "INSERT INTO events(task,stamp,action,note) SELECT task,stamp,action,note "
                 "FROM events WHERE action='accept'", False))):
            with self.subTest(case=i):
                folder = self.base / f"offline-{i}"
                archive.build(self.root,folder)
                copy = Studio(folder / "data" / "instance.toml")
                with copy.transaction() as db:
                    db.executescript(alter)
                package = self.base / f"copy-{i}"
                anchor = archive.build(folder / "data", package)
                with self.assertRaises(archive.StudioUnavailable) as err:
                    archive.preflight(package,anchor,require_studio=True)
                self.assertEqual(err.exception.reason, "incomplete_receipts" if incomplete
                                 else "invalid_database_or_receipts")

    def test_ordered_receipts_survive_annotations_and_close_but_not_lost_closure(self):
        app, project, key, checksum = self.pending()
        with app.transaction() as db:
            db.executemany("INSERT INTO events(task,stamp,action) VALUES(?,'fixture','trace')",
                           [(key,)] * 110)
        app.decide(key, "accept", checksum)
        app.close_project(project)
        self.assertEqual(sha256(Studio(self.config).result(key)[1]).hexdigest(), checksum)
        anchor = archive.build(self.root, self.package)
        self.assertEqual(archive.preflight(self.package, anchor)[1]["status"], "verified")
        with app.transaction() as db:
            db.execute("UPDATE events SET action='trace' WHERE action='closed'")
        with self.assertRaises(ValueError):
            app.result(key)
        with self.assertRaises(ValueError):
            Studio(self.config)

    def test_unreadable_rescue_requires_explicit_quarantine(self):
        app = Studio(self.config)
        anchor = archive.build(self.root, self.package)
        with app.transaction() as db:
            db.execute("DROP INDEX occupied")
        rescue = self.base / "rescue"
        with self.assertRaisesRegex(ValueError, "Studio"):
            archive.rollback(self.root, self.package, anchor, rescue, self.target, require_studio=True)
        self.assertFalse(self.target.exists())
        self.assertEqual(archive.inventory(self.root), archive.inventory(rescue / "data"))
        quarantine = self.base / "quarantine"
        copies = archive.rollback(self.root, self.package, anchor, quarantine, self.target,
                                  damaged=True, require_studio=True)
        self.assertTrue(copies["quarantined"])
        self.assertEqual(archive.inventory(quarantine / "unverified"), archive.inventory(self.root))
        self.assertEqual(archive.preflight(self.target, anchor)[1]["status"], "verified")

    def test_unknown_effects_reported_without_replay_or_recovery(self):
        app = Studio(self.config)
        project = app.project("unlisted-fixture")
        key = app.submit(project, "a"*32, "report", CSV)
        with app.transaction() as db:
            db.execute("UPDATE tasks SET state='running'")
        for state in ("running", "unknown"):
            root = self.base / state
            anchor = archive.build(self.root, root)
            before = archive.inventory(root)
            with patch.object(Studio, "__init__", side_effect=AssertionError):
                _, status = archive.preflight(root, anchor, require_studio=True)
            self.assertEqual(status, {"status": "verified", "pending_review": 0, "unresolved": 1})
            self.assertEqual(before, archive.inventory(root))
            self.assertEqual(app.snapshot()["tasks"][0]["state"], state)
            with self.assertRaises(ValueError):
                app.run(key)
            app.recover()

    def test_review_via_api_after_restore_does_not_replay_or_alter_source(self):
        app = Studio(self.config)
        with local_api(app) as post:
            project = post("project", title="unlisted-fixture")
            post("project", title="unlisted-fixture")
            fields = dict(project=project, request="b"*32, kind="report",
                          data=base64.b64encode(CSV).decode())
            key = post("submit", **fields)
            post("run", ident=key)
            original = post("result", ident=key, preview=True)
        before = archive.inventory(self.root)
        anchor = archive.build(self.root, self.package)
        result = self.verify_cli(anchor)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), dict(activated=False, entries=len(before),
                         studio=dict(status="verified", pending_review=1, unresolved=0)))
        self.assertEqual(archive.build(self.package, self.target, anchor, require_studio=True), anchor)
        config = self.target / "data" / "instance.toml"
        with local_api(Studio(config)) as post:
            rows = post("snapshot")["tasks"]
            self.assertEqual([(r["id"], r["project"], r["state"]) for r in rows], [(key, project, "review")])
            preview = post("result", ident=key, preview=True)
            self.assertEqual(preview, original)
            output = base64.b64decode(preview["data"], validate=True)
            self.assertEqual(json.loads(output)["A"]["known_sum"], 28)
            checksum = sha256(output).hexdigest()
            self.assertEqual(checksum, rows[0]["hash"])
            post("result", 400, ident=key)
            post("decide", 400, ident=key, action="accept", note="wrong")
            post("decide", ident=key, action="accept", note=checksum)
            self.assertEqual(post("result", ident=key), original)
            self.assertEqual(post("submit", **fields), key)
            post("run", 400, ident=key)
            another = post("submit", **dict(fields, request="c"*32))
            post("run", ident=another)
        reopened = Studio(config)
        self.assertEqual(reopened.result(key)[1], output)
        self.assertEqual(reopened.result(another, True)[1], output)
        self.assertEqual(archive.inventory(self.root), before)
        self.assertEqual(archive.checked(self.package, anchor), before)
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "review")
