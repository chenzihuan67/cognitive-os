"""Isolated synthetic ledgers. Neither a real signature nor an installed Ship."""
from contextlib import closing
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from cognitive_os import ship_handoff, ship_update as update
from init_instance import initialize


A, B, C = (c * 40 for c in "abc")


class Recovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = initialize(self.root / "synthetic")
        self.store = update.ReleaseStore(self.cfg)
        for version in (A, B, C):
            self.sql("INSERT INTO releases VALUES (?,?,?,'qualified')",
                     (version, version, version[0] * 64))
        self.sql("UPDATE selection SET active=?,automatic=1", (A,))
        self.sql("UPDATE release_intent SET pending=?", (B,))
        self.store.runtime(A, 'ready')
        self.store.validate = Mock(return_value=self.root)
        self.store.probe = Mock(return_value=True)

    def sql(self, query, args=()):
        with closing(self.store.db()) as db, db:
            db.execute(query, args)

    def selection(self, active, previous, pending, trial):
        now = update.ReleaseStore(self.cfg).status()
        self.assertEqual((now['active'], now['previous'], now['pending'], now['trial']),
                         (active, previous, pending, trial))
        return now

    def trial(self):
        self.store.activate(B)
        self.sql("UPDATE release_intent SET pending=?", (C,))
        self.store.probe.reset_mock()
        self.store.validate.reset_mock()

    def test_no_nested_activation_or_probe(self):
        self.trial()
        for automatic in (True, False):
            with self.assertRaises(ValueError):
                self.store.activate(C, automatic=automatic)
        self.assertFalse(self.store.qualify(C))
        self.assertFalse(self.store.select_qualified(C, B, automatic=False))
        self.store.probe.assert_not_called()
        self.store.validate.assert_not_called()
        self.selection(B, A, C, B)
        self.store.runtime(B, 'ready')
        self.store.activate(C)
        self.selection(C, B, None, C)

    def test_late_trial_after_candidate_validation(self):
        def change(commit, **kwargs):
            if commit == B:
                self.sql("UPDATE release_intent SET trial=?", (A,))
            return self.root
        self.store.validate.side_effect = change
        self.assertFalse(self.store.select_qualified(B, A))
        self.selection(A, None, B, A)

    def test_corrupt_fallback_keeps_candidate_unrejected(self):
        def damaged(commit, **kwargs):
            if commit == A:
                raise ValueError("synthetic")
            return self.root
        self.store.validate.side_effect = damaged
        self.assertFalse(self.store.select_qualified(B, A))
        s = self.selection(A, None, B, None)
        self.assertEqual(next(r['state'] for r in s['releases'] if r['commit'] == B), 'deferred')
        self.store.validate.side_effect = None
        self.store.activate(B)
        self.selection(B, A, None, B)

    def test_unqualified_and_late_changed_rollback_record(self):
        self.sql("UPDATE releases SET state='rejected' WHERE commit_id=?", (A,))
        self.assertFalse(self.store.select_qualified(B, A))
        self.selection(A, None, B, None)
        self.sql("UPDATE releases SET state='qualified'")
        def change(commit, **kwargs):
            if commit == A:
                self.sql("UPDATE releases SET sha=? WHERE commit_id=?", ('8'*64, A))
            return self.root
        self.store.validate.side_effect = change
        self.assertFalse(self.store.select_qualified(B, A))
        self.selection(A, None, B, None)

    def outstanding(self):
        import time
        from cognitive_os.task_core import Core, Request, digest
        core = Core(self.cfg, "owner")
        core.workflow("owner", "work", "lab", "goal")
        until = int(time.time()) + 600
        pin = digest(b"fixture")
        task = core.submit("owner", "sample", Request("work", "gpu.text.v1", "ref", digest(b"in"), until))
        core.authorize("owner", task, "fixture", pin, until)
        ticket = core.claim(task, "fixture", pin)
        core.dispatch(ticket, "fixture", pin, b"in", "session")
        core.lost(ticket)
        self.assertEqual(update.task_hold(self.cfg), "unresolved_tasks")
        return core, task, ticket

    def test_rollback_waits_for_independent_stop(self):
        from cognitive_os.task_core import digest
        self.trial()
        core, task, ticket = self.outstanding()
        before = self.store.status()
        for failed in (None, B):
            with self.assertRaisesRegex(ValueError, "unresolved"):
                self.store.rollback(failed_trial=failed)
            self.assertEqual(self.store.status(), before)
        self.store.validate.assert_not_called()
        core.confirm_stopped("owner", task, ticket.attempt, session="session",
                             evidence_hash=digest(b"checked"), verified_stopped=True)
        self.store.rollback(failed_trial=B)
        self.selection(A, None, C, None)

    def test_rollback_rechecks_late_task(self):
        self.trial()
        def change(*args, **kwargs):
            self.outstanding()
            return self.root
        self.store.validate.side_effect = change
        with self.assertRaisesRegex(ValueError, "unresolved"):
            self.store.rollback(failed_trial=B)
        self.selection(B, A, C, B)

    def test_manual_rollback_cannot_discard_late_pending(self):
        self.trial()
        self.sql("UPDATE release_intent SET pending=NULL")
        def change(*args, **kwargs):
            self.sql("UPDATE release_intent SET pending=?", (C,))
            return self.root
        self.store.validate.side_effect = change
        with self.assertRaisesRegex(ValueError, "intent changed"):
            self.store.rollback()
        self.selection(B, A, C, B)

    def test_broken_previous_cannot_be_selected_during_rollback(self):
        self.trial()
        self.sql("UPDATE releases SET state='rejected' WHERE commit_id=?", (A,))
        with self.assertRaises(ValueError):
            self.store.rollback(failed_trial=B)
        self.selection(B, A, C, B)

    def test_interrupted_trial_must_recheck_fallback_before_boot(self):
        self.trial()
        self.sql("UPDATE releases SET state='rejected' WHERE commit_id=?", (A,))
        with patch.object(update.subprocess, "Popen") as start:
            with self.assertRaises(ValueError):
                update.managed_launch(self.store,self.cfg.parent,self.root,no_browser=True)
            start.assert_not_called()
        self.selection(B, A, C, B)

    def test_switch_cannot_use_replaced_candidate_record(self):
        def change(commit, **kwargs):
            if commit == A:
                self.sql("UPDATE releases SET tree=? WHERE commit_id=?", ('9'*40, B))
            return self.root
        self.store.validate.side_effect = change
        self.assertFalse(self.store.select_qualified(B, A))
        self.selection(A, None, B, None)

    def test_changed_fallback_during_trial_validation_keeps_trial_unresolved(self):
        self.trial()
        def change(commit, **kwargs):
            if commit == B:
                self.sql("UPDATE releases SET sha=? WHERE commit_id=?", ("9"*64, A))
            return self.root
        self.store.validate.side_effect = change
        with patch.object(update.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(ValueError, "record changed"):
                update.managed_launch(self.store, self.cfg.parent, self.root, no_browser=True)
            launch.assert_not_called()
        self.selection(B, A, C, B)

    def test_supersession_during_retention_check_preserves_new_intent(self):
        def change(commit, *, entries, record):
            if commit == A:
                entries.add("studio_kit/start.py")
                self.sql("UPDATE release_intent SET pending=?", (C,))
            return self.root
        self.store.validate.side_effect = change
        self.assertFalse(self.store.select_qualified(B, A))
        s = self.selection(A, None, C, None)
        self.assertTrue(all(row["state"] == "qualified" for row in s["releases"]))

    def test_temporary_task_hold_is_not_a_broken_fallback(self):
        with patch.object(update, "update_hold", return_value=None), \
                patch.object(update, "task_hold", side_effect=["unresolved_tasks", None]):
            self.assertEqual(update._live_decision(self.store, A, None, None, None), (None, None))
            self.selection(A, None, B, None)
            self.assertEqual(update._live_decision(self.store, A, None, None, None), (B, None))

    def test_runtime_hold_preserves_intent_and_drains_nothing(self):
        self.store.probe.side_effect = update.WindowsRuntimeRequired
        self.assertEqual(update._live_decision(self.store,A,None,None,None), (None,B))
        self.assertEqual(update._live_decision(self.store,A,B,None,None), (None,B))
        self.store.probe.assert_called_once_with(B)
        s = self.selection(A,None,B,None)
        row = next(r for r in s["releases"] if r["commit"] == B)
        self.assertEqual((row["state"],row["reason"]), ("deferred","windows_python_313_required"))
        self.assertFalse(self.store.select_qualified(B,A))
        with self.assertRaisesRegex(ValueError, "3.13"):
            self.store.activate(B)
        self.store.probe.side_effect = None
        self.assertEqual(update._live_decision(self.store,A,None,None,None), (B,None))
        self.assertTrue(self.store.select_qualified(B,A))
        s = self.selection(B,A,None,B)
        self.assertFalse(any("reason" in row for row in s["releases"]))

    def test_startup_hold_does_not_retry_on_each_live_poll(self):
        child = self.child()
        child.poll.side_effect = [None,None,None,0]
        self.store.probe.side_effect = update.WindowsRuntimeRequired
        with patch.object(update.time, "sleep"):
            self.assertEqual(self.launch(child), [A])
        self.store.probe.assert_called_once_with(B)
        child.stdin.write.assert_not_called()
        self.selection(A,None,B,None)

    def test_late_hold_cannot_be_attributed_to_a_new_candidate(self):
        def replaced(commit):
            self.sql("UPDATE releases SET state='superseded' WHERE commit_id=?",(commit,))
            self.sql("UPDATE release_intent SET pending=?",(C,))
            raise update.WindowsRuntimeRequired
        self.store.probe.side_effect = replaced
        self.assertFalse(self.store.qualify(B))
        self.assertFalse(any("reason" in row for row in self.selection(A,None,C,None)["releases"]))

    def test_nested_timeout_consumes_only_original_intent_without_retry(self):
        del self.store.probe
        for stage in (b"DELIVERY", b"CONTROLS", b"HOST", b"LOOPBACK"):
            for eol in (b"\n", b"\r\n"):
                self.sql("UPDATE releases SET state='staged' WHERE commit_id=?", (B,))
                self.sql("UPDATE release_intent SET pending=?", (B,))
                child = Mock(returncode=1, stdout=b"SHIP_HEALTH_TIMEOUT_" + stage + eol, stderr=b"")
                with patch.object(update.subprocess, "run", return_value=child) as run:
                    self.assertFalse(self.store.qualify(B))
                    self.assertFalse(self.store.qualify(B))
                run.assert_called_once()
                state = self.selection(A, None, None, None)
                row = next(r for r in state["releases"] if r["commit"] == B)
                self.assertEqual(row["state"], "timed_out")
                self.assertNotIn("reason", row)

    def test_ambiguous_timeout_is_not_a_timeout_or_success(self):
        signal = b"SHIP_HEALTH_TIMEOUT_HOST\n"
        for rc, out, err in [(0,signal,b""), (3,signal,b""), (1,signal+b"extra",b""),
                             (1,signal,b"extra"), (1,b"SHIP_HEALTH_TIMEOUT_UNKNOWN\n",b""),
                             (1,signal.rstrip(),b""), (1,b"",b"")]:
            child = Mock(returncode=rc, stdout=out, stderr=err)
            with patch.object(update.subprocess, "run", return_value=child):
                self.assertFalse(update.ReleaseStore.probe(self.store, B))

    def test_superseded_timeout_leaves_new_intent_alone(self):
        del self.store.probe
        def replaced(*args, **kwargs):
            self.sql("UPDATE releases SET state='superseded' WHERE commit_id=?", (B,))
            self.sql("UPDATE release_intent SET pending=?", (C,))
            return Mock(returncode=1, stdout=b"SHIP_HEALTH_TIMEOUT_HOST\n", stderr=b"")
        with patch.object(update.subprocess, "run", side_effect=replaced):
            self.assertFalse(self.store.qualify(B))
        state = self.selection(A, None, C, None)
        self.assertEqual(next(r["state"] for r in state["releases"] if r["commit"] == B), "superseded")

    def test_only_exact_runtime_signal_for_an_integrated_candidate_can_hold(self):
        signal = b"SHIP_WINDOWS_PYTHON_313_REQUIRED\n"
        probe = lambda: update.ReleaseStore.probe(self.store,B)
        with patch.object(update, "needs_newer_windows_python", return_value=True) as old, \
                patch.object(update.subprocess, "run") as call:
            call.return_value = Mock(returncode=3,stdout=signal,stderr=b"")
            self.assertFalse(probe())  # A standalone build cannot claim this reason.
            for part in ("studio_kit/start.py","mini_center/workspace.py"):
                path = self.root / part
                path.parent.mkdir()
                path.touch()
            with self.assertRaises(update.WindowsRuntimeRequired):
                probe()
            for rc,out,err in ((1,signal,b""),(3,signal+b"extra",b""),(3,signal,b"details")):
                call.return_value=Mock(returncode=rc,stdout=out,stderr=err)
                self.assertFalse(probe())
            old.return_value=False
            call.return_value=Mock(returncode=3,stdout=signal,stderr=b"")
            self.assertFalse(probe())

    def test_runtime_reason_never_carries_into_an_unrelated_hold(self):
        self.store.probe.side_effect = update.WindowsRuntimeRequired
        self.assertFalse(self.store.qualify(B))
        self.store.probe.side_effect = None
        self.assertTrue(self.store.qualify(B))
        self.store.validate.side_effect = [self.root, ValueError()]
        self.assertFalse(self.store.select_qualified(B,A))
        row = next(r for r in self.selection(A,None,B,None)["releases"] if r["commit"] == B)
        self.assertEqual(row["state"], "deferred")
        self.assertNotIn("reason", row)

    def test_interpreter_floor_only_applies_to_earlier_windows(self):
        for platform, version, expected in (("nt",(3,11),True), ("nt",(3,12),True),
                                            ("nt",(3,13),False), ("posix",(3,11),False)):
            with patch.object(update, "os", Mock(name="platform")), \
                    patch.object(update, "sys", version_info=version):
                update.os.name=platform
                self.assertIs(update.needs_newer_windows_python(), expected)

    def test_live_invalid_permission_during_probe_preserves_running_child(self):
        child = self.child()
        child.poll.side_effect = [None, None, 0]
        def corrupt(commit):
            self.sql("UPDATE selection SET automatic=2")
            return True
        self.store.probe.side_effect = corrupt
        with patch.object(update, 'update_hold', side_effect=['hold'] + [None]*10), \
                patch.object(update.time, 'sleep'):
            self.assertEqual(self.launch(child), [A])
        child.stdin.write.assert_not_called()
        self.sql("UPDATE selection SET automatic=0")
        self.selection(A, None, B, None)

    def test_revoke_during_validation(self):
        def revoke(commit, **kwargs):
            self.sql("UPDATE selection SET automatic=2")
            return self.root
        self.store.validate.side_effect = revoke
        self.assertFalse(self.store.select_qualified(B, A))
        with self.assertRaises(ValueError):
            self.store.status()
        self.sql("UPDATE selection SET automatic=0")
        self.selection(A, None, B, None)

    def test_hold_rechecked_after_rollback_validation(self):
        with patch.object(update, "update_hold", return_value="connector_resume_disabled"):
            self.assertFalse(self.store.select_qualified(B, A))
        self.selection(A, None, B, None)

    def test_metadata_rejects_impossible_choices_without_writes(self):
        for active, previous, pending in [(None, A, C), (A, B, A), (A, B, B)]:
            self.sql("UPDATE selection SET active=?,previous=?", (active, previous))
            self.sql("UPDATE release_intent SET pending=?", (pending,))
            before = self.store.database.read_bytes()
            with self.subTest(active=active, previous=previous, pending=pending):
                with self.assertRaises(ValueError):
                    ship_handoff.selection_metadata(self.cfg.parent)
                with self.assertRaises(ValueError):
                    self.store.status()
                self.assertEqual(self.store.database.read_bytes(), before)

    def child(self, ready=True):
        child = Mock(stdin=Mock(), stdout=io.StringIO('SHIP_MANAGED_READY\n' if ready else ''))
        child.wait.return_value = 0 if ready else 1
        child.poll.return_value = child.wait.return_value
        return child

    def launch(self, *responses, stop=None):
        with patch.object(update.subprocess, "Popen", side_effect=responses) as launch, \
                patch.object(update, "child_environment", side_effect=dict):
            result = update.managed_launch(self.store, self.cfg.parent, self.root,
                                           no_browser=True, stop_event=stop)
        self.assertEqual(result, 0)
        return [item.kwargs['env'].get('COGNITIVE_SHIP_RELEASE') for item in launch.call_args_list]

    def test_report_actual_launch_mode_even_with_inherited_record(self):
        self.sql("UPDATE release_intent SET pending=NULL")
        for follow, mode in ((True, "requested"), (False, "not_requested")):
            with patch.dict("os.environ", COGNITIVE_SHIP_FEED_START="stale", COGNITIVE_SHIP_ENTRY_START="old"), \
                    patch("cognitive_os.signed_feed.SignedFeed") as feed, \
                    patch.object(update.subprocess, "Popen", return_value=self.child()) as launch:
                result = update.managed_launch(self.store, self.cfg.parent, self.root,
                                               follow_signed_releases=follow, no_browser=True)
                self.assertEqual(result, 0)
                self.assertEqual(feed.call_count, int(follow))
                launch.assert_called_once()
                env = launch.call_args.kwargs["env"]
                self.assertEqual(env["COGNITIVE_SHIP_FEED_START"], f"{update.os.getpid()}:{A}:{mode}")
                self.assertEqual(env["COGNITIVE_SHIP_ENTRY_START"],
                                 f"{update.os.getpid()}:{A}:{mode}:{update.entry_contract()}")
                self.assertEqual(env["COGNITIVE_SHIP_RELEASE"], A)

    def test_pinned_reuse_does_not_follow_or_switch_a_later_candidate(self):
        self.sql("UPDATE release_intent SET pending=NULL")
        child = self.child()
        def stage_during_run(*args, **kwargs):
            self.sql("UPDATE release_intent SET pending=?", (B,))
            return child
        child.poll.side_effect = [None, 0]
        with patch.object(update.subprocess, "Popen", side_effect=stage_during_run) as launch, \
                patch.object(update, "_live_decision") as decision, patch.object(update.time, "sleep"):
            self.assertEqual(update._supervise(self.store, self.cfg.parent, self.root, [], None,
                                                None, True, pinned=A), 0)
            decision.assert_not_called()
            self.assertEqual(launch.call_args.kwargs["env"]["COGNITIVE_SHIP_FEED_START"],
                             f"{update.os.getpid()}:{A}:pinned")
        self.selection(A, None, B, None)

    def test_failed_creation_recovers_previous_before_newer_candidate(self):
        self.trial()
        self.assertEqual(self.launch(OSError("spawn failed"), self.child()), [B, A])
        self.store.probe.assert_not_called()
        now = self.selection(A, None, C, None)
        self.assertEqual(now["last_supervised_start"], dict(commit=A, state='stopped'))

    def test_trial_exits_before_ready_no_leapfrog(self):
        self.trial()
        self.assertEqual(self.launch(self.child(False), self.child()), [B, A])
        self.store.probe.assert_not_called()
        self.selection(A, None, C, None)

    def test_failed_creation_outside_trial_never_launches_twice(self):
        self.sql("UPDATE release_intent SET pending=NULL")
        with self.assertRaises(OSError):
            self.launch(OSError("spawn failed"))
        now = self.selection(A, None, None, None)
        self.assertEqual(now["last_supervised_start"], dict(commit=A, state='stopped'))

    def test_explicit_owner_interrupt_requests_clean_stop(self):
        self.sql("UPDATE release_intent SET pending=NULL")
        child = self.child()
        child.poll.side_effect = [KeyboardInterrupt, None, 0]
        self.assertEqual(self.launch(child), [A])
        child.stdin.write.assert_called_once_with("STOP\n")
        child.wait.assert_called_once()

    def test_live_rollback_damage_does_not_drain_or_repeat_probe(self):
        child = self.child()
        child.poll.side_effect = [None, None, 0]
        calls = []
        def damage(commit, **kwargs):
            calls.append(commit)
            if calls.count(A) > 1:
                raise ValueError("damaged after child started")
            return self.root
        self.store.validate.side_effect = damage
        with patch.object(update, 'update_hold', side_effect=['hold'] + [None]*10), \
                patch.object(update.time, 'sleep'):
            self.assertEqual(self.launch(child), [A])
        self.store.probe.assert_called_once_with(B)
        child.stdin.write.assert_not_called()
        self.selection(A, None, B, None)
