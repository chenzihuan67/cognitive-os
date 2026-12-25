import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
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

    def test_stages_only_verified_release(self):
        self.assertTrue(self.feed.poll(self.store))
        self.assertEqual(self.store.status()["pending"],self.commit)
        self.assertIsNone(self.store.status()["active"])
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(len(self.calls),4)

    def test_bad_signature_bounded_retry_never_selects(self):
        self.data[self.base+"release.sig"]=b"0"*64
        self.assertFalse(self.feed.poll(self.store))
        self.assertFalse(self.feed.poll(self.store))
        self.assertEqual(len(self.calls),4)
        self.assertIsNone(self.store.status()["pending"])
        self.now+=60
        self.data[self.base+"release.sig"]=self.key.sign(canonical(self.manifest))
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
        self.assertTrue(self.feed.poll(self.store))
        with self.assertRaises(ValueError):
            self.store.stage(self.manifest,self.key.sign(canonical(self.manifest)),self.archive,only_if_idle=True)
        self.assertEqual(self.store.status()["pending"],self.commit)

    def test_fixed_transport_allowlist(self):
        self.assertTrue(allowed(REQUEST_URL))
        self.assertTrue(allowed("https://release-assets.githubusercontent.com/fixture"))
        for url in ("http://github.com/a","https://github.com.evil.invalid/a","https://github.com:444/a","https://u@github.com/a"):
            self.assertFalse(allowed(url))
