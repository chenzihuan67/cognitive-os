import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

from cognitive_os.vault_cli import opened
from cognitive_os.vault_candidate import inspect


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.instance = self.root / 'instance' / 'instance.toml'
        self.instance.parent.mkdir()
        self.instance.write_text('schema_version = 1\n', encoding='utf-8')
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / '資料.txt').write_bytes(b'synthetic')

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, flag=True, instance=None):
        return subprocess.run([sys.executable, '-m', 'cognitive_os.vault_cli',
                               str(instance or self.instance),
                               *(['--research-copy'] if flag else []),
                               *map(str, args)], capture_output=True, text=True, timeout=10)

    def ok(self, *args):
        p = self.cli(*args)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_end_to_end(self):
        r = self.ok('ingest', 'test', self.source)
        self.assertEqual(r['copied_objects'], 1)
        self.assertFalse(r['backup_verified'])
        self.assertEqual(self.ok('ingest', 'test', self.source)['copied_objects'], 0)
        self.assertEqual(self.ok('search', '資料.txt')['matches'], [['test:1', 'test', '資料.txt']])
        self.assertEqual(self.ok('verify', 'test')['manifest_sha256'], r['manifest_sha256'])
        dst = self.root / 'backup'
        backup = self.ok('backup', dst)
        self.assertFalse(backup['independent_medium_verified'])
        self.assertEqual(inspect(dst, backup['manifest_sha256'])['batches'][0]['batch'], 'test')
        self.assertEqual(self.ok('status')['requests'], {'published': 1})
        self.assertEqual((self.source / '資料.txt').read_bytes(), b'synthetic')

    def test_explicit_copy_confirmation(self):
        self.assertNotEqual(self.cli('status', flag=False).returncode, 0)
        self.assertFalse((self.instance.parent / '.cognitive-os').exists())

    def test_bad_instance(self):
        self.instance.write_text('schema_version = 99\n')
        self.assertNotEqual(self.cli('status').returncode, 0)
        self.assertFalse((self.instance.parent / '.cognitive-os').exists())

    def test_registered_path_overlap(self):
        self.instance.write_text('schema_version = 1\n[collections.bad]\npath=".cognitive-os/vault-candidate"\n')
        self.assertNotEqual(self.cli('status').returncode, 0)
        self.assertFalse((self.instance.parent / '.cognitive-os').exists())

    def test_backup_inside_instance(self):
        self.ok('ingest', 'test', self.source)
        dst = self.instance.parent / 'backup'
        self.assertNotEqual(self.cli('backup', dst).returncode, 0)
        self.assertFalse(dst.exists())

    def test_cross_process_lock(self):
        with opened(self.instance):
            blocked = self.cli('status')
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn('locked', blocked.stderr.lower())
        self.assertEqual(self.ok('status')['state'], 'candidate-only')

    def test_old_database_unchanged(self):
        state = self.instance.parent / '.cognitive-os'
        state.mkdir()
        db = state / 'jobs.sqlite3'
        with closing(sqlite3.connect(db)) as c, c:
            c.execute('CREATE TABLE sample(id INTEGER)')
            c.execute('INSERT INTO sample VALUES(1)')
        before = db.read_bytes()
        self.ok('ingest', 'test', self.source)
        self.ok('backup', self.root / 'backup')
        self.assertEqual(db.read_bytes(), before)

    def test_history_and_predecessor(self):
        self.ok('ingest', 'first', self.source)
        (self.source/'資料.txt').write_bytes(b'changed synthetic')
        self.ok('ingest', 'second', self.source, '--previous', 'first')
        result=self.ok('history')
        self.assertEqual(result['state'],'candidate-history')
        self.assertEqual(result['batches'],2)
        self.assertEqual(result['head'][0],3)
        self.assertNotEqual(self.cli('ingest','second',self.source).returncode,0)

    def test_redirected_instance(self):
        p = self.root / 'alias.toml'
        try:
            p.symlink_to(self.instance)
        except OSError:
            self.skipTest('symlink not available')
        self.assertNotEqual(self.cli('status', instance=p).returncode, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
