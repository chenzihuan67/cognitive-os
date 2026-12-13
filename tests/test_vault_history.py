import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from cognitive_os.vault_candidate import Vault,inspect,restore,raw,hashfile
from cognitive_os import vault_history as hist


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.src=self.root/'data'
        self.src.write_bytes(b'v1')
        self.v=Vault(self.root/'vault')
    def tearDown(self):
        self.v.close()
        self.tmp.cleanup()
    def first(self):
        self.v.ingest('a','private',self.src)
    def test_lineage_and_old_bytes(self):
        self.first()
        m1,h1=self.v.manifest('a')
        self.src.write_bytes(b'v2')
        self.v.ingest('b','private',self.src,previous='a')
        self.assertEqual(self.v.verify('a'),h1)
        self.assertEqual(self.v.c.execute("SELECT predecessor FROM requests WHERE id='b'").fetchone(),('a',))
        self.assertEqual(self.v.ingest('b','private',self.src,previous='a'),0)
        with self.assertRaises(ValueError):self.v.ingest('b','private',self.src)
        self.assertEqual(self.v.history()['batches'],2)
    def test_lineage_rejects_invalid(self):
        self.first()
        for scope,prev in [('other','a'),('private','missing'),('private','x')]:
            with self.assertRaises(ValueError):self.v.ingest('x',scope,self.src,previous=prev)
        self.v.withdraw('a')
        with self.assertRaises(ValueError):self.v.ingest('x','private',self.src,previous='a')
        self.assertEqual(self.v.history()['batches'],1)
    def test_pending_predecessor_withdrawn(self):
        self.first()
        self.src.write_bytes(b'v2')
        self.v.ingest('b','private',self.src,stop=1,previous='a')
        self.v.withdraw('a')
        with self.assertRaises(ValueError):self.v.ingest('b','private',self.src,previous='a')
        self.assertEqual(self.v.history()['batches'],1)
    def test_note_versions(self):
        self.assertEqual(self.v.note('method','m',{'v':1},0),1)
        with self.assertRaises(ValueError):self.v.note('method','m',{'v':2},0)
        self.assertEqual(self.v.note('method','m',{'v':2},1),2)
        self.assertEqual(self.v.history()['notes'],2)
    def test_note_rollback(self):
        with patch('cognitive_os.vault_history.append',side_effect=OSError('injected')):
            with self.assertRaises(OSError):self.v.note('method','m',1)
        self.assertEqual(self.v.history()['notes'],0)
    def test_publish_rollback(self):
        with patch('cognitive_os.vault_history.append',side_effect=OSError('injected')):
            with self.assertRaises(OSError):self.first()
        self.assertEqual(self.v.history()['batches'],0)
        self.assertEqual(self.v.search('private','.'),[])
        self.first()
        self.assertEqual(self.v.history()['batches'],1)
    def test_withdraw_idempotent(self):
        self.first()
        self.v.withdraw('a')
        h=self.v.history()
        self.v.withdraw('a')
        self.assertEqual(self.v.history(),h)
        with self.assertRaises(ValueError):self.v.verify('a')
    def test_history_mutation_detected(self):
        self.first()
        with self.v.c:self.v.c.execute("UPDATE history SET hash=? WHERE seq=2",('0'*64,))
        with self.assertRaises(ValueError):self.v.history()
        with self.assertRaises(ValueError):self.v.backup(self.root/'backup')
        self.assertFalse((self.root/'backup').exists())
    def test_projection_mutation_detected(self):
        self.v.note('grant','p',False)
        with self.v.c:self.v.c.execute("UPDATE notes SET body='true'")
        with self.assertRaises(ValueError):self.v.history()
    def test_manifest_plan_mismatch(self):
        self.first()
        with self.v.c:self.v.c.execute("UPDATE requests SET plan='[]' WHERE id='a'")
        with self.assertRaisesRegex(ValueError,'plan mismatch'):self.v.verify('a')
    def test_readonly_preview(self):
        self.first()
        dst=self.root/'backup'
        anchor=self.v.backup(dst)
        self.v.note('method','m',{'version':1})
        self.v.withdraw('a')
        with closing(sqlite3.connect(dst/'state.db')) as c:
            before=hashfile(dst/'state.db')
            n,_=hist.head(c)
            rows=self.v.c.execute('SELECT * FROM history WHERE seq>? ORDER BY seq',(n,)).fetchall()
            result=hist.preview(c,rows,hist.head(self.v.c))
            self.assertEqual(result['state']['withdrawn'],{'a':True})
            self.assertEqual(result['state']['notes']['method:m:1'],{'version':1})
            self.assertEqual(result['mode'],'isolated-review-only')
            for incomplete in ([],rows[:-1],rows[1:]):
                with self.assertRaises(ValueError):hist.preview(c,incomplete,hist.head(self.v.c))
            with self.assertRaises(ValueError):hist.preview(c,rows,None)
            self.assertEqual(before,hashfile(dst/'state.db'))
        self.assertEqual(inspect(dst,anchor)['mode'],'isolated-review-only')
    def test_backup_history_head(self):
        self.first()
        dst=self.root/'backup'
        anchor=self.v.backup(dst)
        m=inspect(dst,anchor)
        m['history']=[0,'0'*64]
        (dst/'manifest.json').write_bytes(raw(m))
        with self.assertRaisesRegex(ValueError,'history head mismatch'):
            inspect(dst,hashfile(dst/'manifest.json'))
    def test_v1_migration(self):
        self.first()
        self.v.note('method','m',{'old':True})
        self.v.withdraw('unrelated')
        self.v.close()
        with closing(sqlite3.connect(self.root/'vault/vault.db')) as c,c:
            c.execute('DROP TABLE history')
            c.execute('ALTER TABLE requests DROP COLUMN predecessor')
            c.execute('PRAGMA user_version=1')
        self.v=Vault(self.root/'vault')
        self.assertEqual(self.v.c.execute('PRAGMA user_version').fetchone(),(2,))
        self.assertEqual(self.v.history()['head'][0],1)
        self.assertEqual(self.v.history()['batches'],1)
        self.assertEqual(self.v.history()['notes'],1)
        self.assertEqual(self.v.history()['withdrawn'],1)
        self.v.verify('a')
    def test_restore_redirect(self):
        self.first()
        dst=self.root/'backup'
        anchor=self.v.backup(dst)
        actual=self.root/'actual'
        actual.mkdir()
        alias=self.root/'alias'
        try:alias.symlink_to(actual,target_is_directory=True)
        except OSError:self.skipTest('symlink unavailable')
        with self.assertRaises(ValueError):restore(dst,alias/'new',anchor,[])
        self.assertFalse((actual/'new').exists())

    def test_corrupt_history_reopen(self):
        self.first()
        with self.v.c:self.v.c.execute("UPDATE history SET hash=? WHERE seq=2",('0'*64,))
        self.v.close()
        with self.assertRaisesRegex(ValueError,'broken management history'):
            Vault(self.root/'vault')

    def test_bad_v1_migration_does_not_advance(self):
        self.first()
        self.v.close()
        with closing(sqlite3.connect(self.root/'vault/vault.db')) as c,c:
            c.execute('DROP TABLE history')
            c.execute('ALTER TABLE requests DROP COLUMN predecessor')
            c.execute('PRAGMA user_version=1')
            c.execute("UPDATE requests SET plan='[]'")
        with self.assertRaisesRegex(ValueError,'manifest plan mismatch'):
            Vault(self.root/'vault')
        with closing(sqlite3.connect(self.root/'vault/vault.db')) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone(),(1,))
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='history'").fetchone())

    def test_snapshot_plan_mismatch(self):
        self.first()
        dst=self.root/'backup'
        h=self.v.backup(dst)
        m=inspect(dst,h)
        with closing(sqlite3.connect(dst/'state.db')) as c,c:
            c.execute("UPDATE requests SET plan='[]'")
        m['files']['state.db']=hashfile(dst/'state.db')
        (dst/'manifest.json').write_bytes(raw(m))
        with self.assertRaisesRegex(ValueError,'snapshot plan mismatch'):
            inspect(dst,hashfile(dst/'manifest.json'))

    def test_legacy_package_readable(self):
        self.first()
        dst=self.root/'backup'
        h=self.v.backup(dst)
        m=inspect(dst,h)
        with closing(sqlite3.connect(dst/'state.db')) as c,c:
            c.execute('DROP TABLE history')
            c.execute('ALTER TABLE requests DROP COLUMN predecessor')
            c.execute('PRAGMA user_version=1')
        del m['history']
        m['files']['state.db']=hashfile(dst/'state.db')
        (dst/'manifest.json').write_bytes(raw(m))
        h=hashfile(dst/'manifest.json')
        self.assertEqual(inspect(dst,h),m)
        self.assertEqual(restore(dst,self.root/'restored',h,[]),m)

    def test_latest_restriction_missing_or_invalid(self):
        self.first()
        self.v.withdraw('unrelated')
        dst=self.root/'backup'
        h=self.v.backup(dst)
        for latest in ([], 'unrelated', [None]):
            with self.assertRaises(ValueError):
                restore(dst,self.root/'restored',h,latest)
            self.assertFalse((self.root/'restored').exists())
