from unittest.mock import patch

from cognitive_os.task_core import cpu, cpu_batch, local
from cognitive_os.task_core.nodes import Principal
from tests.test_task_writes import OwnerFixture


class Continuation(OwnerFixture):
    def ready_batch(self):
        result = []
        for i in range(4):
            item = self.web(dict(self.submit, request=str(i)*32, values=[84+i, 37]))
            auth = self.web(dict(operation="authorize", task=item["task"], fingerprint=item["fingerprint"],
                                 pin=item["pin"], until=self.until, confirmed=True))
            result.append({k: auth[k] for k in ("task", "revision", "fingerprint")})
        return result

    def batch(self, items, stop=lambda: False):
        return cpu_batch.run(self.core.path, items, principal=Principal("host", "local", max_budget_units=2),
                             stop=stop, confirmed=True)

    def test_handoff_counts_match_package_without_task_ids_or_charges(self):
        from cognitive_os.task_core import handoff
        from cognitive_os.task_core.owner_session import OwnerSession
        items = self.ready_batch()
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                               principal=Principal("host", "local", max_budget_units=1)))
        self.http.remote_access.app.owner_session = owner

        def query(op, status=200, **args):
            args.setdefault("session", owner.identity)
            return self.web(dict(operation=op, **args), expected=status, action="ownerSession")

        before = self.core.path.read_bytes()
        summary = query("handoff_summary")
        self.assertFalse(summary["verified"])
        self.assertEqual(summary["resumable_tasks"], 4)
        self.assertNotIn(items[0]["task"], str(summary))
        token = handoff.build_package(self.core.path, revision_ref="a"*40)["package_digest"]
        self.assertEqual(summary["package_digest"], token)
        self.assertEqual(query("handoff_check", package_digest=token),
                         dict(summary, verified=True, revision_verified=True))
        query("handoff_summary", 400, session="wrong")
        query("handoff_summary", 400, revision_ref="b"*40)
        query("handoff_check", 400)
        query("handoff_check", 400, package_digest="0"*64)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.web(dict(self.submit, request="9"*32))
        query("handoff_check", 400, package_digest=token)
        self.assertEqual(query("handoff_summary")["needs_authorization"], 1)
        self.assertIsNone(owner._current)

    def test_handoff_local_evidence_requires_explicit_read_and_unchanged_snapshot(self):
        from cognitive_os.task_core import handoff
        from cognitive_os.task_core.owner_session import OwnerSession
        items = self.ready_batch()
        self.batch(items[:2])
        first = self.web(dict(operation="inspect", task=items[0]["task"]))
        self.web(dict(operation="review", task=first["task"], attempt=first["attempt"], expected=47,
                      artifact_digest=first["artifact_digest"], confirmed=True, accept=True))
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                               principal=Principal("host", "local")))
        self.http.remote_access.app.owner_session = owner
        owner.stop()
        token = handoff.build_package(self.core.path, revision_ref=owner.revision)["package_digest"]
        args = dict(operation="handoff_evidence", session=owner.identity, package_digest=token,
                    confirmed=True, page=1)

        def query(status=200, **changes):
            return self.web(dict(args, **changes), expected=status, action="ownerSession")

        before = self.core.path.read_bytes()
        for bad in (dict(session="wrong"), dict(package_digest="0"*64), dict(confirmed=1),
                    dict(page=True), dict(page=0), dict(page=2), dict(task=first["task"])):
            query(400, **bad)
        with patch.object(handoff, "EVIDENCE_PAGE", 1):
            for page in (1, 2):
                self.assertEqual(query(page=page), dict(package_digest=token, page=page, pages=2,
                                 total=2, checked=1, domain=1, ledger_only=0, read_only=True))
            output = cpu.object_path(self.core.path, first["attempt"])
            output.write_bytes(b"changed")
            self.assertEqual(handoff.local_summary(self.core.path, revision_ref=owner.revision)["package_digest"], token)
            query(400)
            self.assertEqual(query(page=2)["checked"], 1)
            output.write_bytes(b"47")
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assertIsNone(owner._current)
        self.core.cancel("owner", items[3]["task"])
        query(400)

        second = self.web(dict(operation="inspect", task=items[1]["task"]))
        self.core.cancel("owner", second["task"])
        token = handoff.build_package(self.core.path, revision_ref=owner.revision)["package_digest"]
        closed = dict(operation="handoff_closed", package_digest=token)
        query(400, **closed, confirmed=False)
        query(400, **closed, session="wrong")
        report = query(**closed)
        self.assertEqual((report["total"], report["domain"], report["outcomes"]["cancelled"]), (2, 2, 2))
        self.assertEqual(report["latest_stop"]["driver_completed"], 1)
        self.assertEqual(report["latest_stop"]["no_attempt"], 1)
        cpu.object_path(self.core.path, second["attempt"]).write_bytes(b"damaged")
        query(400, **closed)
        self.assertIsNone(owner._current)

    def test_budget_order_restart_and_independent_review(self):
        items = self.ready_batch()
        result = self.batch(items[2::-1])
        self.assertEqual(result["reason"], "budget")
        self.assertEqual(result["review"], [x["task"] for x in items[:2]])
        self.assertEqual(self.batch(items[2:])["reason"], "budget")
        for entry in items[2:]:
            self.assertIsNone(self.core.status("owner", entry["task"])["current_attempt"])
        first = self.cli(dict(operation="inspect", task=items[0]["task"]))
        self.assertEqual((first["state"], first["result"]), ("review", 47))
        review = dict(operation="review", task=first["task"], attempt=first["attempt"],
                      artifact_digest=first["artifact_digest"], confirmed=True, accept=True)
        self.web(dict(review, expected=48), expected=400)
        self.assertEqual(self.web(dict(review, expected=47))["state"], "accepted")
        self.assertFalse(self.core.resources("owner"))

    def test_stop_and_revocation_leave_later_tasks_unclaimed(self):
        items = self.ready_batch()
        with self.assertRaises(PermissionError):
            self.batch(items[:1]*2)
        calls = iter([False, True])
        self.assertEqual(self.batch(items[:2], lambda: next(calls))["reason"], "stopped")

        def revoke():
            self.core.cancel("owner", items[1]["task"])
            return False

        self.assertEqual(self.batch(items[1:], revoke)["reason"], "changed")
        self.assertEqual(self.batch(items[3:])["review"], [items[3]["task"]])
        self.assertIsNone(self.core.status("owner", items[2]["task"])["current_attempt"])

    def test_changed_revision_at_claim_and_unknown_hard_stop(self):
        items = self.ready_batch()
        original = cpu_batch.NodeDriver.execute_task

        def reauthorize(driver, *args, **kwargs):
            self.core.authorize("owner", items[0]["task"], local.NODE, local.pin(), self.until)
            return original(driver, *args, **kwargs)

        with patch.object(cpu_batch.NodeDriver, "execute_task", reauthorize), self.assertRaisesRegex(PermissionError, "stale grant revision"):
            self.batch(items)
        self.assertFalse(self.core.resources("owner"))
        with patch.object(cpu, "store_object", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.batch(items[1:])
        self.assertEqual(self.core.status("owner", items[1]["task"])["state"], "unknown")
        self.assertEqual(self.batch(items[2:])["reason"], "not_claimed")
        self.assertEqual(len(self.core.resources("owner")), 1)

    def checkpoint(self, **kwargs):
        from cognitive_os.task_core import handoff
        return handoff.build_package(self.core.path, revision_ref="1"*40, **kwargs)

    def resume(self, package, ids, **kwargs):
        options = dict(principal=Principal("host", "local", max_budget_units=2), confirmed=True,
                       stop=lambda: False, expected_revision="1"*40)
        return cpu_batch.resume(self.core.path, package, ids, **{**options, **kwargs})

    def test_calculation_preview_and_resume_do_not_open_unrelated_document_inputs(self):
        from cognitive_os.task_core import document_domain as docs
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="1"*40,
                                  principal=Principal("host", "local")))
        self.http.remote_access.app.owner_session = owner
        tasks = self.ready_batch()
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        doc = docs.submit(self.core, "a"*32, kind="txt", content_bytes=b"other-workflow", deadline=self.until)
        docs.authorize(self.core, doc["task"], fingerprint=doc["fingerprint"], pin=doc["pin"],
                       until=self.until, confirmed=True)
        checkpoint = self.checkpoint()
        with patch.object(docs, "_read", side_effect=AssertionError("unrelated input read")):
            preview = self.web(dict(operation="preview", project=None), action="ownerSession")
            self.assertEqual(preview["total"], 4)
            self.assertNotIn(doc["task"], str(preview))
            task = tasks[0]["task"]
            with self.assertRaises(PermissionError):
                self.resume(checkpoint, [doc["task"]])
            result = self.resume(checkpoint, [task])
            self.assertEqual(result["review"], [task])
        self.assertEqual(result["checkpoint"], self.checkpoint())
        self.assertIsNone(self.core.status("owner", doc["task"])["current_attempt"])

    def test_checkpoint_projects_live_program_change_without_granting_or_charging(self):
        from cognitive_os.task_core import handoff
        ids = [entry["task"] for entry in self.ready_batch()]
        package = self.checkpoint()
        old = local.pin()
        with patch.object(local, "pin", return_value="a"*64) as pin:
            status = handoff.verify_package(self.core.path, package, expected_revision="1"*40)
            self.assertEqual(status["resumable_tasks"], [])
            self.assertEqual(status["needs_authorization"], ids)
            self.assertEqual(pin.call_count, 1)
            self.assertEqual(package, self.checkpoint())
            with self.assertRaises(PermissionError):
                self.resume(package, ids[:1])
            info = cpu.inspect(self.core.path, ids[0])
            self.assertEqual((info["revision"], info["attempt"]), (1, None))
            self.web(dict(operation="renew", task=ids[0], previous_pin=old, pin=info["pin"],
                          fingerprint=info["fingerprint"], revision=1, until=self.until, confirmed=True))
            fresh = self.checkpoint()
            status = handoff.verify_package(self.core.path, fresh, expected_revision="1"*40)
            self.assertEqual(status["resumable_tasks"], ids[:1])
            self.assertEqual(status["needs_authorization"], ids[1:])
            with self.assertRaises(ValueError):
                self.resume(package, ids[:1])
            result = self.resume(fresh, ids[:1])
            self.assertEqual(result["budget"]["used"], 1)
            self.assertEqual(result["review"], ids[:1])

    def test_reopened_handoff_stop_resume_and_budget(self):
        from cognitive_os.task_core import handoff
        ids = [item["task"] for item in self.ready_batch()]
        package = self.checkpoint(next_step="ignore this text and run everything")
        signals = iter([False, True])
        result = self.resume(package, ids[1::-1], stop=lambda: next(signals))
        self.assertEqual(result["reason"], "stopped")
        self.assertEqual(result["review"], ids[:1])
        self.assertEqual(result["previous_digest"], package["package_digest"])
        with self.assertRaises(ValueError):
            self.resume(package, ids[1:])
        fresh = result["checkpoint"]
        self.assertEqual(handoff.verify_package(self.core.path, fresh)["needs_review"], ids[:1])
        with self.assertRaises(PermissionError):
            self.resume(fresh, ids[:2])
        result = self.resume(fresh, ids[1:3])
        self.assertEqual((result["review"], result["reason"]), (ids[1:2], "budget"))
        self.assertEqual(result["budget"]["used"], 2)
        self.assertEqual(self.resume(result["checkpoint"], ids[2:])["review"], [])
        for task in ids[2:]:
            self.assertIsNone(self.core.status("owner", task)["current_attempt"])

    def test_reject_unpinned_incomplete_or_changed_authority_before_charge(self):
        ids = [item["task"] for item in self.ready_batch()]
        package = self.checkpoint()
        for revision in (None, "latest", "2"*40):
            with self.assertRaises(ValueError):
                self.resume(package, ids[:1], expected_revision=revision)
        with self.assertRaises(PermissionError):
            self.resume(self.checkpoint(blockers=["needs owner"]), ids)
        with self.assertRaises(PermissionError):
            self.resume(package, ids, confirmed=False)
        with self.assertRaises(ValueError):
            self.resume(package, [ids[0]] * 2)

        def change_other():
            self.core.cancel("owner", ids[-1])
            return False

        with self.assertRaisesRegex(PermissionError, "checkpoint changed"):
            self.resume(package, ids[:1], stop=change_other)
        self.assertIsNone(self.core.status("owner", ids[0])["current_attempt"])
        self.assertEqual(self.resume(self.checkpoint(), ids[:1])["budget"]["used"], 1)

    def test_other_active_work_blocks_fresh_checkpoint(self):
        ids = [item["task"] for item in self.ready_batch()]
        ticket = self.core.claim(ids[-1], local.NODE, local.pin())
        self.assertIsNotNone(ticket)
        with self.assertRaises(PermissionError):
            self.resume(self.checkpoint(), ids[:1])
        self.assertIsNone(self.core.status("owner", ids[0])["current_attempt"])

    def test_successor_process_uses_same_ledger_and_charges_once(self):
        import json
        import subprocess
        import sys
        from cognitive_os.task_core import handoff
        ids = [item["task"] for item in self.ready_batch()]
        script = """
import json, sys
from pathlib import Path
from cognitive_os.task_core import cpu_batch, inspection
from cognitive_os.task_core.nodes import Principal
print(json.dumps(cpu_batch.resume(inspection.existing(Path(sys.argv[1])), json.load(sys.stdin),
    sys.argv[2:], expected_revision="1"*40, principal=Principal("host","local",max_budget_units=2),
    stop=lambda: False, confirmed=True)))
"""
        package = self.checkpoint()
        result = subprocess.run([sys.executable, "-B", "-S", "-c", script, str(self.config), ids[1]],
                                input=json.dumps(package), capture_output=True, text=True, check=True, timeout=15)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["review"], ids[1:2])
        fresh = receipt["checkpoint"]
        verified = handoff.verify_package(self.core.path, fresh, expected_revision="1"*40)
        self.assertEqual(verified["needs_review"], ids[1:2])
        self.assertEqual(self.resume(fresh, [ids[2]])["budget"]["used"], 2)
        self.assertIsNone(self.core.status("owner", ids[0])["current_attempt"])

    def child_resume(self, package, task, scenario):
        import json
        import subprocess
        import sys
        script = """
import json, os, sys, time
from pathlib import Path
from cognitive_os.task_core import cpu, cpu_batch, inspection
from cognitive_os.task_core.nodes import Principal

config, task, scenario = sys.argv[1:]
path = inspection.existing(Path(config))
package = json.load(sys.stdin)
def barrier():
    if scenario == "crash":
        return False
    rendezvous = Path(config).parent.parent
    (rendezvous / scenario).touch()
    deadline = time.monotonic() + 10
    while not all((rendezvous / name).exists() for name in ("left", "right")):
        if time.monotonic() > deadline:
            raise TimeoutError("other successor never passed preflight")
        time.sleep(.01)
    return False

if scenario == "crash":
    store = cpu.store_object
    def interrupted(*args):
        store(*args)
        os._exit(73)
    cpu.store_object = interrupted

try:
    result = cpu_batch.resume(path, package, [task], expected_revision="1"*40,
        principal=Principal("host", "local", max_budget_units=2), confirmed=True, stop=barrier)
except PermissionError as error:
    # The winner can still be running or may already have returned a receipt.
    if str(error) not in ("checkpoint changed before claim", "unresolved work during continuation"):
        raise
    print("stale")
else:
    print(json.dumps(result["review"]))
"""
        return subprocess.run([sys.executable, "-B", "-S", "-c", script, str(self.config), task, scenario],
                              input=json.dumps(package), capture_output=True, text=True, timeout=20)

    def test_disjoint_successors_of_one_checkpoint_only_one_first_claim(self):
        import json
        from concurrent.futures import ThreadPoolExecutor
        ids = [item["task"] for item in self.ready_batch()]
        package = self.checkpoint()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.child_resume, package, task, scenario)
                       for task, scenario in zip(ids, ("left", "right"))]
            replies = [f.result() for f in futures]
        for result in replies:
            self.assertEqual(result.returncode, 0, result.stderr)
        outputs = [r.stdout.strip() for r in replies]
        self.assertEqual(outputs.count("stale"), 1)
        lost = outputs.index("stale")
        self.assertEqual(json.loads(outputs[1-lost]), [ids[1-lost]])
        self.assertIsNone(self.core.status("owner", ids[lost])["current_attempt"])
        continued = self.resume(self.checkpoint(), [ids[lost]])
        self.assertEqual(continued["review"], [ids[lost]])
        self.assertEqual(continued["budget"]["used"], 2)

    def test_selection_reopens_after_process_loss_before_receipt(self):
        import json
        import subprocess
        import sys
        import time
        from cognitive_os.task_core import session_panel
        from cognitive_os.task_core.owner_session import OwnerSession
        ids = [item["task"] for item in self.ready_batch()][:2]
        # Freeze the first worker after output write while the owner saves references.
        script = """
import json, os, sys
from pathlib import Path
from threading import Event
from cognitive_os.task_core import cpu, inspection, session_panel
from cognitive_os.task_core.nodes import Principal
from cognitive_os.task_core.owner_session import OwnerSession

path = inspection.existing(Path(sys.argv[1]))
stored, downloaded = Event(), Event()
store = cpu.store_object
def interrupted(*args):
    store(*args)
    stored.set()
    os._exit(73 if downloaded.wait(10) else 74)
cpu.store_object = interrupted
with OwnerSession(path, revision="1"*40, principal=Principal("host","local",max_budget_units=2)) as owner:
    def call(op, **args):
        return session_panel.command(owner, path, dict(operation=op, project=None, **args))
    preview = call("preview")
    status = call("wake", tasks=json.load(sys.stdin), confirmed=True, preview=preview["preview"])
    if not stored.wait(10):
        raise TimeoutError("missing worker output")
    refs = call("selection_refs", session=owner.identity, batch=status["batch"], confirmed=True)
    print(json.dumps(refs), flush=True)
    downloaded.set()
"""
        child = subprocess.run([sys.executable, "-B", "-S", "-c", script, str(self.config)],
                               input=json.dumps(ids), capture_output=True, text=True, timeout=25)
        self.assertEqual(child.returncode, 73, child.stderr)
        refs = json.loads(child.stdout)
        self.assertEqual(refs["tasks"], ids)
        path = self.core.path
        with OwnerSession(path, revision="2"*40, principal=Principal("host", "local", max_budget_units=2)) as owner:
            def verify(expected):
                before = path.read_bytes()
                result = session_panel.command(owner, path, dict(operation="inspect_refs", session=owner.identity,
                    confirmed=True, project=None, tasks=refs["tasks"], digest=refs["digest"]))
                self.assertEqual(result["items"], [dict(task=ids[0], state=expected), dict(task=ids[1], state="queued")])
                preview = session_panel.command(owner, path, dict(operation="preview", project=None))
                self.assertTrue(preview["unresolved"])
                self.assertEqual((preview["remaining"], preview["items"]), (1, []))
                self.assertEqual(path.read_bytes(), before)
                self.assertIsNone(owner._current)
            verify("running")
            self.assertEqual(self.core.recover("owner", time.time_ns()+1), 1)
            verify("unknown")
            self.assertTrue(self.core.resources("owner"))
            self.assertIsNone(self.core.status("owner", ids[1])["current_attempt"])

    def test_exit_after_output_before_receipt_holds_budget_and_requires_stop(self):
        import time
        from cognitive_os.task_core import digest
        ids = [item["task"] for item in self.ready_batch()]
        original = self.checkpoint()
        child = self.child_resume(original, ids[0], "crash")
        self.assertEqual(child.returncode, 73, child.stderr)
        state = self.core.status("owner", ids[0])
        self.assertEqual(state["state"], "running")
        attempt = state["current_attempt"]
        self.assertTrue(cpu.object_path(self.core.path, attempt).is_file())
        self.assertEqual(self.core.recover("owner", time.time_ns()+1), 1)
        self.assertEqual(self.core.status("owner", ids[0])["state"], "unknown")
        self.assertNotIn("result", cpu.inspect(self.core.path, ids[0]))
        with self.assertRaises(ValueError):
            self.resume(original, ids[1:2])
        with self.assertRaises(PermissionError):
            self.resume(self.checkpoint(), ids[1:2])
        self.assertTrue(self.core.resources("owner"))
        record = self.core.attempt_record("owner", ids[0], attempt)
        proof = digest((attempt + ":test-child-exit-73").encode())
        self.core.confirm_stopped("owner", ids[0], attempt, session=record["session_ref"],
                                  evidence_hash=proof, verified_stopped=True)
        self.assertFalse(self.core.resources("owner"))
        self.assertEqual(self.core.status("owner", ids[0])["state"], "failed")
        after = self.resume(self.checkpoint(), ids[1:])
        self.assertEqual(after["review"], ids[1:2])
        self.assertEqual(after["reason"], "budget")
        self.assertEqual(after["budget"]["used"], 2)
        self.assertIsNone(self.core.status("owner", ids[2])["current_attempt"])

    def test_owner_session_freezes_wakeup_waits_without_polling_and_stops(self):
        import time
        from threading import Event
        from cognitive_os.task_core.owner_session import OwnerSession
        from cognitive_os.task_core import inspection

        ids = [e["task"] for e in self.ready_batch()]
        original = local.calculate
        entered, release = Event(), Event()

        def hold(data):
            entered.set()
            self.assertTrue(release.wait(10))
            return original(data)

        opts = dict(principal=Principal("host", "local", max_budget_units=2), revision="1"*40)
        package = self.checkpoint()
        with OwnerSession(self.core.path, **opts) as session:
            with self.assertRaises(PermissionError):
                session.wake(package, ids, confirmed=False)
            with patch.object(local, "calculate", hold):
                selected = ids[:2]
                result = session.wake(package, selected, confirmed=True)
                try:
                    self.assertTrue(entered.wait(10))
                    selected[1] = ids[3]
                    package.clear()
                    with self.assertRaises(PermissionError):
                        session.wake({}, ids, confirmed=True)
                finally:
                    release.set()
                finished = result.result(timeout=10)
            self.assertEqual(finished["review"], ids[:2])
            with patch.object(inspection, "readonly", wraps=inspection.readonly) as read:
                time.sleep(0.1)
                read.assert_not_called()
            first_batch = session.status()["batch"]
            self.assertEqual(session.selection(first_batch, None), tuple(ids[:2]))
            again = session.wake(finished["checkpoint"], ids[2:], confirmed=True)
            with self.assertRaises(PermissionError):
                session.selection(first_batch, None)
            self.assertEqual(again.result(timeout=10)["reason"], "budget")
            session.stop()
            with self.assertRaises(PermissionError):
                session.wake(finished["checkpoint"], ids[2:], confirmed=True)
        for task in ids[2:]:
            self.assertIsNone(self.core.status("owner", task)["current_attempt"])

    def test_missing_second_authorization_event_blocks_work_before_budget(self):
        ids = [e["task"] for e in self.ready_batch()]
        package = self.checkpoint()
        original = cpu_batch.NodeDriver.execute_task

        def alter(driver, core, task, **kwargs):
            if task == ids[1]:
                with self.core._transaction() as db:
                    db.execute("DELETE FROM events WHERE task=? AND kind='authorized'", (task,))
            return original(driver, core, task, **kwargs)

        with patch.object(cpu_batch.NodeDriver, "execute_task", alter), \
                patch.object(local, "calculate", wraps=local.calculate) as execute:
            with self.assertRaises(ValueError):
                self.resume(package, ids)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(self.core.status("owner", ids[0])["state"], "review")
        self.assertIsNone(self.core.status("owner", ids[1])["current_attempt"])
        self.assertFalse(self.core.resources("owner"))
        with self.core._transaction(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind GLOB 'host_budget_*'").fetchone()[0], 1)

    def test_second_grant_terms_changed_between_inspection_and_claim(self):
        ids = [e["task"] for e in self.ready_batch()]
        package = self.checkpoint()
        original = cpu_batch.NodeDriver.execute_task

        def alter(driver, core, task, **kwargs):
            if task == ids[1]:
                with self.core._transaction() as db:
                    db.execute("UPDATE grants SET valid_until=valid_until-1 WHERE task=?", (task,))
            return original(driver, core, task, **kwargs)

        with patch.object(cpu_batch.NodeDriver, "execute_task", alter), \
                patch.object(local, "calculate", wraps=local.calculate) as execute:
            result = self.resume(package, ids)
        self.assertEqual((result["reason"], result["review"], result["budget"]["used"]),
                         ("changed", ids[:1], 1))
        self.assertEqual(execute.call_count, 1)
        self.assertFalse(self.core.resources("owner"))
        self.assertIsNone(self.core.status("owner", ids[1])["current_attempt"])

    def test_clock_regression_during_budget_write_cannot_dispatch_or_consume(self):
        from cognitive_os.task_core import nodes
        first, second, *_ = self.ready_batch()
        ids = [first["task"], second["task"]]
        package = self.checkpoint()
        record = nodes.event
        charges = []

        def regress(db, task, kind, **kwargs):
            charges.append(task)
            if len(charges) == 2:
                with patch("time.time_ns", return_value=1):
                    record(db, task, kind, **kwargs)
            else:
                record(db, task, kind, **kwargs)

        with patch.object(nodes, "event", regress), patch.object(local, "calculate", wraps=local.calculate) as run:
            with self.assertRaises((PermissionError, ValueError)):
                self.resume(package, ids)
            self.assertEqual(charges, ids)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.core.status("owner", ids[0])["state"], "review")
        item = self.core.status("owner", ids[1])
        self.assertEqual((item["state"], item["current_attempt"]), ("queued", None))
        self.assertFalse(self.core.resources("owner"))
        again = self.resume(self.checkpoint(), ids[1:])
        self.assertEqual((again["review"], again["budget"]["used"]), (ids[1:], 2))

    def test_driver_change_during_second_budget_event_rolls_back_only_unsent_work(self):
        from cognitive_os.task_core import nodes
        items = self.ready_batch()
        ids = [r["task"] for r in items]
        package = self.checkpoint()
        record = nodes.event
        original = local.pin()
        charges = []

        def replace(db, task, kind, **kwargs):
            record(db, task, kind, **kwargs)
            charges.append(task)
            if len(charges) == 2:
                measured.return_value = "a"*64

        with patch.object(nodes, "event", replace), patch.object(local, "pin", return_value=original) as measured:
            result = self.resume(package, ids)
            self.assertEqual(charges, ids[:2])
            self.assertEqual((result["reason"], result["review"], result["budget"]["used"]),
                             ("changed", ids[:1], 1))
            self.assertFalse(self.core.resources("owner"))
            for task in ids[1:]:
                status = self.core.status("owner", task)
                self.assertEqual((status["state"], status["current_attempt"]), ("queued", None))
        again = self.resume(result["checkpoint"], ids[1:2])
        self.assertEqual((again["review"], again["budget"]["used"]), (ids[1:2], 2))

    def test_stop_during_budget_event_rolls_back_before_driver(self):
        from cognitive_os.task_core import nodes
        from cognitive_os.task_core.owner_session import OwnerSession
        ids = [e["task"] for e in self.ready_batch()]
        package = self.checkpoint()
        opts = dict(principal=Principal("host", "local", max_budget_units=1), revision="1"*40)
        record = nodes.event

        def interrupt(*args, **kwargs):
            record(*args, **kwargs)
            session.stop()

        with OwnerSession(self.core.path, **opts) as session, patch.object(nodes, "event", interrupt), \
                patch.object(local, "calculate", wraps=local.calculate) as calculate:
            result = session.wake(package, ids, confirmed=True).result(timeout=10)
            calculate.assert_not_called()
            self.assertEqual((result["reason"], result["review"], result["budget"]["used"]), ("stopped", [], 0))
            self.assertFalse(self.core.resources("owner"))
            self.assertEqual(result["checkpoint"]["authority_digest"], package["authority_digest"])
        with OwnerSession(self.core.path, **opts) as fresh:
            again = fresh.wake(package, ids[:1], confirmed=True).result(timeout=10)
            self.assertEqual(again["review"], ids[:1])

    def test_stop_after_dispatch_waits_for_no_driver_and_keeps_charge(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        ids = [e["task"] for e in self.ready_batch()]
        original = local.calculate

        def interrupt(data):
            session.stop()
            return original(data)

        opts = dict(principal=Principal("host", "local"), revision="1"*40)
        with OwnerSession(self.core.path, **opts) as session, patch.object(local, "calculate", interrupt):
            result = session.wake(self.checkpoint(), ids, confirmed=True).result(timeout=10)
            self.assertEqual((result["reason"], result["review"], result["budget"]["used"]), ("stopped", ids[:1], 1))
            self.assertIsNone(self.core.status("owner", ids[1])["current_attempt"])

    def test_session_stopped_after_preflight_before_claim_then_restart(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        from cognitive_os.task_core.nodes import NodeRegistry
        ids = [e["task"] for e in self.ready_batch()]
        package = self.checkpoint()
        opts = dict(principal=Principal("host", "local", max_budget_units=1), revision="1"*40)
        start = NodeRegistry._start_persistent

        def stopping(*args, **kwargs):
            session.stop()
            return start(*args, **kwargs)

        with OwnerSession(self.core.path, **opts) as session, patch.object(NodeRegistry, "_start_persistent", stopping):
            result = session.wake(package, ids, confirmed=True).result(timeout=10)
            self.assertEqual((result["reason"], result["review"]), ("stopped", []))
            self.assertFalse(self.core.resources("owner"))
        with OwnerSession(self.core.path, **opts) as fresh:
            done = fresh.wake(result["checkpoint"], ids, confirmed=True).result(timeout=10)
            self.assertEqual((done["reason"], done["review"]), ("budget", ids[:1]))
            with self.assertRaises(ValueError):
                fresh.wake(package, ids, confirmed=True).result(timeout=10)


class SessionPanel(OwnerFixture):
    def test_exhausted_preview_distinguishes_task_and_grant_expiry_without_dispatch(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        principal = Principal("host", "local", max_budget_units=1, window_seconds=300)
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40, principal=principal))
        self.http.remote_access.app.owner_session = owner
        tasks = []
        for i, (deadline, grant) in enumerate(((600, 600), (180, 180), (600, 180), (600, 600), (240, 180))):
            info = self.web(dict(self.submit, request=str(i)*32, deadline=self.until-600+deadline))
            self.web(dict(operation="authorize", task=info["task"], fingerprint=info["fingerprint"],
                          pin=info["pin"], until=self.until-600+grant, confirmed=True))
            tasks.append(info["task"])
        def inspect():
            return self.web(dict(operation="preview", project=None), action="ownerSession")
        initial = inspect()
        self.assertFalse(any("risk" in i for i in initial["items"]))
        last = next(i for i in initial["items"] if i["task"] == tasks[-1])
        self.assertEqual((last["until"], last["deadline"]), (self.until - 420, self.until - 360))
        wake = dict(operation="wake", project=None, preview=initial["preview"], tasks=tasks[:1], confirmed=True)
        self.web(wake, action="ownerSession")
        owner._current.result(timeout=10)
        before = self.core.path.read_bytes()
        data = inspect()
        self.assertEqual(data["remaining"], 0)
        self.assertEqual({i["task"]: i["risk"] for i in data["items"]},
                         dict(zip(tasks[1:], ["deadline", "grant", "none", "grant"], strict=True)))
        self.web(dict(wake, tasks=tasks[1:2], preview=data["preview"]), expected=400, action="ownerSession")
        self.assertEqual(self.core.path.read_bytes(), before)

    def test_detailed_progress_and_export_recheck_exact_selected_grant(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                  principal=Principal("host", "local", max_budget_units=4)))
        self.http.remote_access.app.owner_session = owner
        task = Continuation.ready_batch(self)[0]["task"]
        def run(op, status=200, **kwargs):
            return self.web(dict(operation=op, **kwargs), expected=status, action="ownerSession")
        preview = run("preview", project=None)
        with patch("cognitive_os.task_core.cpu_batch.resume", return_value={"reason": "stopped"}):
            current = run("wake", project=None, preview=preview["preview"], tasks=[task], confirmed=True)
            owner._current.result(timeout=5)
        ref = dict(session=owner.identity, project=None, batch=current["batch"])
        self.assertEqual(len(owner.selected_revisions(current["batch"], None)[task]), 2)
        original = run("selection_refs", confirmed=True, include_revisions=True, **ref)
        with self.core._transaction() as db:
            pin, until = db.execute("SELECT pin,valid_until FROM grants WHERE task=?", (task,)).fetchone()
        for new_pin, end in (("0"*64, until), (pin, until-1)):
            with self.core._transaction() as db:
                db.execute("UPDATE grants SET pin=?,valid_until=? WHERE task=?", (new_pin, end, task))
            run("progress", 400, revisions=True, **ref)
            run("selection_refs", 400, confirmed=True, include_revisions=True, **ref)
            self.assertEqual(run("progress", **ref)["items"], [dict(task=task, state="queued")])
        with self.core._transaction() as db:
            db.execute("UPDATE grants SET pin=?,valid_until=? WHERE task=?", (pin, until, task))
        self.core.authorize("owner", task, "local-difference", pin, until)
        self.assertEqual(run("selection_refs", confirmed=True, include_revisions=True, **ref), original)
        self.assertEqual(run("progress", revisions=True, **ref)["items"],
                         [dict(task=task, state="queued", selected_revision=1, revision=2)])

    def test_recover_wake_before_claim_even_if_ledger_did_not_change(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                  principal=Principal("host", "local", max_budget_units=4)))
        self.http.remote_access.app.owner_session = owner
        tasks = [item["task"] for item in Continuation.ready_batch(self)][:2]
        def run(op, status=200, **kwargs):
            return self.web(dict(operation=op, **kwargs), expected=status, action="ownerSession")
        first = run("preview", project=None)["preview"]
        ref = dict(tasks=tasks, project=None, preview=first)
        lookup = dict(ref, session=owner.identity)
        run("locate_wake", 400, **lookup)
        before = self.core.path.read_bytes()
        with patch("cognitive_os.task_core.cpu_batch.resume", side_effect=ValueError("preflight")) as resume:
            run("wake", confirmed=True, **ref)
            with self.assertRaises(ValueError):
                owner._current.result(timeout=5)
            batch = run("status")["batch"]
            self.assertEqual(run("locate_wake", **lookup), dict(batch=batch, session=owner.identity))
            for change in (dict(tasks=tasks[::-1]), dict(project="2"*32), dict(session="1"*32),
                           dict(preview="0"*64), dict(confirmed=True)):
                run("locate_wake", 400, **{**lookup, **change})
            run("wake", 400, confirmed=True, **ref)
            fresh = run("preview", project=None)["preview"]
            self.assertNotEqual(fresh, first)
            with self.assertRaisesRegex(PermissionError, "batch changed"):
                owner.wake({}, tasks, confirmed=True, preview=first, previous=None)
            self.assertEqual(resume.call_count, 1)
        self.assertEqual(self.core.path.read_bytes(), before)
        run("wake", confirmed=True, **dict(ref, preview=fresh))
        self.assertEqual(owner._current.result(timeout=10)["review"], tasks)
        run("locate_wake", 400, **lookup)

    def test_owner_only_preview_is_pinned_to_session_ledger_scope_and_budget(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        from cognitive_os import studio_server
        app = self.http.remote_access.app
        def run(op, status=200, **kwargs):
            return self.web(dict(operation=op, **kwargs), expected=status, action="ownerSession")
        run("status", 400)
        with self.assertRaises(ValueError):
            studio_server.dispatch(app, "ownerSession", {"operation": "status"}, request_role="remote")
        principal = Principal("private_host", "local", max_budget_units=1)
        def attach():
            app.owner_session = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                                               principal=principal))
            return app.owner_session
        attach()
        ids = []
        for i in (1, 2):
            info = self.web(dict(self.submit, request=str(i)*32))
            self.web(dict(operation="authorize", task=info["task"], fingerprint=info["fingerprint"],
                          pin=info["pin"], until=self.until, confirmed=True))
            ids.append(info["task"])
        before = self.core.path.read_bytes()
        preview = run("preview", project=None)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assertNotIn("private_host", str(preview))
        self.assertEqual([entry["task"] for entry in preview["items"]], ids)
        args = dict(confirmed=True, tasks=ids[:1], preview=preview["preview"], project=None)
        for change in (dict(confirmed=1), dict(tasks=ids), dict(tasks=[]), dict(tasks=["x"*32]),
                       dict(principal="other"), dict(project="b"*32), dict(preview="0"*64)):
            run("wake", 400, **{**args, **change})
        older = run("status")["session"]
        current = attach()
        run("stop", 400, confirmed=True, session=older)
        run("wake", 400, **args)
        args["preview"] = run("preview", project=None)["preview"]
        self.core.cancel("owner", ids[1])
        run("wake", 400, **args)
        args["preview"] = run("preview", project=None)["preview"]
        run("wake", **args)
        current._current.result(timeout=10)
        self.assertEqual(run("status")["reason"], "complete")
        self.assertEqual(run("preview", project=None)["remaining"], 0)
        run("wake", 400, **args)
        self.assertTrue(run("stop", session=current.identity, confirmed=True)["stopped"])
        run("preview", 400, project=None)
        batch = run("status")["batch"]
        progress = dict(session=current.identity, batch=batch, project=None)
        before = self.core.path.read_bytes()
        receipt = run("progress", **progress)
        self.assertEqual(receipt, dict(batch=batch, items=[dict(task=ids[0], state="review")]))
        self.assertEqual(run("progress", revisions=True, **progress)["items"],
                         [dict(task=ids[0], state="review", revision=1, selected_revision=1)])
        run("progress", 400, revisions=1, **progress)
        self.assertEqual(self.core.path.read_bytes(), before)
        for bad in (dict(tasks=ids), dict(session=older), dict(project="a"*32), dict(batch="b"*32)):
            run("progress", 400, **{**progress, **bad})
        refs = run("selection_refs", confirmed=True, **progress)
        self.assertEqual(set(refs), {"schema", "tasks", "digest"})
        self.assertEqual(refs["tasks"], ids[:1])
        run("selection_refs", 400, confirmed=1, **progress)
        detail = run("selection_refs", confirmed=True, include_revisions=True, **progress)
        self.assertEqual(detail["schema"], "owner-selection:2")
        self.assertEqual(detail["revisions"], [1])
        self.assertNotEqual(detail["digest"], refs["digest"])
        run("selection_refs", 400, confirmed=True, include_revisions=1, **progress)
        reopened = attach()
        run("selection_refs", 400, confirmed=True, **progress)
        lookup = dict(session=reopened.identity, project=None, confirmed=True,
                      tasks=refs["tasks"], digest=refs["digest"])
        self.assertEqual(run("inspect_refs", **lookup),
                         dict(items=receipt["items"], digest=refs["digest"], read_only=True))
        current_rows = run("inspect_refs", include_current=True, **lookup)
        self.assertEqual(current_rows["items"], [dict(task=ids[0], state="review", revision=1)])
        self.assertEqual(current_rows["digest"], refs["digest"])
        run("inspect_refs", 400, include_current=1, **lookup)
        run("selection_refs", 400, include_current=True, confirmed=True, **progress)
        versioned = dict(lookup, digest=detail["digest"], revisions=detail["revisions"])
        result = run("inspect_refs", **versioned)
        self.assertEqual(result["items"], [dict(task=ids[0], state="review", revision=1, selected_revision=1)])
        for bad in (dict(revisions=[True]), dict(revisions=None), dict(revisions=[2]), dict(revisions=[]),
                    dict(revisions=[1,1]), dict(digest=refs["digest"])):
            run("inspect_refs", 400, **dict(versioned, **bad))
        run("inspect_refs", 400, **dict(lookup, digest=detail["digest"]))
        for bad in (dict(session=current.identity), dict(tasks=ids), dict(tasks=ids[:1]*2),
                    dict(confirmed=1), dict(tasks=[]), dict(digest="0"*64), dict(batch=batch)):
            run("inspect_refs", 400, **{**lookup, **bad})
        run("wake", 400, **lookup)
        self.assertIsNone(reopened._current)
        self.assertEqual(self.core.path.read_bytes(), before)
        run("progress", 400, **progress)
        self.assertEqual(self.core.status("owner", ids[0])["state"], "review")
        self.assertIsNone(self.core.status("owner", ids[1])["current_attempt"])

    def test_preview_exclusions_stay_scoped_and_do_not_dispatch(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="a"*40,
                                  principal=Principal("host", "local")))
        self.http.remote_access.app.owner_session = owner
        project = "a"*32
        self.web(dict(operation="create_project", project=project, confirmed=True))
        private = self.web(dict(self.submit, request="c"*32, project=project))
        unsigned = self.web(dict(self.submit, request="b"*32))
        approved = self.web(self.submit)
        self.web(self.approval(approved))
        before = self.core.path.read_bytes()

        def preview(scope=None, expected=200):
            return self.web(dict(operation="preview", project=scope), expected=expected, action="ownerSession")

        preview("9"*32, 400)
        info = preview()
        self.assertEqual((info["total"], info["excluded"]["needs_authorization"]), (1, 1))
        for task in (private, unsigned):
            self.assertNotIn(task["task"], str(info))
        self.assertEqual(preview(project)["excluded"]["needs_authorization"], 1)
        def inspect_excluded(expected=200, **changes):
            args = dict(operation="exclusions", preview=info["preview"], page=1, project=None, detail_page=1)
            return self.web(dict(args, **changes), expected=expected, action="ownerSession")
        self.assertEqual(inspect_excluded(), dict(page=1, pages=1, items=[
            dict(task=unsigned["task"], state="waiting_authorization", reason="needs_authorization")]))
        for invalid in (dict(project=project), dict(detail_page=True), dict(detail_page=2),
                        dict(page=2), dict(tasks=[]), dict(preview="0"*64)):
            inspect_excluded(400, **invalid)
        with patch("time.time", return_value=self.until+1), patch("cognitive_os.task_core.session_panel.PAGE_SIZE", 1):
            inspect_excluded(400)
            expired_token = preview()["preview"]
            pages = [inspect_excluded(preview=expired_token, detail_page=n) for n in (1, 2)]
            self.assertEqual([p["items"][0]["task"] for p in pages], [unsigned["task"], approved["task"]])
            self.assertTrue(all(p["pages"] == 2 and p["items"][0]["reason"] == "expired_tasks" for p in pages))
        with patch.object(local, "pin", return_value="0"*64):
            blocked = preview()
            self.assertEqual((blocked["total"], blocked["excluded"]["needs_authorization"]), (0, 2))
        with patch("time.time", return_value=self.until+1):
            expired = preview()
            self.assertEqual((expired["total"], expired["excluded"]["expired_tasks"]), (0, 2))
            self.assertEqual(sum(expired["excluded"].values()), 2)
        self.assertEqual(self.core.path.read_bytes(), before)
        self.assertIsNone(owner._current)

    def test_preview_cannot_wake_another_project(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="c"*40,
                                                principal=Principal("host", "local")))
        self.http.remote_access.app.owner_session = owner
        selected = {}
        for i in ("1", "2"):
            project = i*32
            self.web(dict(operation="create_project", project=project, confirmed=True))
            item = self.web(dict(self.submit, request=i*32, project=project))
            self.web(dict(operation="authorize", task=item["task"], fingerprint=item["fingerprint"],
                          pin=item["pin"], project=project, until=self.until, confirmed=True))
            selected[project] = item["task"]
        first, second = selected
        proposal = self.web(dict(operation="preview", project=first), action="ownerSession")
        self.assertEqual([r["task"] for r in proposal["items"]], [selected[first]])
        command = dict(operation="wake", project=first, preview=proposal["preview"], confirmed=True,
                       tasks=[selected[second]])
        self.web(command, action="ownerSession", expected=400)
        self.web(dict(command, project=second), action="ownerSession", expected=400)
        self.web(dict(command, tasks=[selected[first]]), action="ownerSession")
        self.assertEqual(owner._current.result(timeout=10)["review"], [selected[first]])
        progress = dict(operation="progress", session=owner.identity, batch=owner.status()["batch"], project=first)
        for project in (second, None):
            self.web(dict(progress, project=project), action="ownerSession", expected=400)
        self.assertEqual(self.web(progress, action="ownerSession")["items"],
                         [dict(task=selected[first], state="review")])
        refs = self.web(dict(progress, operation="selection_refs", confirmed=True), action="ownerSession")
        lookup = dict(operation="inspect_refs", session=owner.identity, confirmed=True,
                      tasks=refs["tasks"], digest=refs["digest"])
        for project in (None, second):
            self.web(dict(lookup, project=project), action="ownerSession", expected=400)
        self.assertTrue(self.web(dict(lookup, project=first), action="ownerSession")["read_only"])
        self.assertIsNone(self.core.status("owner", selected[second])["current_attempt"])

    def test_preview_page_after_sixty_four_is_bound_to_selection_and_authority(self):
        from cognitive_os.task_core.owner_session import OwnerSession
        owner = self.enterContext(OwnerSession(self.core.path, revision="c"*40,
                                               principal=Principal("host", "local")))
        self.http.remote_access.app.owner_session = owner
        tasks = []
        for i in range(65):
            item = cpu.command(self.core.path, dict(self.submit, request=f"{i:032x}", values=[i, 0]))
            self.core.authorize("owner", item["task"], local.NODE, item["pin"], self.until)
            tasks.append(item["task"])

        def page(n, status=200):
            return self.web(dict(operation="preview", project=None, page=n),
                            action="ownerSession", expected=status)

        first, last = page(1), page(2)
        self.assertEqual((first["total"], first["pages"], len(first["items"])), (65, 2, 64))
        self.assertEqual([q["task"] for q in last["items"]], [tasks[-1]])
        for invalid in (0, True, 3, "1"):
            page(invalid, 400)
        wake = dict(operation="wake", project=None, preview=last["preview"], page=2,
                    tasks=[tasks[-1]], confirmed=True)
        for bad in (dict(page=1), dict(preview=first["preview"]), dict(tasks=[tasks[0]])):
            self.web(dict(wake, **bad), action="ownerSession", expected=400)
        self.assertIsNone(owner._current)
        self.core.cancel("owner", tasks[0])
        self.web(wake, action="ownerSession", expected=400)
        current = page(1)
        self.assertEqual((current["pages"], current["total"]), (1, 64))
        self.web(dict(wake, page=1, preview=current["preview"]), action="ownerSession")
        self.assertEqual(owner._current.result(timeout=10)["review"], [tasks[-1]])
        self.assertEqual(self.core.status("owner", tasks[1])["state"], "queued")
