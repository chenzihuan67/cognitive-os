"""Scoped, resumable transfers for the existing copy-only Vault.

Client identifiers never name a server path. Each durable offset covers whole
client-digested chunks. A crash after fsync but before SQLite commit leaves
only an unacknowledged suffix. Publication reuses the same batch and plan.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import stat
from threading import RLock, Thread
from uuid import uuid4

from .remote_access import TEST_SCOPE, fields, identifier, need
from .vault_candidate import key, plain, syncdir
from .vault_cli import opened

CHUNK = 4 << 20
MAX_FILE = 8 << 30
TEST_LIMIT = 128 << 20
DIGEST = re.compile('[0-9a-f]{64}')


def filename(name):
    need(isinstance(name, str) and 0 < len(name) <= 160 and name not in ('.', '..')
         and Path(name).name == name and PureWindowsPath(name).name == name
         and not PureWindowsPath(name).is_reserved() and name.rstrip(' .') == name
         and all(c.isprintable() and c not in ':*?"<>|\\/' for c in name))
    return name


def scope_for(role):
    need(role in ('test', 'personal'))
    return TEST_SCOPE if role == 'test' else 'private'


def display_name(vault, batch, name):
    if name == '.':
        manifest, _ = vault.manifest(batch)
        return PureWindowsPath(manifest['source']).name
    return name


def regular(path):
    s = plain(path).stat()
    need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1)
    return s


def visible(vault, scope, batch):
    need(vault.c.execute("""SELECT scope FROM requests WHERE id=? AND state='published'
        AND id NOT IN (SELECT id FROM withdrawn)""", (key(batch),)).fetchone() == (scope,))


def stamp(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink


@contextmanager
def download(instance, role, batch, occurrence, alive):
    """Check the exact occurrence and the same handle before sending headers."""
    scope = scope_for(role)
    with opened(instance) as vault:
        visible(vault, scope, batch)
        manifest, receipt = vault.manifest(batch)
        entries = [e for e in manifest['entries'] if e['kind'] == 'file'
                   and e['occurrence'] == occurrence]
        need(len(entries) == 1)
        entry = entries[0]
        name = PureWindowsPath(display_name(vault, batch, entry['path'])).name
        need(name and DIGEST.fullmatch(entry['sha']))
        path = vault.root / 'objects' / scope / entry['sha']
        original = regular(path)
        before = stamp(original)
        need(original.st_size == entry['size'])
    with path.open('rb') as source:
        # Keep path and handle clocks in their own domains (as file_stream.scan
        # does). Use volume/file ID for cross-view identity, then check both
        # complete stamps independently, including change time and link count.
        handle = os.fstat(source.fileno())
        need(os.path.samestat(original, handle) and handle.st_size == entry['size']
             and stat.S_ISREG(handle.st_mode) and handle.st_nlink == 1)
        opened_stamp = stamp(handle)
        digest = sha256()
        while block := source.read(1 << 20):
            digest.update(block)
            need(alive())
        need(digest.hexdigest() == entry['sha'] and stamp(regular(path)) == before)
        with opened(instance) as vault:
            visible(vault, scope, batch)
            need(vault.manifest(batch)[1] == receipt)
        source.seek(0)
        need(alive() and stamp(os.fstat(source.fileno())) == opened_stamp
             and stamp(regular(path)) == before)
        yield source, name, entry, opened_stamp


class VaultTransfers:
    def __init__(self, access):
        self.access = access
        self.root = access.path.parent / 'remote-vault-staging'
        self.root.mkdir(mode=0o700, exist_ok=True)
        plain(self.root)
        self.lock = RLock()
        self.worker = None
        self.pending_cleanup = set()
        with access.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS vault_transfers(
                id TEXT PRIMARY KEY, role TEXT NOT NULL, name TEXT NOT NULL,
                size INTEGER NOT NULL, chunks TEXT NOT NULL, received INTEGER NOT NULL,
                state TEXT NOT NULL, batch TEXT UNIQUE NOT NULL, sha TEXT, receipt TEXT)""")
            # The Ship instance lease excludes another running publisher.
            db.execute("UPDATE vault_transfers SET state='retry' WHERE state='verifying'")
            stale = db.execute("SELECT id,name FROM vault_transfers WHERE state='done'").fetchall()
        for ident, name in stale:
            if (self.root / identifier(ident)).exists():
                self.try_cleanup(ident, name)

    def try_cleanup(self, ident, name):
        try:
            self.cleanup(ident, name)
            self.pending_cleanup.discard(ident)
        except (OSError, ValueError):
            self.pending_cleanup.add(ident)

    def join(self):
        with self.lock:
            worker = self.worker
        if worker:
            worker.join()

    def cleanup(self, ident, name):
        directory = self.root / identifier(ident)
        if directory.exists():
            target = plain(directory) / filename(name)
            if target.exists():
                regular(target)
                target.unlink()
            directory.rmdir()
            syncdir(self.root)

    def row(self, role, ident):
        with self.access.db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM vault_transfers WHERE id=? AND role=?',
                             (identifier(ident), role)).fetchone()
        need(row is not None)
        return row

    @staticmethod
    def status(row):
        return {k: row[k] for k in ('id', 'name', 'size', 'received', 'state',
                                    'batch', 'sha', 'receipt')}

    def capacity(self, vault, role, size, reserve=True):
        with self.access.db() as db:
            pending = db.execute("""SELECT batch,size,received FROM vault_transfers
                WHERE role=? AND state!='done'""", (role,)).fetchall()
        if reserve:
            need(len(pending) < 4 and sum(r[1] for r in pending) + size <= 2 * MAX_FILE)
        if role == 'test':
            count, total = vault.c.execute("""SELECT count(*),coalesce(sum(size),0)
                FROM occurrences WHERE scope=? AND kind='file'""", (TEST_SCOPE,)).fetchone()
            for batch, length, _ in pending:
                if not vault.c.execute("SELECT 1 FROM requests WHERE id=? AND state='published'",
                                       (batch,)).fetchone():
                    count += 1
                    total += length
            need(count < 200 and total + size <= TEST_LIMIT, 'Test Vault quota')
        need(shutil.disk_usage(self.root).free >=
             2 * size + sum(2 * n - received for _, n, received in pending) + (64 << 20))

    def start(self, role, args):
        fields(args, ('id', 'name', 'size', 'chunks'))
        ident, name = identifier(args['id']), filename(args['name'])
        size, chunks = args['size'], args['chunks']
        need(type(size) is int and 0 < size <= MAX_FILE and type(chunks) is list
             and len(chunks) == (size + CHUNK - 1) // CHUNK
             and all(isinstance(h, str) and DIGEST.fullmatch(h) for h in chunks))
        encoded = json.dumps(chunks)
        with self.access.db() as db:
            old = db.execute('SELECT role,name,size,chunks FROM vault_transfers WHERE id=?',
                             (ident,)).fetchone()
        if old:
            need(old == (role, name, size, encoded))
            return self.status(self.row(role, ident))
        with opened(self.access.instance) as vault:
            self.capacity(vault, role, size)
            with self.access.db() as db:
                db.execute("""INSERT INTO vault_transfers VALUES(?,?,?,?,?,0,'receiving',?,NULL,NULL)""",
                           (ident, role, name, size, encoded, uuid4().hex))
        return self.status(self.row(role, ident))

    def chunk(self, role, ident, offset, data):
        with self.lock:
            row = self.row(role, ident)
            need(row['state'] == 'receiving' and type(offset) is int
                 and 0 <= offset <= row['received'] and offset % CHUNK == 0
                 and len(data) == min(CHUNK, row['size'] - offset) and len(data) > 0)
            need(sha256(data).hexdigest() == json.loads(row['chunks'])[offset // CHUNK])
            directory = self.root / ident
            if not directory.exists():
                need(row['received'] == 0)
                directory.mkdir(mode=0o700)
                syncdir(self.root)
            path = plain(directory) / filename(row['name'])
            if not path.exists():
                need(row['received'] == 0)
                with path.open('xb'):
                    pass
                syncdir(directory)
            size = regular(path).st_size
            need(row['received'] <= size <= min(row['size'], row['received'] + CHUNK))
            with path.open('r+b') as stream:
                stream.seek(offset)
                if offset < row['received']:
                    need(stream.read(len(data)) == data)
                    return self.status(row)
                need(shutil.disk_usage(directory).free > len(data) + (64 << 20))
                stream.truncate(offset)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            with self.access.db() as db:
                db.execute('UPDATE vault_transfers SET received=? WHERE id=?',
                           (offset + len(data), ident))
            return self.status(self.row(role, ident))

    def publish(self, role, ident):
        try:
            row = self.row(role, ident)
            directory = plain(self.root / ident)
            path = directory / filename(row['name'])
            need(list(directory.iterdir()) == [path] and regular(path).st_size == row['size'])
            digest = sha256()
            with path.open('rb') as stream:
                for expected in json.loads(row['chunks']):
                    data = stream.read(CHUNK)
                    need(sha256(data).hexdigest() == expected)
                    digest.update(data)
                need(not stream.read(1))
            batch, scope = row['batch'], scope_for(role)
            with opened(self.access.instance) as vault:
                seen = vault.c.execute('SELECT scope,state FROM requests WHERE id=?', (batch,)).fetchone()
                if seen != (scope, 'published'):
                    need(shutil.disk_usage(directory).free >= row['size'] + (64 << 20))
                    vault.ingest(batch, scope, directory)
                visible(vault, scope, batch)
                manifest, receipt = vault.manifest(batch)
                need([(e['path'], e['size'], e['sha']) for e in manifest['entries']
                      if e['kind'] == 'file'] == [(row['name'], row['size'], digest.hexdigest())])
                need(vault.verify(batch) == receipt)
            # Never take the transfer mutex while holding the Vault lease.
            with self.lock:
                self.complete(ident, digest.hexdigest(), receipt)
                self.try_cleanup(ident, row['name'])
        except Exception:
            # Retain staging and the stable plan. Never log a path or payload.
            with self.access.db() as db:
                db.execute("UPDATE vault_transfers SET state='retry' WHERE id=? AND state='verifying'",
                           (ident,))

    def complete(self, ident, digest, receipt):
        with self.access.db() as db:
            db.execute("UPDATE vault_transfers SET state='done',sha=?,receipt=? WHERE id=?",
                       (digest, receipt, ident))

    def retire(self, role):
        with self.lock, self.access.db() as db:
            rows = db.execute('SELECT id,name,state FROM vault_transfers WHERE role=?', (role,)).fetchall()
            need(all(state != 'verifying' for _, _, state in rows))
            for ident, name, _ in rows:
                self.cleanup(ident, name)
                self.pending_cleanup.discard(ident)
            db.execute('DELETE FROM vault_transfers WHERE role=?', (role,))
            return sum(state != 'done' for _, _, state in rows)

    def busy(self, role):
        with self.access.db() as db:
            return bool(db.execute("SELECT 1 FROM vault_transfers WHERE role=? AND state='verifying'",
                                   (role,)).fetchone())

    def dispatch(self, role, action, args):
        with self.lock:
            if action == 'vaultTransfers':
                fields(args)
                with self.access.db() as db:
                    db.row_factory = sqlite3.Row
                    return [self.status(r) for r in db.execute(
                        "SELECT * FROM vault_transfers WHERE role=? AND state!='done' ORDER BY rowid",
                        (role,))]
            if action == 'vaultStart':
                return self.start(role, args)
            fields(args, ('id',))
            ident = identifier(args['id'])
            row = self.row(role, ident)
            if action == 'vaultCancel':
                need(row['state'] in ('receiving', 'retry'))
                with opened(self.access.instance) as vault:
                    need(not vault.c.execute("SELECT 1 FROM requests WHERE id=? AND state='published'",
                                             (row['batch'],)).fetchone(), 'Retry verified publication')
                    if vault.c.execute('SELECT 1 FROM requests WHERE id=?', (row['batch'],)).fetchone():
                        vault.withdraw(row['batch'])
                self.cleanup(ident, row['name'])
                with self.access.db() as db:
                    db.execute('DELETE FROM vault_transfers WHERE id=?', (ident,))
                return {'cancelled': True}
            if action == 'vaultFinish' and row['state'] in ('receiving', 'retry'):
                need(row['received'] == row['size'])
                need(not self.busy('personal') and not self.busy('test'), 'Publication in progress')
                with self.access.db() as db:
                    db.execute("UPDATE vault_transfers SET state='verifying' WHERE id=?", (ident,))
                self.worker = Thread(target=self.publish, args=(role, ident), name='vault-publish')
                self.worker.start()
            return self.status(self.row(role, ident))
