import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile

from cognitive_os.studio import Studio
from cognitive_os.studio_server import _local_dispatch
from init_instance import initialize
from mini_center import attach
from mini_center.templates import bundle
from mini_center.snapshots import validate


class Archives(unittest.TestCase):
    def test_contract(self):
        for target, prefix, ext, css, old in (
            ("wechat", "wx", "wxml", "wxss", "e7673ab209a48c81e893d43a8372f30defd9c157ed3cfb4a8bb66d1ce3426526"),
            ("douyin", "tt", "ttml", "ttss", "5c67a2cd060f89962a2e75d371499c9ae4e78120b982897daf0ec3562ad608aa"),
        ):
            self.assertEqual(sha256(bundle(target)).hexdigest(), old)
            for template in ("booking", "catalog"):
                for color, ink in (("jade", "#163332"), ("blue", "#214b96")):
                    data = bundle(target, template, color)
                    validate(data, target, template, color)
                    with ZipFile(io.BytesIO(data)) as z:
                        page, = json.loads(z.read("app.json"))["pages"]
                        self.assertEqual(page, "pages/home/index")
                        text = z.read(page+"."+ext).decode()
                        self.assertIn(ink, z.read(page+"."+css).decode())
                        self.assertEqual(len(z.namelist()), 7)
                        if template == "catalog":
                            self.assertIn(prefix+":for=", text)
                            self.assertIn(prefix+":key=", text)
                            self.assertNotIn("LOOP", text)
                        else:
                            self.assertIn("reserve", text)

    def test_reject_other_archive(self):
        data = bundle("wechat", "catalog", "blue")
        bad = [bundle("douyin","catalog","blue"), bundle("wechat","catalog","jade"),
               bundle("wechat","booking","blue"), data[:-4]]
        with ZipFile(io.BytesIO(data)) as archive:
            entries = [(p, archive.read(p)) for p in archive.namelist()]
        for rows in [entries[:-1], entries + entries[:1], entries + [("extra", b"")],
                     entries[:-1]+[(entries[-1][0], b"{}")]]:
            buf = io.BytesIO()
            with warnings.catch_warnings(), ZipFile(buf, "w") as out:
                warnings.simplefilter("ignore", UserWarning)
                for name, content in rows:
                    out.writestr(name, content)
            bad.append(buf.getvalue())
        for item in bad:
            with self.assertRaises(ValueError):
                validate(item, "wechat", "catalog", "blue")


