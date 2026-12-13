"""Cold, isolated copies only. Stop every writer and use trusted local paths."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat

from check_instance import check_instance
from .owner_control import read_policy
from .vault_candidate import Vault, hashfile, plain, put, raw, syncdir
from .vault_cli import disjoint
from . import vault_history

CHECKOUT = Path(__file__).resolve().parents[1]
STATE = '.cognitive-os/'
VAULT = STATE + 'vault-candidate/vault.db'
TABLES = {
    STATE + 'jobs.sqlite3': {'jobs'},
    STATE + 'knowledge.sqlite3': {'sources', 'revisions'},
    VAULT: {'requests', 'occurrences', 'staged', 'withdrawn', 'notes'},
}


def location(path):
    p = Path(os.path.abspath(path))
    plain(p.parent)
    if not disjoint(p, CHECKOUT):
        raise ValueError('keep copies outside checkout')
    return p


def inventory(root, *, quarantine=False):
    """Include empty directories. Never use untrusted manifest paths for writes."""
    plain(root)
    files = {}
    def visit(folder):
        for p in folder.iterdir():
            rel = p.relative_to(root).as_posix()
            s = p.lstat()
            if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
                raise ValueError('redirected entry')
            if stat.S_ISDIR(s.st_mode):
                files[rel] = None
                visit(p)
            elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                if not quarantine and rel.lower().endswith(('-wal', '-shm', '-journal')):
                    raise ValueError('require clean shutdown and checkpoint')
                files[rel] = [s.st_size, hashfile(p)]
            else:
                raise ValueError('unsupported entry or hard link')
    visit(root)
    return files


def validate(root, files):
    config = check_instance(root / 'instance.toml')
    for group, field in (('collections', 'path'), ('projects', 'workspace')):
        for item in config.get(group, {}).values():
            if not disjoint(root / item[field].replace(chr(92), '/'), root / STATE):
                raise ValueError('registered workspace overlaps private state')
    read_policy(root)
    if STATE + 'vault-candidate' in files and VAULT not in files:
        raise ValueError('missing vault database')
    for rel, tables in TABLES.items():
        if rel not in files:
            continue
        p = root / rel
        if not p.is_file() or not p.stat().st_size:
            raise ValueError('empty database')
        with closing(sqlite3.connect(p.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute(
                    'PRAGMA foreign_key_check').fetchone():
                raise ValueError('database integrity failure')
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not tables <= names:
                raise ValueError('incomplete schema')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if rel == VAULT:
                if version not in (1, 2):
                    raise ValueError('unsupported vault version')
                if version == 2:
                    vault_history.verify(db)
                view = Vault.readonly_view(p.parent, db)
                for batch, in db.execute("SELECT id FROM requests WHERE state='published' AND id NOT IN (SELECT id FROM withdrawn)"):
                    view.verify(batch)
            elif rel.endswith('jobs.sqlite3') and version not in (0, 1):
                raise ValueError('unsupported job schema')


def digest(files):
    return hashlib.sha256(raw({'format': 1, 'entries': files})).hexdigest()


def copy_tree(src, target, files):
    for rel, spec in sorted(files.items()):
        dest = target / rel
        if spec is None:
            dest.mkdir(mode=0o700)
            continue
        h = hashlib.sha256()
        with plain(src / rel).open('rb') as inp, dest.open('xb') as out:
            while chunk := inp.read(1024 * 1024):
                h.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if h.hexdigest() != spec[1]:
            raise ValueError('changed during copy')
    for directory, _, _ in os.walk(target, topdown=False):
        syncdir(directory)


def checked(package, anchor):
    package = plain(location(package))
    if {p.name for p in package.iterdir()} != {'data', 'index.json'}:
        raise ValueError('incomplete or unexpected archive')
    index = plain(package / 'index.json')
    files = inventory(package / 'data')
    if digest(files) != anchor or index.read_bytes() != raw({'format': 1, 'entries': files}):
        raise ValueError('wrong anchor or damaged archive')
    validate(package / 'data', files)
    return files


def build(src, destination, anchor=None, upgrade=False):
    src, dest = location(src), location(destination)
    if not disjoint(src, dest):
        raise ValueError('overlapping trees')
    if anchor is None:
        files = inventory(src)
        validate(src, files)
    else:
        files = checked(src, anchor)
        src = src / 'data'
    dest.mkdir(mode=0o700)
    marker = dest / 'INCOMPLETE'
    put(marker, b'Isolated copy in progress')
    data = dest / 'data'
    data.mkdir(mode=0o700)
    copy_tree(src, data, files)
    if inventory(data) != files or inventory(src) != files:
        raise ValueError('source changed or copy incomplete')
    validate(data, files)
    if upgrade and VAULT in files:
        with closing(Vault((data / VAULT).parent)) as vault:
            vault.history()
        after = inventory(data)
        if files.keys() != after.keys() or any(after[k] != files[k] for k in files if k != VAULT):
            raise ValueError('unexpected migration changes')
        files = after
        validate(data, files)
    put(dest / 'index.json', raw({'format': 1, 'entries': files}))
    marker.unlink()
    syncdir(dest)
    syncdir(dest.parent)
    return digest(files)


def quarantine_copy(src, dest):
    """Keep bytes after a failed migration. Never claim a usable SQLite snapshot."""
    files = inventory(src, quarantine=True)
    dest.mkdir(mode=0o700)
    marker = dest / 'INCOMPLETE'
    put(marker, b'Preserving unverified bytes')
    data = dest / 'unverified'
    data.mkdir(mode=0o700)
    copy_tree(src, data, files)
    if inventory(data, quarantine=True) != files or inventory(src, quarantine=True) != files:
        raise ValueError('quarantine mismatch')
    put(dest / 'QUARANTINE.json', raw({'database_verified':False, 'entries':files}))
    marker.unlink()
    syncdir(dest)
    syncdir(dest.parent)
    return digest(files)


def rollback(current, old, anchor, rescue, target, *, damaged=False):
    paths = list(map(location, (current, old, rescue, target)))
    for i, p in enumerate(paths):
        if any(not disjoint(p, other) for other in paths[:i]):
            raise ValueError('overlapping rollback paths')
    checked(old, anchor)
    if damaged:
        saved = quarantine_copy(paths[0], paths[2])
    else:
        saved = build(current, rescue)
        checked(rescue, saved)
    if digest(inventory(paths[0], quarantine=damaged)) != saved:
        raise ValueError('current instance changed')
    return {'rescue': saved, 'quarantined': damaged, 'previous': build(old, target, anchor)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline-research-copy', required=True, action='store_true')
    commands = parser.add_subparsers(dest='op', required=True)
    for name, fields in {
        'backup': 'source destination', 'verify': 'source anchor',
        'restore': 'source destination anchor', 'upgrade': 'source destination anchor',
        'rollback': 'current old anchor rescue target'
    }.items():
        sub = commands.add_parser(name)
        if name == 'rollback':
            sub.add_argument('--damaged', action='store_true', help='quarantine raw bytes only')
        for field in fields.split():
            sub.add_argument(field)
    args = parser.parse_args()
    if args.op == 'rollback':
        result = rollback(args.current, args.old, args.anchor, args.rescue, args.target, damaged=args.damaged)
    elif args.op == 'verify':
        result = {'entries': len(checked(args.source, args.anchor))}
    else:
        result = {'sha256': build(args.source, args.destination, getattr(args, 'anchor', None),
                                  args.op == 'upgrade')}
    print(json.dumps(dict(result, activated=False)))


if __name__ == '__main__':
    main()
