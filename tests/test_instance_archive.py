from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from init_instance import initialize
from cognitive_os.instance_archive import build, checked, inventory, rollback, VAULT
from cognitive_os.knowledge import knowledge
from cognitive_os.queue import JobQueue
from cognitive_os.vault_cli import opened


class Archive(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.live = self.base / 'instance'
        self.config = initialize(self.live)
        self.package = self.base / 'snapshot'
        self.dest = self.base / 'restored'
        self.file = self.live / 'projects' / '成果.txt'
        self.file.write_bytes(b'v1')
        JobQueue(self.config)
        knowledge(self.config, 'source', dict(origin='fixture', original='sample'))
        knowledge(self.config, 'review', dict(entry='x', expected_revision=0, source=1,
            claim='claim', evidence='sample', scope='test', value_premise='test',
            kind='fact', status='verified'))
        with opened(self.config) as v:
            v.ingest('one', 'private', self.file)
            v.note('method', 'example', {'v': 1})
            v.withdraw('disabled')

    def legacy(self):
        with closing(sqlite3.connect(self.live / VAULT)) as db, db:
            db.execute('DROP TABLE history')
            db.execute('ALTER TABLE requests DROP COLUMN predecessor')
            db.execute('PRAGMA user_version=1')

    def test_roundtrip(self):
        before = inventory(self.live)
        h = build(self.live, self.package)
        self.assertEqual(build(self.package, self.dest, h), h)
        self.assertEqual(checked(self.dest, h), before)
        self.assertEqual(inventory(self.live), before)
        config = self.dest / 'data/instance.toml'
        self.assertEqual(knowledge(config, 'history', {'entry':'x'})[0]['revision'], 1)
        with opened(config) as v:
            self.assertEqual(v.history()['notes'], 1)
            self.assertEqual(v.history()['withdrawn'], 1)
            v.verify('one')

    def test_upgrade_and_rollback(self):
        self.legacy()
        h = build(self.live, self.package)
        new = build(self.package, self.dest, h, True)
        self.assertNotEqual(h, new)
        checked(self.dest, new)
        current = self.dest / 'data'
        (current / 'projects/new').write_bytes(b'after')
        with opened(current / 'instance.toml') as v:
            v.note('correction', 'extra', {'v': 2})
        rescue, old = self.base/'save', self.base/'old'
        pair = rollback(current, self.package, h, rescue, old)
        self.assertEqual(checked(rescue, pair['rescue']), inventory(current))
        self.assertEqual(checked(old, h), inventory(self.live))

    def test_interrupted_migration(self):
        self.legacy()
        h = build(self.live, self.package)
        with patch('cognitive_os.vault_history.append', side_effect=OSError), self.assertRaises(OSError):
            build(self.package, self.dest, h, True)
        self.assertTrue((self.dest / 'INCOMPLETE').exists())
        self.assertEqual(checked(self.package, h), inventory(self.live))
        self.assertEqual(inventory(self.dest / 'data'), inventory(self.live))

    def test_drift(self):
        from cognitive_os.instance_archive import copy_tree
        def drift(*args):
            copy_tree(*args)
            self.file.write_bytes(b'v2')
        with patch('cognitive_os.instance_archive.copy_tree', drift), self.assertRaises(ValueError):
            build(self.live, self.dest)
        self.assertTrue((self.dest / 'INCOMPLETE').exists())

    def test_wrong_anchor_and_damage(self):
        h = build(self.live, self.package)
        with self.assertRaises(ValueError):
            build(self.package, self.dest, '0'*64)
        (self.package / 'data/projects/成果.txt').write_bytes(b'v2')
        with self.assertRaises(ValueError):
            build(self.package, self.dest, h)
        self.assertFalse(self.dest.exists())

    def test_overlap_and_journal(self):
        with self.assertRaises(ValueError):
            build(self.live, self.live/'child')
        (self.live / (VAULT+'-wal')).touch()
        with self.assertRaises(ValueError):
            build(self.live, self.dest)

    def test_no_overwrite(self):
        self.dest.mkdir()
        with self.assertRaises(FileExistsError):
            build(self.live, self.dest)

    def test_damaged_upgrade_quarantine(self):
        h = build(self.live, self.package)
        (self.live / VAULT).write_bytes(b'broken')
        (self.live / (VAULT+'-wal')).write_bytes(b'pending')
        self.file.write_bytes(b'new after upgrade')
        saved = self.base/'quarantine'
        result = rollback(self.live, self.package, h, saved, self.dest, damaged=True)
        self.assertTrue(result['quarantined'])
        self.assertEqual(inventory(saved/'unverified', quarantine=True),
                         inventory(self.live, quarantine=True))
        with self.assertRaises(ValueError):
            checked(saved, result['rescue'])
        self.assertEqual(checked(self.dest, h), checked(self.package, h))

    def test_rescue_failure_prevents_rollback(self):
        h = build(self.live, self.package)
        with patch('cognitive_os.instance_archive.copy_tree', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                rollback(self.live, self.package, h, self.base/'save', self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(checked(self.package, h), inventory(self.live))

    def test_registration_and_owner(self):
        (self.live/'owner.toml').write_text('subject="owner"\ngoal="goal"\nhubs=[]\nexecutors=[]\n')
        h = build(self.live, self.package)
        self.assertIn('owner.toml', checked(self.package, h))
        self.config.write_text('schema_version=1\n[collections.c]\npath=".cognitive-os"\n')
        with self.assertRaises(ValueError):
            build(self.live, self.dest)
