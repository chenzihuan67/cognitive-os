"""Exercise the fixed protocol without a listener or a real instance."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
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

    def test_base_and_selection(self):
        initial = self.read()
        self.assertEqual(initial["blockers"], ["trust_file_missing", "automatic_disabled", "last_start_not_ready"])
        active = "a"*40
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?", (active,))
        self.assertIn("selection_changed", self.read()["blockers"])
        self.store.runtime(active, "ready")
        self.assertEqual(self.read()["blockers"], ["trust_file_missing", "automatic_disabled"])

    def test_intent_and_hold(self):
        data = dict(self.store.status(), automatic=True, trusted=True, restart_hold=None)
        data["last_supervised_start"]["state"] = "ready"
        data["releases"] = ["hidden"]
        for change, expected in [({}, "no_pending"), ({"pending":"b"*40}, "qualification_unconfirmed"),
                                 ({"restart_hold":"unresolved_tasks"}, "blocked"),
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
