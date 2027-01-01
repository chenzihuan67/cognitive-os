from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from cognitive_os.task_core import Core, Request, digest

OWNER = "local"
NODE = "worker"
PIN = digest(b"fixture")
CPU = "cpu.digest.v1"
TEXT = "gpu.text.v1"
INSTALL = "model.install.v1"


class Fixture(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.instance = Path(root.name) / "instance.toml"
        self.instance.write_text('schema_version = 1\n[projects.lab]\nruntime = "external"\n'
                                 'workspace = "projects/lab"\n', encoding="utf-8")
        self.core = self.reopen()
        self.core.workflow(OWNER, "flow", "lab", "goal")
        self.until = int(time.time()) + 3600
        self.spec = Request("flow", CPU, "sample", digest(b"sample"), self.until)

    def reopen(self):
        return Core(self.instance, OWNER, slots=2)

    def add(self, key="request", capability=CPU, **kwargs):
        task = self.core.submit(OWNER, key, replace(self.spec, capability=capability, **kwargs))
        self.core.authorize(OWNER, task, NODE, PIN, self.until)
        return task

    def race(self, values, call):
        gate = Barrier(len(values), timeout=15)

        def run(value):
            core = self.reopen()
            gate.wait()
            return call(core, value)

        with ThreadPoolExecutor(max_workers=len(values)) as pool:
            return list(pool.map(run, values))


class Admission(Fixture):
    def test_concurrent_idempotence_across_connections(self):
        ids = self.race(range(8), lambda c, _: c.submit(OWNER, "same", self.spec))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(self.reopen().events(OWNER, ids[0])), 1)
        with self.assertRaises(ValueError):
            self.core.submit(OWNER, "same", replace(self.spec, priority=5))

    def test_single_attempt(self):
        task = self.add()
        tickets = self.race([task] * 6, lambda c, t: c.claim(t, NODE, PIN))
        self.assertEqual(sum(map(bool, tickets)), 1)
        self.assertEqual(self.reopen().status(OWNER, task)["state"], "admitted")

    def test_cross_domain_all_or_nothing(self):
        tasks = [self.add(str(i), kind) for i, kind in enumerate([TEXT, INSTALL, "gpu.image.v1"])]
        results = self.race(tasks, lambda c, t: c.claim(t, NODE, PIN))
        winner, = [ticket for ticket in results if ticket]
        leases = self.reopen().resources(OWNER)
        self.assertEqual({r[2] for r in leases}, {winner.attempt})
        self.assertEqual(len(leases), 3 if winner.task == tasks[1] else 2)
        self.assertEqual(sum(bool(self.core.claim(self.add("cpu" + str(i)), NODE, PIN))
                             for i in range(3)), 2)

    def test_rollback_in_middle_of_claim(self):
        task = self.add(capability=INSTALL)
        with patch("cognitive_os.task_core.event", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                self.core.claim(task, NODE, PIN)
        self.assertEqual(self.reopen().resources(OWNER), [])
        self.assertTrue(self.core.claim(task, NODE, PIN))

    def test_fail_closed_inputs_and_scope(self):
        for change in (dict(input_ref="/tmp/private"), dict(capability="shell"), dict(max_attempts=True),
                       dict(budget_unit="USD"), dict(input_hash="x"), dict(parent="missing")):
            with self.assertRaises(ValueError):
                self.core.submit(OWNER, "bad", replace(self.spec, **change))
        with self.assertRaises(PermissionError):
            self.core.submit(NODE, "other", self.spec)
        with self.assertRaises(PermissionError):
            Core(self.instance, NODE, slots=2)
        with self.assertRaises(PermissionError):
            Core(self.instance, OWNER, slots=3)
        with self.assertRaises(ValueError):
            self.core.events(OWNER, "id", limit=101)
        self.core.path.with_name("jobs.sqlite3").touch()
        with self.assertRaises(ValueError):
            self.reopen()

    def test_policy_dependency_and_pin(self):
        task = self.core.submit(OWNER, "first", self.spec)
        self.assertIsNone(self.core.claim(task, NODE, PIN))
        with self.assertRaises(PermissionError):
            self.core.authorize(NODE, task, NODE, PIN, self.until)
        self.core.authorize(OWNER, task, NODE, PIN, self.until)
        for node, pin in (("wrong", PIN), (NODE, digest(b"wrong"))):
            with self.assertRaises(PermissionError):
                self.core.claim(task, node, pin)
        child = self.add("child", dependencies=(task,))
        self.assertIsNone(self.core.claim(child, NODE, PIN))
        with self.assertRaises(PermissionError):
            self.core.status("test", task)
        with patch("time.time", return_value=self.until):
            with self.assertRaises(PermissionError):
                self.core.claim(task, NODE, PIN)
        self.assertFalse(self.core.resources(OWNER))


class Execution(Fixture):
    def start(self, **kwargs):
        task = self.add(capability=TEXT, **kwargs)
        ticket = self.core.claim(task, NODE, PIN)
        self.assertTrue(self.core.dispatch(ticket, NODE, PIN, b"sample", "session"))
        return ticket

    def stop(self, ticket, actor=OWNER, session="session", verified=True):
        self.core.confirm_stopped(actor, ticket.task, ticket.attempt, session=session,
                                  evidence_hash=digest(b"owner record"), verified_stopped=verified)

    def test_regressed_clock_does_not_replace_heartbeat_or_release_live_attempt(self):
        ticket = self.start()
        snapshot = self.core.resources(OWNER)
        latest = time.time_ns()
        with patch("time.time_ns", return_value=latest):
            self.assertTrue(self.core.heartbeat(ticket))
        current = self.core.resources(OWNER)
        self.assertEqual(len(current), len(snapshot))
        self.assertTrue(all(row[3] == latest for row in current))
        with patch("time.time_ns", return_value=latest-1):
            self.assertFalse(self.core.heartbeat(ticket))
            self.assertEqual(self.core.resources(OWNER), current)
            self.assertEqual(self.reopen().recover(OWNER, latest), 0)
            with self.assertRaises(ValueError):
                self.core.completed(ticket, NODE, PIN, "session", "out", b"answer")
        self.assertEqual(self.core.status(OWNER, ticket.task)["state"], "running")
        self.assertEqual(self.core.resources(OWNER), current)
        self.core.lost(ticket)
        with patch("time.time_ns", return_value=latest-1), self.assertRaises(ValueError):
            self.stop(ticket)
        self.assertEqual(self.core.status(OWNER, ticket.task)["state"], "unknown")
        self.assertEqual(self.core.resources(OWNER), current)
        self.stop(ticket)
        self.assertFalse(self.core.resources(OWNER))

    def test_missing_live_lease_cannot_open_a_second_lane_or_authorize_send(self):
        task = self.add("first", TEXT)
        other = self.add("other", INSTALL)
        ticket = self.core.claim(task, NODE, PIN)
        with self.core._transaction() as db:
            db.execute("DELETE FROM leases WHERE attempt=?", (ticket.attempt,))
        with self.assertRaises(ValueError):
            self.reopen().claim(other, NODE, PIN)
        with self.assertRaises(ValueError):
            self.core.dispatch(ticket, NODE, PIN, b"sample", "session")
        self.assertEqual(self.core.status(OWNER, task)["state"], "admitted")
        self.assertEqual(self.core.status(OWNER, other)["state"], "queued")

    def test_partial_lease_does_not_allow_heartbeat_or_completion(self):
        ticket = self.start()
        with self.core._transaction() as db:
            db.execute("DELETE FROM leases WHERE resource='gpu:0'")
        with self.assertRaises(ValueError):
            self.core.heartbeat(ticket)
        with self.assertRaises(ValueError):
            self.core.dispatch_current(ticket, NODE, PIN)
        with self.assertRaises(ValueError):
            self.core.completed(ticket, NODE, PIN, "session", "out", b"answer")
        self.assertEqual(self.core.status(OWNER, ticket.task)["state"], "running")
        self.assertEqual(len(self.core.resources(OWNER)), 1)

    def test_cancel_before_and_after_dispatch(self):
        task = self.add("early")
        ticket = self.core.claim(task, NODE, PIN)
        self.core.cancel(OWNER, task)
        with self.assertRaises(ValueError):
            self.core.dispatch(ticket, NODE, PIN, b"sample", "ref")
        self.assertFalse(self.core.resources(OWNER))
        ticket = self.start()
        self.core.cancel(OWNER, ticket.task)
        self.assertFalse(self.core.heartbeat(ticket))
        self.assertEqual(len(self.reopen().resources(OWNER)), 2)
        self.stop(ticket)
        self.assertEqual(self.core.status(OWNER, ticket.task)["state"], "cancelled")
        self.assertFalse(self.core.resources(OWNER))

    def test_unsent_mismatch_and_expiry(self):
        for i, (node, pin, data) in enumerate(((NODE, PIN, b"other"), ("wrong", PIN, b"sample"),
                                               (NODE, digest(b"x"), b"sample"), (NODE, PIN, b"sample"))):
            task = self.add(str(i))
            ticket = self.core.claim(task, NODE, PIN)
            with patch("time.time", return_value=self.until if i == 3 else self.until - 1):
                self.assertFalse(self.core.dispatch(ticket, node, pin, data, "ref"))
            self.assertEqual(self.core.events(OWNER, task)[-2][2], "not_sent")
            self.assertFalse(self.core.resources(OWNER))

    def test_reopen_expiry_holds_sent_only(self):
        ticket = self.start()
        before = time.time_ns()
        self.assertTrue(self.core.heartbeat(ticket))
        self.assertEqual(self.reopen().recover(OWNER, before), 0)
        cpu = self.add("unsent")
        self.core.claim(cpu, NODE, PIN)
        self.assertEqual(self.reopen().recover(OWNER, time.time_ns()), 2)
        self.assertEqual(self.core.status(OWNER, cpu)["state"], "failed")
        self.assertEqual(self.core.status(OWNER, ticket.task)["state"], "unknown")
        self.assertIsNone(self.core.claim(self.add("install", INSTALL), NODE, PIN))
        self.assertIsNone(self.core.claim(ticket.task, NODE, PIN))
        self.assertEqual(self.core.recover(OWNER, time.time_ns()), 0)

    def test_exact_proof_reauth_and_generation(self):
        ticket = self.start(max_attempts=2)
        self.core.lost(ticket)
        for change in (dict(actor=NODE), dict(verified=1), dict(session="other")):
            with self.assertRaises((ValueError, PermissionError)):
                self.stop(ticket, **change)
        with self.assertRaises(ValueError):
            self.stop(replace(ticket, attempt="old"))
        self.assertEqual(len(self.core.resources(OWNER)), 2)
        self.stop(ticket)
        self.assertIsNone(self.core.claim(ticket.task, NODE, PIN))
        self.core.authorize(OWNER, ticket.task, NODE, PIN, self.until)
        new = self.core.claim(ticket.task, NODE, PIN)
        with self.assertRaises(ValueError):
            self.stop(ticket)
        self.assertEqual({(r[1], r[2]) for r in self.core.resources(OWNER)}, {(2, new.attempt)})
        self.core.recover(OWNER, time.time_ns())
        with self.assertRaises(PermissionError):
            self.core.authorize(OWNER, ticket.task, NODE, PIN, self.until)

    def test_ticket_and_double_send(self):
        task = self.add()
        ticket = self.core.claim(task, NODE, PIN)
        with self.assertRaises(PermissionError):
            self.core.dispatch(replace(ticket, secret="x"), NODE, PIN, b"sample", "session")

        def dispatch(core, _):
            try:
                return core.dispatch(ticket, NODE, PIN, b"sample", "session")
            except ValueError:
                return False

        self.assertEqual(sum(self.race(range(4), dispatch)), 1)
        self.assertNotIn(ticket.secret, repr(ticket) + str(self.core.events(OWNER, task)))


class Receipts(Fixture):
    def setUp(self):
        super().setUp()
        self.task = self.add(max_attempts=2)
        self.ticket = self.core.claim(self.task, NODE, PIN)
        self.assertTrue(self.core.dispatch(self.ticket, NODE, PIN, b"sample", "session"))

    def complete(self, output=b"output", ticket=None):
        return self.core.completed(ticket or self.ticket, NODE, PIN, "session", "artifact", output)

    def review(self, actor=OWNER, output=b"output", accept=True):
        self.core.review(actor, self.task, self.ticket.attempt, output, criteria_ref="checks",
                         evidence_hash=digest(b"report"), accept=accept)

    def test_duplicate_receipt_and_acceptance_gate(self):
        def send(core, _):
            return core.completed(self.ticket, NODE, PIN, "session", "artifact", b"output")

        self.assertEqual(self.race(range(4), send), [digest(b"output")] * 4)
        self.assertFalse(self.core.resources(OWNER))
        self.assertEqual(self.core.status(OWNER, self.task)["state"], "review")
        child = self.add("child", dependencies=(self.task,))
        self.assertIsNone(self.core.claim(child, NODE, PIN))
        with self.assertRaises(ValueError):
            self.complete(b"conflict")
        with self.assertRaises(PermissionError):
            self.review(actor=NODE)
        with self.assertRaises(PermissionError):
            self.review(output=b"edited")
        self.review()
        self.assertTrue(self.core.claim(child, NODE, PIN))
        self.assertEqual(self.complete(), self.reopen().result(OWNER, self.task)["digest"])
        with self.assertRaises(ValueError):
            self.core.cancel(OWNER, self.task)
        with self.assertRaises(ValueError):
            self.review(accept=False)
        events = self.core.events(OWNER, self.task)
        self.assertEqual([e[2] for e in events].count("driver_completed"), 1)
        self.assertEqual(self.core.events(OWNER, self.task, events[-2][0]), events[-1:])

    def test_stale_never_releases_new_attempt(self):
        self.core.lost(self.ticket)
        with self.assertRaises(ValueError):
            self.complete()
        self.core.confirm_stopped(OWNER, self.task, self.ticket.attempt, session="session",
                                  evidence_hash=digest(b"checked"), verified_stopped=True)
        self.core.authorize(OWNER, self.task, NODE, PIN, self.until)
        new = self.core.claim(self.task, NODE, PIN)
        self.core.dispatch(new, NODE, PIN, b"sample", "new")
        with self.assertRaises(ValueError):
            self.complete()
        self.assertEqual(self.core.resources(OWNER)[0][2], new.attempt)

    def test_late_after_revocation(self):
        self.core.cancel(OWNER, self.task)
        with self.assertRaises(ValueError):
            self.complete()
        self.assertTrue(self.reopen().resources(OWNER))

    def test_revoke_before_review(self):
        self.complete()
        self.core.cancel(OWNER, self.task)
        with self.assertRaises(ValueError):
            self.review()
        with self.assertRaises(PermissionError):
            self.core.result(OWNER, self.task)

    def test_reject_requires_new_grant(self):
        self.complete()
        self.review(accept=False)
        self.assertIsNone(self.core.claim(self.task, NODE, PIN))
        self.assertEqual(self.core.status(OWNER, self.task)["state"], "failed")

    def test_bad_identity_expired_grant_and_incomplete_chain(self):
        with self.assertRaises(PermissionError):
            self.complete(ticket=replace(self.ticket, secret="other"))
        with patch("time.time", return_value=self.until):
            with self.assertRaises(PermissionError):
                self.complete()
        self.assertTrue(self.core.resources(OWNER))
        self.complete()
        with self.core._transaction() as db:
            db.execute("DELETE FROM events WHERE kind='running'")
        with self.assertRaises(ValueError):
            self.review()


class Driver(Fixture):
    def schedule(self):
        from cognitive_os.task_core import local
        spec = replace(self.spec, capability=local.CAPABILITY, input_hash=digest(local.encode([37, 9])))
        task = self.core.submit(OWNER, "work", spec)
        self.core.authorize(OWNER, task, local.NODE, local.pin(), self.until)
        return task

    def test_local_pin_failure_after_claim_rolls_back_before_any_store(self):
        from cognitive_os.task_core import local
        task = self.schedule()
        before = self.core.events(OWNER, task)
        measured = local.pin()
        with patch.object(local, "pin", side_effect=[measured, OSError("measurement unavailable")]):
            with self.assertRaises(OSError):
                local.execute(self.core, task, [37, 9], self.fail)
        self.assertEqual(self.reopen().events(OWNER, task), before)
        self.assertFalse(self.reopen().resources(OWNER))
        with patch.object(local, "pin", side_effect=[measured, digest(b"changed")]):
            self.assertIsNone(local.execute(self.core, task, [37, 9], self.fail))
        self.assertEqual(self.reopen().status(OWNER, task)["state"], "failed")
        self.assertEqual(self.reopen().events(OWNER, task)[-2][2], "not_sent")
        self.assertFalse(self.reopen().resources(OWNER))

    def test_actual_local_work_with_reopen_and_readback(self):
        from cognitive_os.task_core import local
        task = self.schedule()

        def save(ref, data):
            self.assertEqual(self.reopen().status(OWNER, task)["state"], "running")
            with (self.instance.parent / ref).open("xb") as f:
                f.write(data)

        self.assertEqual(local.execute(self.core, task, [37, 9], save), digest(b"28"))
        self.assertIsNone(local.execute(self.core, task, [37, 9], save))
        reopened = self.reopen()
        artifact = reopened.result(OWNER, task)
        actual = (self.instance.parent / artifact["artifact_ref"]).read_bytes()
        self.assertEqual(actual, b"28")
        reopened.review(OWNER, task, artifact["attempt"], actual, criteria_ref="stock",
                        evidence_hash=digest(b"independent check 28"), accept=True)
        self.assertEqual(self.reopen().status(OWNER, task)["state"], "accepted")
        self.assertEqual(list(self.core.path.parent.glob("*.sqlite3")), [self.core.path])

    def test_driver_fail_closed(self):
        from cognitive_os.task_core import local
        task = self.schedule()
        with self.assertRaises(ValueError):
            local.execute(self.core, task, ["command", 2], print)
        with self.assertRaises(PermissionError):
            self.core.claim(task, local.NODE, local.pin(), capability=TEXT)

        def broken(ref, data):
            raise OSError("disk unavailable")

        with self.assertRaises(OSError):
            local.execute(self.core, task, [37, 9], broken)
        self.assertEqual(self.reopen().status(OWNER, task)["state"], "unknown")
        self.assertTrue(self.core.resources(OWNER))

    def test_real_worker_exit_after_send(self):
        import subprocess
        import sys
        task = self.schedule()
        script = """
import os, sys
from cognitive_os.task_core import Core, local
core = Core(sys.argv[1], 'local', slots=2)
local.execute(core, sys.argv[2], [37, 9], lambda ref, data: os._exit(73))
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.instance), task],
                                check=False, timeout=20)
        self.assertEqual(result.returncode, 73)
        core = self.reopen()
        self.assertEqual(core.status(OWNER, task)["state"], "running")
        self.assertEqual(core.recover(OWNER, time.time_ns()), 1)
        self.assertEqual(core.status(OWNER, task)["state"], "unknown")
        self.assertEqual(len(core.resources(OWNER)), 1)
        attempt = core.status(OWNER, task)["current_attempt"]
        with self.assertRaises(PermissionError):
            core.attempt_record(NODE, task, attempt)
        record = core.attempt_record(OWNER, task, attempt)
        self.assertNotIn("worker_hash", record)
        self.assertTrue(record["session_ref"])
        # subprocess.run waited for this known, child-free local worker.
        proof = digest(f"{attempt}:wait:{result.returncode}".encode())
        core.confirm_stopped(OWNER, task, attempt, session=record["session_ref"],
                             evidence_hash=proof, verified_stopped=True)
        self.assertEqual(self.reopen().attempt_record(OWNER, task, attempt)["stop_digest"], proof)
        self.assertFalse(core.resources(OWNER))

    def test_process_race_same_gpu(self):
        import subprocess
        import sys
        tasks = [self.add(str(i), TEXT) for i in range(4)]
        script = """
import sys
from cognitive_os.task_core import Core
core = Core(sys.argv[1], 'local', slots=2)
print('ready', flush=True)
input()
print(int(core.claim(sys.argv[2], 'worker', sys.argv[3]) is not None))
"""
        procs = [subprocess.Popen([sys.executable, "-B", "-c", script, str(self.instance), task, PIN],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for task in tasks]
        try:
            for process in procs:
                self.assertEqual(process.stdout.readline().strip(), "ready")
            for process in procs:
                process.stdin.write("go\n")
                process.stdin.flush()
            results = [int(process.communicate(timeout=20)[0]) for process in procs]
            self.assertEqual(sum(results), 1)
            self.assertEqual(len(self.reopen().resources(OWNER)), 2)
        finally:
            for process in procs:
                if process.poll() is None:
                    process.kill()
                    process.communicate()


class RecoveryBoundary(Fixture):
    def test_dispatch_cancel_serialization(self):
        task = self.add()
        ticket = self.core.claim(task, NODE, PIN)

        def act(core, operation):
            if operation == "cancel":
                core.cancel(OWNER, task)
                return
            try:
                return core.dispatch(ticket, NODE, PIN, b"sample", "session")
            except ValueError:
                return False

        sent, _ = self.race(["dispatch", "cancel"], act)
        row = self.reopen().status(OWNER, task)
        self.assertEqual(row["state"], "cancel_requested" if sent else "cancelled")
        self.assertEqual(bool(self.core.resources(OWNER)), sent)
        self.assertTrue(row["revoked"])

    def test_receipt_rollback_and_exact_replay(self):
        task = self.add()
        ticket = self.core.claim(task, NODE, PIN)
        self.core.dispatch(ticket, NODE, PIN, b"sample", "session")
        with patch("cognitive_os.task_core.event", side_effect=OSError("storage failure")):
            with self.assertRaises(OSError):
                self.core.completed(ticket, NODE, PIN, "session", "out", b"data")
        reopened = self.reopen()
        self.assertTrue(reopened.resources(OWNER))
        self.assertEqual(reopened.status(OWNER, task)["state"], "running")
        reopened.completed(ticket, NODE, PIN, "session", "out", b"data")
        reopened.review(OWNER, task, ticket.attempt, b"data", criteria_ref="check",
                        evidence_hash=digest(b"ok"), accept=True)
        record = self.reopen().attempt_record(OWNER, task, ticket.attempt)
        self.assertEqual(record["review_digest"], digest(b"ok"))
        self.assertEqual(record["verdict"], "accepted")
