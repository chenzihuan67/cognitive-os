import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import closing
from zipfile import ZipFile
from cognitive_os.ship_update import ReleaseStore,canonical
from cognitive_os.signed_feed import SignedFeed,REQUEST_URL,ASSET_ROOT,allowed

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey=None

@unittest.skipIf(Ed25519PrivateKey is None,"remote signing dependency unavailable")
class SignedFeedTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name)/"instance";root.mkdir()
        config=root/"instance.toml";config.write_text("schema_version = 1\n")
        self.store=ReleaseStore(config)
        self.key=Ed25519PrivateKey.generate()
        self.store.trust(self.key.public_key().public_bytes_raw(),True)
        self.commit="1"*40
        self.base=ASSET_ROOT+"ship-signed-"+self.commit+"/"
        archive=io.BytesIO()
        with ZipFile(archive,"w") as z:
            z.writestr("cognitive_os/ship.py","pass\n")
        self.archive=archive.getvalue()
        self.manifest=dict(repository="chenzihuan67/cognitive-os",commit=self.commit,tree="2"*40,
                           sha256=hashlib.sha256(self.archive).hexdigest(),size=len(self.archive),state_contract="ship-v1")
        self.data={REQUEST_URL:canonical(dict(schema="cognitive-os-ship-request:1",commit=self.commit)),
                   self.base+"release.json":canonical(self.manifest),
                   self.base+"release.sig":self.key.sign(canonical(self.manifest)),
                   self.base+"release.zip":self.archive}
        self.calls=[]
        self.now=100
        self.feed=SignedFeed(self.get,clock=lambda:self.now)

    def get(self,url,limit):
        self.calls.append(url)
        data=self.data[url]
        if len(data)>limit:raise ValueError("limit")
        return data

    def download(self):
        before=self.store.status()
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(self.store.status(),before)
        self.assertFalse(self.store.slot(self.commit).exists())
        self.now+=59
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(self.store.status(),before)
        self.now+=1

    def request(self,commit):
        self.data[REQUEST_URL]=canonical(dict(schema="cognitive-os-ship-request:1",commit=commit))

    def test_stages_only_verified_release(self):
        self.download()
        self.assertEqual(len(self.calls),4)
        self.assertTrue(self.feed.poll(self.store))
        self.assertEqual(self.store.status()["pending"],self.commit)
        self.assertIsNone(self.store.status()["active"])
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(self.calls,[REQUEST_URL,self.base+"release.json",self.base+"release.sig",
                                     self.base+"release.zip",REQUEST_URL])

    def test_bad_signature_bounded_retry_never_selects(self):
        self.data[self.base+"release.sig"]=b"0"*64
        self.assertFalse(self.feed.poll(self.store))
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(len(self.calls),4)
        self.assertIsNone(self.store.status()["pending"])
        self.now+=60
        self.data[self.base+"release.sig"]=self.key.sign(canonical(self.manifest))
        self.download()
        self.assertTrue(self.feed.poll(self.store))

    def test_disabled_automatic_no_network(self):
        self.store.trust(self.key.public_key().public_bytes_raw(),False)
        self.assertFalse(self.feed.poll(self.store));self.assertEqual(self.calls,[])

    def test_mismatch_no_archive_download(self):
        self.manifest["commit"]="3"*40
        self.data[self.base+"release.json"]=canonical(self.manifest)
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(len(self.calls),2)

    def test_only_idle_guard_prevents_overwriting_pending(self):
        self.download()
        self.assertTrue(self.feed.poll(self.store))
        with self.assertRaises(ValueError):
            self.store.stage(self.manifest,self.key.sign(canonical(self.manifest)),self.archive,only_if_idle=True)
        self.assertEqual(self.store.status()["pending"],self.commit)

    def test_withdrawal_while_downloading_and_later_authorization(self):
        def withdraw(url,limit):
            data=self.get(url,limit)
            if url==self.base+"release.zip":self.request(None)
            return data
        with patch.object(self.feed,"getter",withdraw):
            self.download()
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(self.store.status()["releases"],[])
        self.assertFalse(self.store.slot(self.commit).exists())
        self.request(self.commit)
        self.now+=60
        self.download()
        self.assertEqual(self.calls.count(self.base+"release.zip"),2)
        self.assertTrue(self.feed.poll(self.store))

    def test_superseded_request_uses_only_new_candidate_after_recheck(self):
        newer="4"*40
        path=ASSET_ROOT+"ship-signed-"+newer+"/"
        manifest=dict(self.manifest,commit=newer)
        self.data[path+"release.json"]=canonical(manifest)
        self.data[path+"release.sig"]=self.key.sign(canonical(manifest))
        self.data[path+"release.zip"]=self.archive
        self.download()
        self.request(newer)
        self.download()
        self.assertFalse(self.store.slot(newer).exists())
        self.assertTrue(self.feed.poll(self.store))
        self.assertEqual(self.store.status()["pending"],newer)
        self.assertFalse(self.store.slot(self.commit).exists())
        self.assertEqual(self.calls.count(self.base+"release.zip"),1)
        self.assertEqual(self.calls.count(path+"release.zip"),1)

    def test_failed_recheck_or_restart_never_implies_approval(self):
        good=self.data[REQUEST_URL]
        for broken in (b"not json",canonical({"schema":"unknown","commit":self.commit}),None):
            self.download()
            self.data[REQUEST_URL]=broken
            if broken is None:del self.data[REQUEST_URL]
            self.assertFalse(self.feed.poll(self.store))
            self.assertIsNone(self.store.status()["pending"])
            self.data[REQUEST_URL]=good
            self.now+=60
        self.download()
        self.feed=SignedFeed(self.get,clock=lambda:self.now)
        self.download()
        self.assertTrue(self.feed.poll(self.store))

    def test_local_opt_out_clears_download_even_between_checks(self):
        self.assertFalse(self.feed.poll(self.store))
        self.store.trust(self.key.public_key().public_bytes_raw(),False)
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(len(self.calls),4)
        self.store.trust(self.key.public_key().public_bytes_raw(),True)
        self.now+=60
        self.download()
        self.assertTrue(self.feed.poll(self.store))

    def test_disable_while_confirming_does_not_stage(self):
        self.download()
        def disable(url,limit):
            self.assertEqual(url,REQUEST_URL)
            self.store.trust(self.key.public_key().public_bytes_raw(),False)
            return self.get(url,limit)
        with patch.object(self.feed,"getter",disable),patch.object(self.store,"stage",side_effect=AssertionError):
            self.assertFalse(self.feed.poll(self.store))
        self.assertFalse(self.store.slot(self.commit).exists())

    def test_selection_rechecked_in_staging_transaction(self):
        self.download()
        stage=self.store.stage
        def change(*args,**kwargs):
            with closing(self.store.db()) as db,db:
                db.execute("UPDATE selection SET active=?,previous=?",("7"*40,"8"*40))
            return stage(*args,**kwargs)
        with patch.object(self.store,"stage",change):
            self.assertFalse(self.feed.poll(self.store))
        state=self.store.status()
        self.assertEqual((state["active"],state["previous"]),("7"*40,"8"*40))
        self.assertIsNone(state["pending"])
        self.assertFalse(self.store.slot(self.commit).exists())

    def test_unavailable_verifier_never_passes_a_download_forward(self):
        for phase in ("download", "confirmation"):
            with self.subTest(phase=phase):
                if phase=="confirmation":self.download()
                with patch("cognitive_os.ship_update.verified_manifest",side_effect=ImportError):
                    self.assertFalse(self.feed.poll(self.store))
                self.assertIsNone(self.store.status()["pending"])
                self.assertFalse(self.store.slot(self.commit).exists())
                self.now+=60
        self.download()
        self.assertTrue(self.feed.poll(self.store))

    def test_manual_pending_during_download_wins(self):
        manual=dict(self.manifest,commit="9"*40)
        def stage_manual(url,limit):
            if url.endswith(".zip"):
                self.store.stage(manual,self.key.sign(canonical(manual)),self.archive)
            return self.get(url,limit)
        with patch.object(self.feed,"getter",stage_manual):
            self.assertFalse(self.feed.poll(self.store))
        self.now+=60
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(self.store.status()["pending"],manual["commit"])
        self.assertFalse(self.store.slot(self.commit).exists())
        self.assertEqual(len(self.calls),4)

    def test_fixed_transport_allowlist(self):
        self.assertTrue(allowed(REQUEST_URL))
        self.assertTrue(allowed("https://release-assets.githubusercontent.com/fixture"))
        for url in ("http://github.com/a","https://github.com.evil.invalid/a","https://github.com:444/a","https://u@github.com/a"):
            self.assertFalse(allowed(url))
