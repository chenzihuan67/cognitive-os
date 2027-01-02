"""Owner-only isolated queue, no downloaded models or external connections."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from threading import Barrier
from unittest.mock import patch

from cognitive_os.task_core import Core, control, installation as install
from tests.test_task_install_writes import SyntheticInstallFixture


class Catalog(SyntheticInstallFixture):
    def submit(self, number, model):
        return install.submit_catalog(self.core, f"{number:032x}", model, self.until)

    def test_candidate_checks_bound_manifest_and_current_installer(self):
        from cognitive_os.task_core import handoff
        item = self.ready_install("a"*32)
        path = self.core.path
        package = handoff.build_package(path, revision_ref="a"*40)
        self.assertNotIn(self.manifest["model"], json.dumps(package))
        self.assertEqual(handoff.verify_package(path, package)["resumable_tasks"], [item["task"]])
        with patch.object(install, "manifest_pin", return_value="0"*64):
            status = handoff.verify_package(path, package)
            self.assertEqual(status["resumable_tasks"], [])
            self.assertEqual(status["needs_authorization"], [item["task"]])
        self.assertEqual(handoff.build_package(path, revision_ref="a"*40), package)
        install.manifest_path(path, item["manifest_hash"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            handoff.verify_package(path, package)

    def test_locate_catalog_binds_original_even_after_cancellation_and_replacement(self):
        model = install.SYNTHETIC_CATALOG[0][0]
        def locate(**changes):
            args = dict(operation="locate_catalog", model=model, request="0"*32, deadline=self.until)
            with patch.object(control, "_open_core", side_effect=AssertionError("opened a writer")):
                return control.install_command(self.core.path, dict(args, **changes))
        self.assertEqual(locate(), {"task": None})
        first = self.submit(0, model)
        self.assertEqual(locate()["task"], first["task"])
        for bad in (dict(deadline=self.until+1), dict(deadline=True), dict(request="bad"),
                    dict(model=install.SYNTHETIC_CATALOG[1][0]), dict(confirmed=True)):
            with self.assertRaises((PermissionError, ValueError)):
                locate(**bad)
        install.cancel_catalog(self.core, first["task"], model=model, revision=first["revision"],
                               fingerprint=first["fingerprint"], confirmed=True)
        second = self.submit(1, model)
        self.assertNotEqual(first["task"], second["task"])
        with patch("time.time", return_value=self.until+1):
            self.assertEqual(locate()["state"], "cancelled")
            self.assertEqual(locate()["task"], first["task"])
        install.manifest_path(self.core.path, first["manifest_hash"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            locate()

    def test_simultaneous_distinct_or_matching_request(self):
        for index, same in enumerate((False, True)):
            model = install.SYNTHETIC_CATALOG[index][0]
            barrier = Barrier(6, timeout=8)

            def competing(i):
                barrier.wait()
                try:
                    return self.submit(20 if same else i, model)["task"]
                except ValueError as exc:
                    self.assertEqual(str(exc), "model already registered")
                    return None

            with ThreadPoolExecutor(6) as pool:
                result = [v for v in pool.map(competing, range(6)) if v]
            self.assertEqual(len(result), 6 if same else 1)
            self.assertEqual(len(set(result)), 1)
        self.assertEqual(sum(bool(it["task"]) for it in install.catalog_status(self.core.path)), 2)

    def ready(self):
        entries = []
        for i, (model, _) in enumerate(reversed(install.SYNTHETIC_CATALOG)):
            item = self.submit(i, model)
            info = install.authorize(self.core, item["task"], fingerprint=item["fingerprint"],
                                     pin=item["pin"], until=self.until, confirmed=True)
            entries.append({k: info[k] for k in ("task", "revision", "fingerprint")})
        return entries

    def run_queue(self, tasks, **kwargs):
        return control.install_command(self.core.path, dict(
            operation="run_catalog", tasks=tasks, confirmed=True, **kwargs))

    def test_queue_withdrawal_never_cancels_a_new_revision_or_claimed_attempt(self):
        entries = self.ready()
        first, second = entries[:2]
        def withdraw(target, **changes):
            info = install.inspect(self.core.path, target["task"])
            args = dict(operation="cancel_catalog", model=info["manifest"]["model"], confirmed=True, **target)
            return control.install_command(self.core.path, dict(args, **changes))

        for bad in (dict(confirmed=1), dict(revision=True), dict(model=install.SYNTHETIC_CATALOG[0][0]),
                    dict(fingerprint="0"*64)):
            with self.assertRaises((ValueError, PermissionError)):
                withdraw(first, **bad)
        info = install.inspect(self.core.path, first["task"])
        self.core.authorize("owner", first["task"], install.NODE, info["pin"], self.until-1)
        with self.assertRaises(PermissionError):
            withdraw(first)
        self.assertEqual(withdraw(first, revision=first["revision"]+1)["state"], "cancelled")
        execute = install.execute
        def racing(*args, **kwargs):
            def while_running(ticket, session):
                with self.assertRaises(PermissionError):
                    withdraw(second)
                self.assertEqual(install.inspect(self.core.path, second["task"])["state"], "running")
            return execute(*args, **kwargs, hook=while_running)
        with patch.object(install, "execute", racing):
            self.assertEqual(self.run_queue([second])["review"], [second["task"]])
        with self.assertRaises(PermissionError):
            withdraw(second)
        self.assertEqual(install.inspect(self.core.path, second["task"])["state"], "review")

    def test_bounded_snapshot_order_and_reopen(self):
        entries = self.ready()
        for invalid in (entries[::-1], entries[0:1]*2, [{**entries[0], "path": "/tmp"}],
                        [{**entries[0], "revision": True}], [{**entries[0], "fingerprint": "0"*64}]):
            with self.assertRaises((ValueError, PermissionError)):
                self.run_queue(invalid)
        with self.assertRaises(ValueError):
            self.run_queue(entries, url="https://invalid")
        self.assertFalse(self.core.resources("owner"))
        result = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.cli", "install-task", str(self.config)],
            input=json.dumps(dict(operation="run_catalog", tasks=entries, confirmed=True)),
            text=True, capture_output=True, timeout=10, check=True)
        self.assertEqual(json.loads(result.stdout)["review"], [e["task"] for e in entries])
        reopened = Core(self.config, "owner")
        items = sorted(install.catalog_status(reopened.path), key=lambda it: it["position"])
        self.assertEqual([it["task"] for it in items], [e["task"] for e in entries])
        for it in items:
            self.assertEqual(it["state"], "review")
            info = install.inspect(reopened.path, it["task"])
            for field in ("attempt", "manifest_hash", "pin", "deadline", "receipt_digest"):
                self.assertEqual(it[field], info[field])
            self.assertEqual(it["files"], info["manifest"]["files"])
            self.assertEqual(it["progress"]["phase"], "verifying")
            self.assertEqual(it["progress"]["completed"], len(("synthetic-catalog-v1:" + it["model"]).encode()))
            self.assertFalse(it["permitted"])
        with self.assertRaises(PermissionError):
            self.run_queue(entries)
        self.assert_single_authority()
        self.assertFalse(reopened.resources("owner"))

    def test_queued_revision_cannot_follow_caller_edits_after_dispatch(self):
        entries = self.ready()[:2]
        first, tail = entries
        execute = install.execute
        def change(*a, **kw):
            result = execute(*a, **kw)
            if result and result["task"] == first["task"]:
                info = install.inspect(self.core.path, tail["task"])
                self.core.authorize("owner", tail["task"], install.NODE, info["pin"], self.until - 300)
                tail["revision"] += 1
            return result
        with patch.object(install, "execute", change), self.assertRaisesRegex(PermissionError, "stale grant"):
            self.run_queue(entries)
        self.assertEqual(self.core.status("owner", first["task"])["state"], "review")
        self.assertIsNone(self.core.status("owner", tail["task"])["current_attempt"])
        self.assertEqual(self.run_queue([tail])["review"], [tail["task"]])

    def test_catalog_progress_and_permissions_use_one_snapshot(self):
        self.ready()
        with patch.object(install, "permission_snapshot", wraps=install.permission_snapshot) as permissions, \
                patch.object(install, "status", wraps=install.status) as status:
            items = install.catalog_status(self.core.path)
        self.assertEqual(len(items), 5)
        self.assertEqual(status.call_count, 5)
        self.assertTrue(all(call.args[0] is permissions.call_args.args[1] for call in status.call_args_list))

    def test_renew_expired_unused_catalog_grant_once_without_moving_or_executing(self):
        entries = self.ready()
        target = entries[2]
        info = install.inspect(self.core.path, target["task"])
        model = info["manifest"]["model"]
        fields = dict(operation="renew_catalog", model=model, pin=info["pin"], confirmed=True,
                      until=self.until, **target)
        def renew(**kw):
            return control.install_command(self.core.path, dict(fields, **kw))
        with self.assertRaises(PermissionError):
            renew()
        self.core.authorize("owner", target["task"], install.NODE, info["pin"], self.until-300)
        fields["revision"] = 2
        with patch("time.time", return_value=self.until-299):
            before = install.catalog_status(self.core.path)
            row = next(i for i in before if i["model"] == model)
            self.assertEqual(row["renewal"], dict(pin=info["pin"], previous_until=self.until-300,
                                                  until=self.until))
            for bad in (dict(revision=True), dict(confirmed=1), dict(pin="b"*64), dict(model=[]),
                        dict(model=before[0]["model"]), dict(until=self.until+1), dict(fingerprint="1"*64)):
                with self.assertRaises((ValueError, PermissionError)):
                    renew(**bad)
            start = Barrier(2)
            def compete(_):
                start.wait(timeout=5)
                try:
                    return renew()["revision"]
                except PermissionError:
                    return None
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(list(pool.map(compete, range(2))), [3, None])
            after = install.catalog_status(self.core.path)
            self.assertEqual([i["position"] for i in before], [i["position"] for i in after])
            self.assertTrue(all(not i["blocked"] and not i["attempt"] and not i["permitted"] for i in after))
            with self.assertRaises(PermissionError):
                self.run_queue(entries)
            target["revision"] = 3
            self.assertEqual(self.run_queue(entries)["review"], [i["task"] for i in entries])
            with self.assertRaises(PermissionError):
                renew(revision=3)

    def test_expired_tail_blocks_stale_batch_before_any_dispatch(self):
        entries = self.ready()
        last = entries[-1]
        info = install.inspect(self.core.path, last["task"])
        self.core.authorize("owner", last["task"], install.NODE, info["pin"], self.until - 300)
        last["revision"] += 1
        with patch("time.time", return_value=self.until - 300):
            with self.assertRaises(PermissionError):
                self.run_queue(entries)
            self.assertIsNone(self.core.status("owner", entries[0]["task"])["current_attempt"])
            reopened = Core(self.config, "owner")
            items = sorted(install.catalog_status(reopened.path), key=lambda it: it["position"])
            self.assertEqual([it["blocked"] for it in items], [None]*4 + ["grant"])
            self.assertEqual(self.run_queue(entries[:-1])["review"], [it["task"] for it in entries[:-1]])
            self.assertIsNone(self.core.status("owner", last["task"])["current_attempt"])
        with patch("time.time", return_value=self.until):
            self.assertEqual(install.catalog_status(self.core.path)[0]["blocked"], "deadline")

    def test_snapshot_rejected_before_any_dispatch_if_cancelled(self):
        entries = self.ready()
        self.core.cancel("owner", entries[-1]["task"])
        with self.assertRaises(PermissionError):
            self.run_queue(entries)
        self.assertIsNone(self.core.status("owner", entries[0]["task"])["current_attempt"])

    def test_cleanup_validates_entire_manifest_before_first_removal(self):
        info = self.ready_install("21"*16)
        done = install.execute(self.core, info["task"], self.source)
        task, attempt = info["task"], done["attempt"]
        install.review(self.core, task, attempt=attempt, receipt_digest=done["receipt_digest"],
                       accept=False, confirmed=True)
        folder = install.staged_dir(self.core.path, attempt)
        extra = folder / "z-unrelated"
        extra.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            install.cleanup_attempt(self.core, task, attempt, confirmed=True)
        self.assertEqual(extra.read_bytes(), b"unrelated")
        extra.unlink()
        weights = folder / "weights.bin"
        weights.write_bytes(b"!"*len(self.files["weights.bin"]))
        with self.assertRaises(ValueError):
            install.cleanup_attempt(self.core, task, attempt, confirmed=True)
        self.assertEqual((folder / "config.json").read_bytes(), self.files["config.json"])
        self.assertTrue(weights.exists())
        weights.write_bytes(self.files["weights.bin"])
        result = install.cleanup_attempt(self.core, task, attempt, confirmed=True)
        self.assertEqual(result["removed_files"], sorted(self.files))
        self.assertFalse(folder.exists())

    def test_cleanup_refuses_inconsistent_stop_evidence_before_removal(self):
        info = self.ready_install("25"*16)
        task = info["task"]
        done = install.execute(self.core, task, self.source)
        attempt = done["attempt"]
        install.review(self.core, task, attempt=attempt, receipt_digest=done["receipt_digest"],
                       accept=False, confirmed=True)
        folder = install.staged_dir(self.core.path, attempt)
        for table, field, bad in (("stops", "evidence_hash", "0"*64), ("stops", "at", 1),
                                  ("stops", "source", "not_sent"), ("leases", "released", 1),
                                  ("reviews", "verdict", "accepted"),
                                  ("attempts", "input_hash", "1"*64), ("tasks", "current_attempt", None)):
            key = "id" if table in ("attempts", "tasks") else "attempt"
            value = task if table == "tasks" else attempt
            with self.subTest(table=table, field=field):
                with self.core._transaction() as db:
                    old = db.execute(f"SELECT {field} FROM {table} WHERE {key}=?", (value,)).fetchone()[0]
                    db.execute(f"UPDATE {table} SET {field}=? WHERE {key}=?", (bad, value))
                try:
                    with self.assertRaises((PermissionError, ValueError)):
                        install.cleanup_attempt(self.core, task, attempt, confirmed=True)
                    self.assertEqual({f.name: f.read_bytes() for f in folder.iterdir()}, self.files)
                finally:
                    with self.core._transaction() as db:
                        db.execute(f"UPDATE {table} SET {field}=? WHERE {key}=?", (old, value))
        self.assertTrue(install.cleanup_attempt(self.core, task, attempt, confirmed=True)["cleaned"])