class Versions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = initialize(Path(tmp.name)/"test")
        self.app = Studio(self.config)
        self.desk = attach(self.app, self.config)
        self.other = attach(Studio(self.config), self.config)
        self.p = self.app.project("同名")
        self.q = self.app.project("同名")
        for target in ("wechat", "douyin"):
            self.desk.packs.change("install", target)
        self.desk.save(self.p, 0, "catalog", "blue")

    def offer(self, project, expected):
        self.desk.allow(project, "wechat", 120, expected=expected)
        return next(o for o in _local_dispatch(self.app, "snapshot", {})["mini_offers"]
                    if o["project"] == project)

    def test_rollback(self):
        first = self.offer(self.p, 1)
        untouched = self.offer(self.q, 0)
        self.other.save(self.p, 1, "booking", "jade")
        self.assertEqual(self.other.restore(self.p, 2, 1), (3, "catalog", "blue"))
        with self.assertRaises(ValueError):
            self.desk.export(first)
        self.desk.export(untouched)
        with self.assertRaises(ValueError):
            self.desk.allow(self.p, "wechat", 60, expected=1)
        now = self.offer(self.p, 3)
        self.assertEqual(self.other.version(self.p), (3, "catalog", "blue"))
        self.assertFalse(self.other.offers(self.app.snapshot()["projects"]))
        for key, value in (("color","jade"),("template","booking"),("revision","1")):
            with self.assertRaises(ValueError):
                self.desk.export(dict(now, **{key:value}))
        self.assertEqual(base64.b64decode(self.desk.export(now)["data"]), bundle("wechat","catalog","blue"))

    def test_concurrent_save(self):
        def write(desk):
            try:
                return desk.save(self.p, 1, "booking", "blue")[0]
            except ValueError:
                return 0
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(write, (self.desk, self.other))), [0, 2])

    def test_damage_is_local(self):
        bad = self.offer(self.p, 1)
        ok = self.offer(self.q, 0)
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_versions SET color='jade' WHERE project=?", (self.p,))
        with self.assertRaises(ValueError):
            self.desk.export(bad)
        self.desk.export(ok)

    def test_damaged_history(self):
        self.other.save(self.p, 1, "booking", "blue")
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_versions SET seal='' WHERE revision=1")
        with self.assertRaises(ValueError):
            self.desk.restore(self.p, 2, 1)
        self.assertEqual(self.desk.version(self.p), (2, "booking", "blue"))

    def test_ends_at_delivery(self):
        offer = self.offer(self.p, 1)
        with patch("mini_center.time.monotonic", side_effect=[0, float("inf")]):
            with self.assertRaises(ValueError):
                self.desk.export(offer)

    def test_closed_and_browser(self):
        for action in ("save", "restore", "allow"):
            with self.assertRaises(KeyError):
                _local_dispatch(self.app, action, {})
        self.app.close_project(self.p)
        with self.assertRaises(ValueError):
            self.desk.save(self.p, 1, "booking", "blue")

    def test_history_and_prior_grants(self):
        self.other.save(self.p, 1, "booking", "jade")
        self.other.restore(self.p, 2, 1)
        self.assertEqual(self.desk.history(self.p), [(3,"catalog","blue"), (2,"booking","jade"),
                                                    (1,"catalog","blue")])
        self.assertFalse(self.desk.history(self.q))
        with self.assertRaises(ValueError):
            self.desk.allow(self.p, "douyin", 60)
        self.assertFalse(_local_dispatch(self.app, "snapshot", {})["mini_offers"])

    def test_preview_matches_delivery_without_authorizing(self):
        preview = self.desk.preview(self.p, 1, "catalog", "jade")
        self.assertEqual(preview["current"][0], 1)
        self.assertEqual(self.other.version(self.p)[0], 1)
        self.assertFalse(_local_dispatch(self.app, "snapshot", {})["mini_offers"])
        self.other.save(self.p, 1, "catalog", "jade")
        self.desk.allow(self.p, "wechat", 60, expected=2)
        self.desk.allow(self.p, "douyin", 60, expected=2)
        undo = self.other.preview(self.p, 2, revision=1)
        offers = _local_dispatch(self.app, "snapshot", {})["mini_offers"]
        self.assertEqual(len(offers), 2)
        for offer in offers:
            target = offer["target"]
            result = preview["targets"][target]
            css = "wxss" if target == "wechat" else "ttss"
            self.assertEqual(result["changed"], ["pages/home/index."+css])
            self.assertEqual(undo["targets"][target]["after"], result["before"])
            self.assertEqual(self.desk.export(offer)["sha256"], result["after"])

    def test_preview_cannot_apply_stale_selection(self):
        view = self.desk.preview(self.p, 1, "booking", "blue")
        self.assertEqual(view["targets"]["wechat"]["changed"],
                         ["app.json", "pages/home/index.js", "pages/home/index.wxml"])
        self.other.save(self.p, 1, "booking", "jade")
        with self.assertRaises(ValueError):
            self.desk.save(self.p, view["current"][0], "booking", "blue")
        with self.assertRaises(ValueError):
            self.desk.preview(self.p, 1, "booking", "blue")
        with self.assertRaises(KeyError):
            _local_dispatch(self.app, "preview-restore", {})

    def test_digest_bound_to_grant(self):
        offer = self.offer(self.p, 1)
        with self.assertRaises(ValueError):
            self.desk.export(dict(offer, sha256="0"*64))
        result = self.desk.export(offer)
        self.assertEqual(offer["sha256"], sha256(base64.b64decode(result["data"])).hexdigest())

    def test_explicit_recovery_from_intact_version(self):
        self.desk.save(self.p, 1, "booking", "jade")
        old = self.offer(self.p, 2)
        with self.assertRaises(ValueError):
            self.other.recover(self.p, 2, 1)
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_versions SET template='damaged' WHERE revision=2")
        with self.assertRaises(ValueError):
            self.other.restore(self.p, 2, 1)
        with self.assertRaises(ValueError):
            self.other.recover(self.p, 3, 1)
        self.assertEqual(self.other.recover(self.p, 2, 1), (3, "catalog", "blue"))
        with self.assertRaises(ValueError):
            self.desk.export(old)
        with self.desk.packs.transaction() as db:
            self.assertEqual(db.execute("SELECT template FROM mini_versions WHERE revision=2").fetchone(),
                             ("damaged",))
        self.assertFalse(self.desk.offers(self.app.snapshot()["projects"]))
        self.assertEqual(self.desk.history(self.p)[1], (2, None, None))
        self.desk.export(self.offer(self.p, 3))

    def test_no_recovery_with_conflicting_head_or_bad_source(self):
        self.desk.save(self.p, 1, "booking", "jade")
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_versions SET color='invalid' WHERE revision=2")
            db.execute("UPDATE mini_heads SET revision=1")
        with self.assertRaises(ValueError):
            self.other.recover(self.p, 2, 1)
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_heads SET revision=2")
            db.execute("UPDATE mini_versions SET template='broken' WHERE revision=1")
        with self.assertRaises(ValueError):
            self.other.recover(self.p, 2, 1)
        with self.desk.packs.transaction() as db:
            self.assertEqual(db.execute("SELECT MAX(revision) FROM mini_versions").fetchone(), (2,))
