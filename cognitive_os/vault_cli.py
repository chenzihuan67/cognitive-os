"""Opt-in A/B candidate CLI for disposable instances; not production acceptance."""
import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from .private_state import state_database
from .vault_candidate import Vault, plain


def configure(parser):
    parser.add_argument('instance', type=Path)
    parser.add_argument('--research-copy', action='store_true', required=True,
                        help='Use only a disposable private instance and copied inputs')
    operations = parser.add_subparsers(dest='vault_operation', required=True)
    ingest = operations.add_parser('ingest')
    ingest.add_argument('batch')
    ingest.add_argument('source', type=Path)
    ingest.add_argument('--previous', help='Explicit predecessor batch in the same scope')
    search = operations.add_parser('search')
    search.add_argument('path')
    verify = operations.add_parser('verify')
    verify.add_argument('batch')
    backup = operations.add_parser('backup')
    backup.add_argument('destination', type=Path)
    operations.add_parser('status')
    operations.add_parser('history')


def disjoint(a, b):
    a, b = a.resolve(), b.resolve()
    return a != b and a not in b.parents and b not in a.parents


@contextmanager
def opened(instance):
    # The established instance validator determines both paths. Lock is a
    # separate SQLite DB: no other candidate CLI operation runs concurrently.
    # It is advisory to this entry point, not an OS access-control boundary.
    plain(Path(instance).absolute())
    root = state_database(instance, 'vault-candidate')
    lock = state_database(instance, 'vault-candidate-lock.db')
    plain(root.parent)
    if lock.exists() or lock.is_symlink():
        plain(lock)
    with closing(sqlite3.connect(lock, timeout=0.3, isolation_level=None)) as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            v = Vault(root)
            try:
                yield v
            finally:
                v.close()
        finally:
            c.execute('ROLLBACK')


def run(args):
    if args.research_copy is not True:
        raise ValueError('disposable copy confirmation required')
    with opened(args.instance) as v:
        operation = args.vault_operation
        if operation == 'ingest':
            copied = v.ingest(args.batch, 'private', args.source, previous=args.previous)
            manifest = v.verify(args.batch)
            return dict(batch=args.batch, state='verified', copied_objects=copied,
                        manifest_sha256=manifest, backup_verified=False)
        if operation == 'search':
            return dict(state='metadata-only', matches=v.search('private', args.path))
        if operation == 'verify':
            if getattr(args,'private_only',False) and v.c.execute("SELECT scope FROM requests WHERE id=?",(args.batch,)).fetchone()!=('private',):
                raise ValueError('batch unavailable')
            return dict(batch=args.batch, state='verified', manifest_sha256=v.verify(args.batch))
        if operation == 'backup':
            target = args.destination.absolute()
            plain(target.parent)
            if not disjoint(target, args.instance.resolve().parent) or not disjoint(target, Path(__file__).resolve().parents[1]):
                raise ValueError('backup overlaps instance or checkout')
            return dict(state='isolated-review-only', manifest_sha256=v.backup(target), independent_medium_verified=False)
        if operation == 'history':
            return dict(state='candidate-history', **v.history())
        if operation == 'status':
            counts = dict(v.c.execute('SELECT state,COUNT(*) FROM requests GROUP BY state'))
            return dict(state='candidate-only', requests=counts, active_restore_supported=False)
        raise ValueError('unknown operation')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='vault-candidate')
    configure(parser)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(run(args), ensure_ascii=True))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f'{exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
