"""Independent, marked Studio fixtures. No service, platform SDK or app execution."""
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.studio_server import _local_dispatch
from mini_center import workspace
if __package__:
    from .test_mini_bindings import broken, BOOKING, CATALOG
else:
    from test_mini_bindings import broken, BOOKING, CATALOG


class BindingFlow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch("tempfile.tempdir", temp.name))
        self.handle = workspace.create(("wechat",))
        self.desk, self.slots = self.enterContext(workspace.reopen(self.handle))
        self.project = self.slots[0]
        self.desk.app.selection = ("1", self.project)

    def offers(self):
        return _local_dispatch(self.desk.app, "snapshot", {})["mini_offers"]

    def test_invalid_install_does_not_disable_other_target(self):
        with broken("douyin", "booking", BOOKING[0]):
            with self.assertRaises(ValueError):
                self.desk.packs.change("install", "douyin")
            self.assertEqual(self.desk.packs.status(), {"wechat":"enabled", "douyin":"absent"})
            self.desk.allow(self.project, "wechat", 60)
            self.assertTrue(self.desk.export(self.offers()[0])["data"])

    def test_failed_change_keeps_previous_version(self):
        self.desk.save(self.project, 0, "booking", "blue")
        with broken("wechat", "catalog", CATALOG[0]):
            with self.assertRaises(ValueError):
                self.desk.preview(self.project, 1, "catalog", "jade")
            with self.assertRaises(ValueError):
                self.desk.save(self.project, 1, "catalog", "jade")
        self.assertEqual(self.desk.history(self.project), [(1, "booking", "blue")])

    def test_rejected_delivery_cannot_resurface(self):
        self.desk.allow(self.project, "wechat", 60)
        offer, = self.offers()
        with broken("wechat", "booking", BOOKING[1]):
            with self.assertRaises(ValueError):
                _local_dispatch(self.desk.app, "miniExport", offer)
        self.assertFalse(self.offers())

    def test_malformed_template_during_staging(self):
        self.desk.save(self.project, 0, "catalog", "jade")
        self.desk.allow(self.project, "wechat", 60, expected=1)
        offer, = self.offers()
        with self.desk.stage_local(offer) as (_, deliver):
            with broken("wechat", "catalog", CATALOG[6]), self.assertRaises(ValueError):
                deliver(lambda: self.fail("unexpected delivery"))
        self.assertFalse(self.desk.pending or self.desk.staging)

    def test_snapshot_is_not_the_grant(self):
        self.desk.packs.change("install", "douyin")
        self.desk.allow(self.project, "wechat", 60)
        self.desk.allow(self.project, "douyin", 60)
        wx, dy = self.offers()
        wx["sha256"] = "0"*64
        with self.assertRaises(ValueError):
            self.desk.export(wx)
        fresh, other = self.offers()
        self.assertNotEqual(wx, fresh)
        self.assertEqual(dy, other)
        with broken("wechat", "booking", BOOKING[1]):
            with self.assertRaises(ValueError):
                self.desk.export(fresh)
            self.assertTrue(self.desk.export(dy)["data"])
        self.assertFalse(self.offers())

    def test_matching_but_invalid_disabled_payload(self):
        from mini_center.templates import bundle
        packs = self.desk.packs
        packs.change("disable", "wechat")
        with broken("wechat", "booking", BOOKING[0]):
            with packs.transaction() as db:
                db.execute("UPDATE packs SET payload=? WHERE target='wechat'", (bundle("wechat"),))
            self.assertEqual(packs.status()["wechat"], "invalid")
            with self.assertRaises(ValueError):
                packs.change("enable", "wechat")
            with packs.transaction() as db:
                self.assertEqual(packs.row(db, "wechat")[1], 0)
