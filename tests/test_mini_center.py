import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from init_instance import initialize
from cognitive_os.studio import Studio
from cognitive_os.studio_server import dispatch, _local_dispatch
from mini_center import Packs, attach
from mini_center.templates import TARGETS, bundle


class MiniPrograms(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = initialize(Path(tmp.name) / "instance")
        self.app = Studio(self.config)
        self.a, self.b = [self.app.project("同名合成") for _ in range(2)]
        self.desk = attach(self.app, self.config)
        self.packs = Packs(self.config)
        for target in TARGETS:
            self.packs.change("install", target)
            self.desk.allow(self.a, target, 60)
        self.wx, self.dy = self.offers()

    def offers(self):
        return _local_dispatch(self.app, "snapshot", {})["mini_offers"]

    def export(self, request):
        return _local_dispatch(self.app, "miniExport", request)

    def test_default_and_remote_dispatch(self):
        ordinary = Studio(self.config)
        self.assertNotIn("mini_offers", _local_dispatch(ordinary, "snapshot", {}))
        self.assertNotIn("mini_offers", dispatch(self.app, "snapshot", {}))
        with self.assertRaises(KeyError):
            dispatch(self.app, "miniExport", self.wx)
        with self.assertRaises(KeyError):
            _local_dispatch(ordinary, "miniExport", self.wx)
        self.assertEqual(attach(ordinary, self.config).offers(ordinary.snapshot()["projects"]), [])

    def test_native_archives(self):
        for request in (self.wx, self.dy):
            target = request["target"]
            result = self.export(request)
            data = base64.b64decode(result["data"], validate=True)
            self.assertEqual(hashlib.sha256(data).hexdigest(), result["sha256"])
            self.assertEqual(data, bundle(target))
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                self.assertIsNone(z.testzip())
                config = json.loads(z.read("project.config.json"))
                self.assertNotIn("appid", config)
                self.assertEqual(config["projectname"], "demo-" + target)
                page, = json.loads(z.read("app.json"))["pages"]
                self.assertCountEqual(z.namelist(), ["project.config.json", "app.js", "app.json"] +
                                      [page+"."+ext for ext in ("js", "json", *TARGETS[target])])
                for path in z.namelist():
                    for secret in [self.a, self.b, "同名合成", request["ticket"], str(self.config)]:
                        self.assertNotIn(secret.encode(), z.read(path))
        self.assertEqual(self.offers(), [])
        self.assertFalse(self.app.snapshot()["tasks"])

    def test_independent_removal_and_reinstall(self):
        for target, old in zip(TARGETS, (self.wx, self.dy)):
            self.packs.change("uninstall", target)
            self.assertEqual(self.packs.status()[target], "absent")
            self.packs.change("install", target)
            with self.assertRaises(ValueError):
                self.export(old)
            self.desk.allow(self.a, target, 60)
        self.assertEqual(len(self.offers()), 2)
        self.packs.change("uninstall", "wechat")
        self.assertEqual(self.offers()[0]["target"], "douyin")
        self.export(self.offers()[0])

    def test_disable_invalidates_old_grants(self):
        self.packs.change("disable", "douyin")
        with self.assertRaises(ValueError):
            self.desk.allow(self.a, "douyin", 60)
        self.packs.change("enable", "douyin")
        self.assertEqual(self.offers(), [self.wx])

    def test_no_path_target_or_project_substitution(self):
        for change in ({"project":self.b}, {"target":"douyin"}, {"path":"bad"}, {"command":"bad"}):
            with self.assertRaises(ValueError):
                self.export(dict(self.wx, **change))
        self.export(self.wx)

    def test_revoke_and_expire(self):
        self.desk.revoke(self.a, "wechat")
        with self.assertRaises(ValueError):
            self.export(self.wx)
        with patch("mini_center.time.monotonic", return_value=float("inf")):
            with self.assertRaises(ValueError):
                self.export(self.dy)

    def test_closed(self):
        Studio(self.config).close_project(self.a)
        with self.assertRaises(ValueError):
            self.export(self.wx)
        self.assertFalse(self.offers())

    def test_damaged_payload(self):
        with self.packs.transaction() as db:
            db.execute("UPDATE packs SET payload=x'00' WHERE target='wechat'")
        self.assertEqual(self.packs.status()["wechat"], "invalid")
        with self.assertRaises(ValueError):
            self.export(self.wx)
        self.export(self.dy)

    def test_duplicate_click(self):
        def get(_):
            try:
                self.export(self.wx)
                return 1
            except ValueError:
                return 0
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(get, range(2))), 1)

    def test_broken_optional_store(self):
        with self.packs.transaction() as db:
            db.execute("ALTER TABLE packs RENAME TO broken")
        self.assertFalse(self.offers())
        self.assertTrue(self.app.project("原功能"))


class Demo(unittest.TestCase):
    def test_minimal_local_session(self):
        from mini_center.launch import demo
        with demo(["wechat"]) as app:
            self.assertEqual(_local_dispatch(app, "diagnostics", {}), {})
            for action in ("submit", "project", "run", "remoteOwner", "assetPage", "close"):
                with self.assertRaises(ValueError):
                    _local_dispatch(app, action, {})
            offer, = _local_dispatch(app, "snapshot", {})["mini_offers"]
            self.assertEqual(offer["target"], "wechat")
            self.assertTrue(_local_dispatch(app, "miniExport", offer)["data"])
        self.assertFalse(app.path.exists())

    def test_no_implicit_launch(self):
        from mini_center.launch import main
        with patch("sys.argv", ["demo", "douyin"]), patch("builtins.input", return_value=""), \
                patch("mini_center.launch.server") as server, patch("builtins.print"):
            main()
            server.assert_not_called()
