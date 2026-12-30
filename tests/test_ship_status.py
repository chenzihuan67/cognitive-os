"""Exercise the fixed protocol without a listener or a real instance."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import tempfile

from cognitive_os.remote_access import RemoteAccess
from cognitive_os.ship_update import ReleaseStore
from init_instance import initialize
from studio_kit.ship_status import read_status


class ShipStatus(TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = initialize(root / "synthetic")
        store = self.store = ReleaseStore(cfg)
        # No Studio, device, model or document handlers are available.
        self.host = SimpleNamespace(app=None, releases=store, instance=cfg)

    def read(self):
        call = Mock(side_effect=lambda name, args: RemoteAccess.dispatch(self.host, "personal", name, args))
        report = read_status(call)
        call.assert_called_once_with("updateStatus", {})
        self.assertEqual(report["connection"], "not_checked")
        self.assertEqual(report["developer_access"], "not_checked")
        return report

    def test_exact_pair_is_independent_of_recent_history_and_hidden_from_test_role(self):
        active = "1"*40
        previous = active[:-1]+"2"
        self.assertEqual(self.read()["selection_records"], dict(active="not_selected", previous="not_selected"))
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?,previous=?", (active, previous))
            db.executemany("INSERT INTO releases VALUES(?,?,?,?)",
                           [(c, "tree", "digest", "qualified") for c in (previous, active)] +
                           [(f"{n:040x}", "tree", "digest", "rejected") for n in range(19)])
        self.store.runtime(active, "ready")
        self.host.responding_release = active
        def query(name, args):
            return RemoteAccess.dispatch(self.host, "personal", name, args)
        data = query("updateStatus", {})
        self.assertEqual(len(data["releases"]), 20)
        self.assertEqual(data["releases"][-1]["commit"], active)
        self.assertEqual(data["selection_records"]["previous"], dict(commit=previous, state="qualified"))
        self.assertNotIn("selection_records", RemoteAccess.dispatch(self.host, "test", "updateStatus", {}))
        self.assertNotIn("selection_records", self.store.status())
        self.assertEqual(read_status(query, target=previous)["target_outcome"], "previous")
        for expected, change in (("not_qualified", "UPDATE releases SET state='rejected' WHERE commit_id=?"),
                                 ("missing", "UPDATE selection SET previous=?")):
            with closing(self.store.db()) as db, db:
                db.execute(change, (previous if expected == "not_qualified" else active[:-1]+"3",))
            self.assertEqual(query("updateStatus", {})["releases"], data["releases"])
            result = read_status(query, target=active)
            self.assertEqual(result["selection_records"], dict(active="qualified", previous=expected))
            self.assertEqual(result["automatic_switch"], "unknown")
            self.assertEqual(result["target_outcome"], "unverified")
            for key in ("signature", "backup", "rollback"):
                self.assertEqual(result[key], "not_checked")

    def test_exact_pair_must_bind_each_slot_and_agree_with_history(self):
        active = "a"*40
        previous = active[:-1]+"b"
        a = dict(commit=active, state="qualified")
        b = dict(commit=previous, state="qualified")
        pair = dict(active=a, previous=b)
        data = dict(self.store.status(), active=active, previous=previous, restart_hold=None, releases=[a])
        legacy = read_status(lambda *_: data)
        self.assertEqual(legacy["selection_records"], dict(active="qualified", previous="unconfirmed"))
        for bad in (None, [], {}, dict(active=a), dict(pair, extra=0), dict(active=b, previous=a),
                    dict(pair, previous=dict(b, state="hidden")), dict(pair, active=dict(a, state="missing")),
                    dict(pair, active=dict(a, state="not_qualified")), dict(pair, previous=dict(b, extra=1))):
            result = read_status(lambda *_: dict(data, selection_records=bad), target=active)
            self.assertEqual(result["state"], "unverified")
            self.assertNotIn("hidden", str(result))
        stale = dict(data, selection_records=pair, releases=[a, b, b])
        self.assertEqual(read_status(lambda *_: stale)["state"], "unverified")

    def test_base_and_selection(self):
        initial = self.read()
        self.assertEqual(initial["blockers"], ["trust_file_missing", "automatic_disabled", "last_start_not_ready"])
        active = "a"*40
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?", (active,))
        self.assertIn("selection_changed", self.read()["blockers"])
        self.store.runtime(active, "ready")
        self.assertEqual(self.read()["blockers"], ["trust_file_missing", "automatic_disabled"])

    def test_responder_must_load_from_the_exact_named_slot(self):
        from cognitive_os.ship import _managed_slot
        first = "a"*40
        next_id = first[:-1]+"b"
        checkout = self.store.slot(first) / "code"
        with patch.dict("os.environ", COGNITIVE_SHIP_RELEASE=first):
            for root in (checkout.parent, self.store.slot(next_id) / "code", self.store.root):
                self.assertIsNone(_managed_slot(self.store, root))
            self.host.responding_release = _managed_slot(self.store, checkout)
        self.assertEqual(self.host.responding_release, first)
        with patch.dict("os.environ", COGNITIVE_SHIP_RELEASE="unverified"):
            self.assertIsNone(_managed_slot(self.store, checkout))
        for selection in (first, next_id):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE selection SET active=?", (selection,))
            self.store.runtime(selection, "ready")
            result = self.read()
            self.assertEqual(result["supervisor"], "not_checked")
            self.assertEqual(result["responding_slot"], "selected" if selection == first else "different")
            if selection != first:
                self.assertNotIn(first, str(result))
                self.assertIn("responding_slot_changed", result["blockers"])
                self.assertEqual(result["automatic_switch"], "unknown")
            self.assertNotIn("responding_slot", RemoteAccess.dispatch(self.host, "test", "updateStatus", {}))

    def test_launch_record_is_single_use_and_bound_to_parent_and_full_slot(self):
        from cognitive_os.ship import _feed_start
        from cognitive_os.ship_update import child_environment
        version = "f"*40
        marker = "COGNITIVE_SHIP_FEED_START"
        for parent, slot, mode, expected in [
                (57, version, "requested", "requested"),
                (57, version, "not_requested", "not_requested"),
                (57, version, "pinned", "pinned"),
                (58, version, "requested", "unconfirmed"),
                (57, version[:-1]+"e", "requested", "unconfirmed"),
                (57, None, "requested", "unconfirmed"),
                (57, version, "requested:extra", "unconfirmed")]:
            with self.subTest(parent=parent, slot=slot, mode=mode), \
                    patch.dict("os.environ", {marker: f"57:{version}:{mode}"}), \
                    patch("os.getppid", return_value=parent):
                self.assertNotIn(marker, child_environment())
                self.assertEqual(_feed_start(slot), expected)
                self.assertEqual(_feed_start(slot), "unconfirmed")

    def test_entry_declaration_requires_parent_mode_slot_and_matching_list(self):
        from cognitive_os import ship, ship_update
        version = "a"*40
        record = f"145:{version}:requested:{ship_update.entry_contract()}"
        with patch.dict("os.environ", COGNITIVE_SHIP_ENTRY_START=record), patch("os.getppid",return_value=145):
            self.assertNotIn("COGNITIVE_SHIP_ENTRY_START", ship_update.child_environment())
            self.assertEqual(ship._entry_start(record, version, "requested"), "matching_v1")
            for item,slot,mode in [("",version,"requested"),(record,version,"pinned"),
                                   (record,version[:-1]+"b","requested"),(record,None,"requested"),
                                   ("1"+record,version,"requested"),(record+"x",version,"requested")]:
                self.assertEqual(ship._entry_start(item, slot, mode),"unconfirmed")
            with patch.object(ship_update,"STUDIO_ENTRIES",ship_update.STUDIO_ENTRIES-{"studio_kit/ship_status.py"}):
                self.assertEqual(ship._entry_start(record, version, "requested"), "unconfirmed")

    def test_entry_check_declaration_never_authorizes_switch_or_leaks_to_test_role(self):
        active = self.host.responding_release = "a"*40
        self.host.feed_at_launch = "requested"
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?", (active,))
        self.store.runtime(active,"ready")
        old = self.read()
        self.assertEqual(old["entry_checks_at_launch"], "unconfirmed")
        self.host.entry_checks_at_launch = "matching_v1"
        self.assertEqual(self.read(),dict(old,entry_checks_at_launch="matching_v1"))
        self.assertNotIn("entry_checks_at_launch",RemoteAccess.dispatch(self.host,"test","updateStatus",{}))
        data = RemoteAccess.dispatch(self.host,"personal","updateStatus",{})
        for change in (dict(trial=active),dict(feed_at_launch="unconfirmed"),
                       dict(last_supervised_start=dict(commit=active,state="stopped")),
                       dict(entry_checks_at_launch="private")):
            report = read_status(lambda *_: dict(data, **change))
            self.assertEqual(report["state"],"unverified")
            self.assertNotIn("private",str(report))
        self.host.responding_release = "b"*40
        self.assertEqual(self.read()["entry_checks_at_launch"],"unconfirmed")

    def test_launch_request_is_personal_and_independent_of_current_permission(self):
        active = self.host.responding_release = "a"*40
        self.store.runtime(active, "ready")
        for enabled in (1, 0):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE selection SET active=?,automatic=?", (active, enabled))
            for mode in ("requested", "not_requested", "pinned", "unconfirmed", "untrusted"):
                self.host.feed_at_launch = mode
                result = self.read()
                self.assertEqual(result["feed_at_launch"], "unconfirmed" if mode == "untrusted" else mode)
                self.assertEqual("automatic_disabled" in result["blockers"], not enabled)
                self.assertEqual("pinned_launch" in result["blockers"], mode == "pinned")
                self.assertEqual(result["supervisor"], "not_checked")
                self.assertNotIn("feed_at_launch", RemoteAccess.dispatch(self.host, "test", "updateStatus", {}))
        self.host.feed_at_launch = "requested"
        self.host.responding_release = active[:-1]+"b"
        self.assertEqual(self.read()["feed_at_launch"], "unconfirmed")
        data = dict(self.store.status(), restart_hold=None)
        fixed = dict(data, automatic=True, trusted=True, responding_slot="selected", feed_at_launch="pinned")
        staged = read_status(lambda *_: dict(fixed, pending="b"*40))
        self.assertEqual(staged["blockers"], ["pinned_launch"])
        self.assertEqual(staged["automatic_switch"], "blocked")
        self.assertEqual(read_status(lambda *_: dict(fixed, trial=active))["state"], "unverified")
        self.assertEqual(read_status(lambda *_: data)["feed_at_launch"], "unconfirmed")
        for slot, mode in (("different", "requested"), ("unconfirmed", "not_requested"),
                           ("selected", None), ("selected", False), ("selected", "hidden")):
            report = read_status(lambda *_: dict(data, responding_slot=slot, feed_at_launch=mode))
            self.assertEqual(report["state"], "unverified")
            self.assertNotIn("hidden", str(report))

    def test_legacy_or_ambiguous_responder_cannot_confirm_selection(self):
        data = dict(self.store.status(), restart_hold=None)
        self.assertEqual(read_status(lambda *_: data)["responding_slot"], "unconfirmed")
        for value in ("selected", False, None, "hidden", {}):
            self.assertEqual(read_status(lambda *_: dict(data, responding_slot=value))["state"], "unverified")

    def test_intent_and_hold(self):
        data = dict(self.store.status(), automatic=True, trusted=True, restart_hold=None)
        data["last_supervised_start"]["state"] = "ready"
        data["releases"] = ["hidden"]
        for change, expected in [({}, "no_pending"), ({"pending":"b"*40}, "qualification_unconfirmed"),
                                 ({"restart_hold":"unresolved_tasks"}, "blocked"),
                                 ({"restart_hold":"model_install_pending"}, "blocked"),
                                 ({"active":"a"*40,"trial":"a"*40}, "blocked")]:
            result = read_status(lambda *_: data | change)
            self.assertEqual(result["automatic_switch"], expected)
            self.assertNotIn("hidden", str(result))

    def test_fail_closed(self):
        data = dict(self.store.status(), restart_hold=None)
        for change in [{"active":"hidden"}, {"trusted":1}, {"automatic":"false"},
                       {"trial":"b"*40}, {"restart_hold":"hidden"}, {"last_supervised_start":{}}]:
            self.assertEqual(read_status(lambda *_: data | change)["state"], "unverified")
        call = Mock(side_effect=TimeoutError("hidden"))
        self.assertNotIn("hidden", str(read_status(call)))
        call.assert_called_once_with("updateStatus", {})

    def test_deferred_and_conflicting_history(self):
        active, previous, pending = ("1"*40, "2"*40, "3"*40)
        data = dict(self.store.status(), active=active, previous=previous, pending=pending,
                    restart_hold=None, automatic=True, trusted=True,
                    last_supervised_start=dict(commit=active, state="ready"))
        def report(*rows):
            return read_status(lambda *_: data | {"releases": list(rows)})
        hold = dict(commit=pending, state="deferred")
        self.assertEqual(report(hold)["blockers"], ["switch_deferred"])
        runtime = dict(hold, reason="windows_python_313_required")
        self.assertEqual(report(runtime)["blockers"], ["windows_python_313_required"])
        self.assertEqual(report(runtime)["automatic_switch"], "blocked")
        self.assertEqual(report(dict(runtime, state="staged"))["blockers"], [])
        self.assertEqual(report(dict(hold, reason="hidden"))["blockers"], ["switch_deferred"])
        self.assertEqual(report(hold)["automatic_switch"], "blocked")
        self.assertEqual(report(hold, hold)["state"], "unverified")
        for commit in (active, previous, pending):
            self.assertEqual(report(dict(commit=commit, state="rejected"))["state"], "unverified")
        other = pending[:-1] + "4"
        self.assertEqual(report(dict(commit=other, state="rejected"))["automatic_switch"],
                         "qualification_unconfirmed")

    def test_selection_consistency_with_a_separate_pending_candidate(self):
        a, b, c = ("1"*40, "2"*40, "3"*40)
        data = dict(self.store.status(), active=a, previous=b, pending=c, trial=a,
                    restart_hold=None, trusted=True, automatic=True)
        for change in ({"previous":a}, {"trial":c}, {"pending":a}, {"pending":b},
                       {"active":None, "trial":None}):
            self.assertEqual(read_status(lambda *_: data | change)["state"], "unverified")
        report = read_status(lambda *_: data)
        self.assertEqual(report["automatic_switch"], "blocked")
        self.assertIn("trial", report["blockers"])
        self.assertEqual(report["pending"], c)

    def test_specific_candidate_is_local_and_never_adds_a_request_argument(self):
        a, b = "a"*40, "a"*39+"b"
        data = dict(self.store.status(), active=a, restart_hold=None, automatic=True, trusted=True,
                    last_supervised_start=dict(commit=a, state="ready"), responding_slot="selected")
        def check(expected, state=None, **changes):
            rows = [dict(commit=b, state=state, ignored="hidden")] if state else []
            call = Mock(return_value=data | {"releases": rows} | changes)
            outcome = read_status(call, target=b)
            call.assert_called_once_with("updateStatus", {})
            self.assertNotIn("hidden", str(outcome))
            self.assertEqual(outcome["target_outcome"], expected)
        check("not_in_view", releases=[dict(commit=a, state="qualified")])
        check("past_qualification", "qualified")
        check("pending_qualified", "qualified", pending=b)
        check("pending", "staged", pending=b)
        check("checking", "probing", pending=b)
        check("deferred", "deferred", pending=b)
        check("trial", active=b, trial=b)
        check("previous", previous=b)
        check("selected", active=b)
        check("rejected_or_rolled_back", "rejected")
        check("superseded_or_withdrawn", "superseded")
        check("timed_out", "timed_out")
        check("interrupted", "interrupted")
        ready = dict(commit=b, state="ready")
        check("selected_last_ready", active=b, last_supervised_start=ready, responding_slot="unconfirmed")
        check("responding_last_ready", active=b, last_supervised_start=ready)
        check("unverified", active=b, last_supervised_start=ready, responding_slot="different")
        for records in [[dict(commit=b, state="rejected")]*2, [dict(commit=b, state="hidden")],
                        [dict(commit=b, state="probing")], [dict(commit=b, state="qualified")]*21, None]:
            check("unverified", releases=records)

    def test_bad_target_makes_no_request_and_failure_propagates_no_details(self):
        call = Mock(side_effect=RuntimeError("hidden"))
        for bad in ["", "short", "A"*40, "1"*41, "f"*40+"\n", False, {}]:
            self.assertEqual(read_status(call, target=bad)["target_outcome"], "unverified")
        call.assert_not_called()
        response = read_status(call, target="1"*40)
        call.assert_called_once_with("updateStatus", {})
        self.assertEqual(response["target_outcome"], "unverified")
        self.assertNotIn("hidden", str(response))

    def test_current_selection_beyond_history_window_and_unknown_historical_outcome(self):
        old, current = "e"*40, "f"*40
        with closing(self.store.db()) as db, db:
            for commit in [old, current]+[f"{n:040x}" for n in range(20)]:
                db.execute("INSERT INTO releases VALUES(?,?,?,?)",
                           (commit, "tree", "digest", "qualified" if commit == current else "rejected"))
            db.execute("UPDATE selection SET active=?", (current,))
        self.store.runtime(current, "ready")
        self.host.responding_release = current
        def query(action, args):
            return RemoteAccess.dispatch(self.host, "personal", action, args)
        self.assertEqual(read_status(query, target=current)["target_outcome"], "responding_last_ready")
        self.assertEqual(read_status(query, target=old)["target_outcome"], "not_in_view")
        self.assertNotIn("target_outcome", read_status(query))
