"""Signed release input, real disposable Ship launch and rollback evidence."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event,Thread
import time
import unittest
from zipfile import ZipFile,ZIP_DEFLATED

from cognitive_os.ship import instance_config
from cognitive_os.ship_update import ReleaseStore,canonical,REPOSITORY,managed_launch

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:Ed25519PrivateKey=None


@unittest.skipIf(Ed25519PrivateKey is None,'optional requirements-remote.txt not installed')
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.config=instance_config(self.root/'instance')
        self.store=ReleaseStore(self.config);self.key=Ed25519PrivateKey.generate()
        self.store.trust(self.key.public_key().public_bytes_raw(),True)

    def signed(self,archive,commit):
        manifest=dict(repository=REPOSITORY,commit=commit,tree='8'*40,sha256=hashlib.sha256(archive).hexdigest(),
                      size=len(archive),state_contract='ship-v1')
        return manifest,self.key.sign(canonical(manifest)),archive

    def real_source(self):
        root=Path(__file__).resolve().parents[1];out=io.BytesIO()
        with ZipFile(out,'w',ZIP_DEFLATED) as z:
            for file in sorted([*root.glob('*.py'),*(root/'cognitive_os').rglob('*')]):
                if file.is_file() and file.suffix in ('.py','.html','.js','.css','.json'):
                    z.write(file,file.relative_to(root).as_posix())
        return out.getvalue()

    def test_actual_staged_probe_and_atomic_code_rollback(self):
        archive=self.real_source()
        _,sig,_=self.signed(archive,'1'*40)
        with self.assertRaises(ValueError):
            self.store.stage(self.signed(archive,'2'*40)[0],sig,archive)
        self.store.stage(*self.signed(archive,'1'*40))
        self.assertIsNone(self.store.status()['active'])
        self.store.activate('1'*40,automatic=True)
        self.assertEqual(self.store.status()['active'],'1'*40)
        self.store.stage(*self.signed(archive,'2'*40))
        self.store.activate('2'*40)
        self.assertEqual(self.store.status()['previous'],'1'*40)
        self.store.rollback()
        self.assertEqual(self.store.status()['active'],'1'*40)
        # Neither trial boot initialized any owner project or altered config.
        self.assertEqual(self.config.read_text(),'schema_version = 1\n')
        self.assertFalse((self.config.parent/'.cognitive-os'/'studio.sqlite3').exists())
        code=self.store.validate('1'*40)
        (code/'cognitive_os'/'ship.py').write_text('tampered',encoding='utf-8')
        with self.assertRaises(ValueError):self.store.validate('1'*40)

    def test_archive_traversal_and_failed_candidate(self):
        out=io.BytesIO()
        with ZipFile(out,'w') as z:
            z.writestr('cognitive_os/ship.py','raise SystemExit(1)')
            z.writestr('../escape.txt','no')
        with self.assertRaises(ValueError):self.store.stage(*self.signed(out.getvalue(),'3'*40))
        self.assertFalse((self.store.root/'escape.txt').exists())
        out=io.BytesIO()
        with ZipFile(out,'w') as z:z.writestr('cognitive_os/ship.py','raise SystemExit(1)')
        self.store.stage(*self.signed(out.getvalue(),'4'*40))
        with self.assertRaises(ValueError):self.store.activate('4'*40)
        self.assertIsNone(self.store.status()['active'])
        self.assertEqual(self.store.status()['releases'][0]['state'],'rejected')

    def test_actual_managed_child_graceful_restart_signal(self):
        proc=subprocess.Popen([sys.executable,'-m','cognitive_os.ship','--managed-child','--no-browser','--instance',str(self.config.parent)],stdin=subprocess.PIPE,
             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8')
        self.addCleanup(lambda:proc.kill() if proc.poll() is None else None)
        lines=[]
        def output():
            for line in proc.stdout:
                lines.append(line)
                if line.strip()=='SHIP_MANAGED_READY':
                    proc.stdin.write('UPDATE\n');proc.stdin.flush()
        reader=Thread(target=output);reader.start()
        try:
            self.assertEqual(proc.wait(timeout=30),75,lines)
            reader.join(timeout=5)
            self.assertTrue(any('SHIP_MANAGED_READY' in line for line in lines))
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            reader.join(timeout=5);proc.stdin.close();proc.stdout.close();proc.stderr.close()

    def test_automatic_signed_live_restart(self):
        stop=Event();out=[]
        def run():
            try:out.append(managed_launch(self.store,self.config.parent,Path(__file__).resolve().parents[1],
                                          stop_event=stop,no_browser=True))
            except Exception as e:out.append(e)
        t=Thread(target=run);t.start()
        def await_ready(commit):
            until=time.monotonic()+30
            while time.monotonic()<until:
                if self.store.status()['last_supervised_start']==dict(commit=commit,state='ready'):return
                if out:self.fail(str(out))
                time.sleep(.1)
            self.fail('Managed startup not confirmed')
        try:
            await_ready(None)
            self.store.stage(*self.signed(self.real_source(),'6'*40))
            await_ready('6'*40)
            self.assertEqual(self.store.status()['active'],'6'*40)
        finally:
            stop.set();t.join(timeout=30)
        self.assertFalse(t.is_alive())
        self.assertEqual(out,[0])
