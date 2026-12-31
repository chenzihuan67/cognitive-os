"""Cold, isolated copies only. Stop every writer and use trusted local paths."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from check_instance import check_instance
from .owner_control import read_policy
from .private_state import require_finished_copy
from .vault_candidate import Vault, hashfile, plain, put, raw, syncdir
from .vault_cli import disjoint
from . import vault_history

CHECKOUT = Path(__file__).resolve().parents[1]
STATE = '.cognitive-os/'
STUDIO = STATE + 'studio.sqlite3'
TASK_CORE = STATE + 'tasks.sqlite3'
MODEL_DIR = STATE + 'model-assets'
MODEL_INDEX = MODEL_DIR + '/index.sqlite3'
VAULT = STATE + 'vault-candidate/vault.db'
PAIR = 'ROLLBACK.v1'
TABLES = {
    TASK_CORE: {'authority', 'tasks', 'attempts', 'leases', 'events', 'reviews'},
    STATE + 'jobs.sqlite3': {'jobs'},
    STATE + 'knowledge.sqlite3': {'sources', 'revisions'},
    VAULT: {'requests', 'occurrences', 'staged', 'withdrawn', 'notes'},
}


class StudioUnavailable(ValueError):
    """Preflight failed. Only the fixed reason is safe to return from the CLI."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__('Studio recovery check failed: ' + reason)


def location(path):
    p = Path(os.path.abspath(path))
    plain(p.parent)
    if not disjoint(p, CHECKOUT):
        raise ValueError('keep copies outside checkout')
    return p


def inventory(root, *, quarantine=False, expected=None):
    """Include empty directories. Never use untrusted manifest paths for writes."""
    plain(root)
    files = {}
    def visit(folder):
        for p in folder.iterdir():
            rel = p.relative_to(root).as_posix()
            s = p.lstat()
            if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
                raise ValueError('redirected entry')
            if expected is not None:
                # A comparison must not open a newly added file or descend
                # into a directory outside the independently checked snapshot.
                if (rel not in expected or (expected[rel] is None) != stat.S_ISDIR(s.st_mode)
                        or (expected[rel] is not None and expected[rel][0] != s.st_size)):
                    raise StudioUnavailable('contents_differ')
            if stat.S_ISDIR(s.st_mode):
                files[rel] = None
                visit(p)
            elif stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                if not quarantine and rel.lower().endswith(('-wal', '-shm', '-journal')):
                    raise ValueError('require clean shutdown and checkpoint')
                files[rel] = [s.st_size, hashfile(p)]
                if expected is not None and files[rel] != expected[rel]:
                    raise StudioUnavailable('contents_differ')
            else:
                raise ValueError('unsupported entry or hard link')
    visit(root)
    if expected is not None and files != expected:
        raise StudioUnavailable('contents_differ')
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
            if rel == TASK_CORE:
                from .task_core.inspection import check_mode
                check_mode(p)
                db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute(
                    'PRAGMA foreign_key_check').fetchone():
                raise ValueError('database integrity failure')
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not tables <= names:
                raise ValueError('incomplete schema')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if rel == TASK_CORE:
                from .task_core.archive import validate as validate_tasks
                validate_tasks(db, p)
            elif rel == VAULT:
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


def _pair_bytes(previous, saved, damaged):
    # An error-detection record, not a signature or a replacement for an
    # independently retained anchor. No local paths or task data are stored.
    body = raw({'rollback': 1, 'previous': previous, 'rescue': saved, 'quarantined': damaged})
    return (previous + '\n' + hashlib.sha256(body).hexdigest() + '\n').encode('ascii')


def _check_binding(rescue, saved, damaged, previous=None):
    try:
        path = plain(rescue / PAIR)
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 130:
            with path.open('rb') as stream:
                data = stream.read(131)
            recorded = data[:64].decode('ascii')
            if (len(recorded) == 64 and all(c in '0123456789abcdef' for c in recorded)
                    and (previous is None or recorded == previous)
                    and data == _pair_bytes(recorded, saved, damaged)):
                return
    except (OSError, ValueError):
        pass
    raise StudioUnavailable('pair_unconfirmed')


def _package_entries(package, *, damaged=False, staging=False, previous=None, allow_pair=True):
    """Never trust paths or expected hashes taken from the package itself."""
    package = plain(location(package))
    folder, name = ('unverified', 'QUARANTINE.json') if damaged else ('data', 'index.json')
    expected = {folder, name}
    if staging:
        expected.add('INCOMPLETE')
    names = {p.name for p in package.iterdir()}
    if PAIR in names and allow_pair:
        expected.add(PAIR)
    if names != expected:
        raise ValueError('incomplete or unexpected archive')
    files = inventory(package / folder, quarantine=damaged)
    if PAIR in names or previous is not None:
        _check_binding(package, digest(files), damaged, previous)
    body = raw({'database_verified': False, 'entries': files} if damaged else
               {'format': 1, 'entries': files})
    index = plain(package / name)
    info = index.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            info.st_size != len(body) or index.read_bytes() != body):
        raise ValueError('wrong anchor or damaged archive')
    if {p.name for p in package.iterdir()} != names:
        raise ValueError('archive layout changed')
    return files


def checked(package, anchor):
    package = location(package)
    files = _package_entries(package)
    if digest(files) != anchor:
        raise ValueError('wrong anchor or damaged archive')
    validate(package / 'data', files)
    return files


def _queued_models(studio):
    """Only pending managed inputs require the original asset binding."""
    from .studio_xl import WORKFLOW
    for raw_spec, in studio.execute("SELECT spec FROM tasks WHERE state='queued'"):
        spec = json.loads(raw_spec)
        if spec['kind'] == 'import' and 'asset' in spec:
            yield spec['asset'], spec['pin'], 'gguf'
        if spec['kind'] == 'comfy' and spec['model'].get('workflow') == WORKFLOW:
            for field, role in (('base', 'xl'), ('lora', 'lora')):
                part = spec['model'].get(field)
                if field == 'lora' and part is None:
                    continue
                if not part['name'].startswith('cos-') or (field == 'base' and (
                        part['name'] != spec['name'] or part['digest'] != spec['pin'])):
                    raise StudioUnavailable('model_reference_changed')
                yield part['name'][4:], part['digest'], role


def _model_counts(db, files, studio):
    """Compare the index to the already hashed copy. Never open a stored name."""
    from .studio_xl import FOLDERS
    db.execute('PRAGMA trusted_schema=OFF')
    if (db.execute('PRAGMA user_version').fetchone()[0] not in (0, 1)
            or db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]):
        raise StudioUnavailable('invalid_model_index')
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    # Older releases create missing auxiliary tables on first use. An existing
    # incompatible one would survive CREATE IF NOT EXISTS and break the page.
    for table, fields in (
            ('operations', 'token action state started done failed'),
            ('intake_progress', 'token planned added duplicates reused_bytes uploaded_asset'),
            ('cleanup', 'sha'), ('verification', 'sha valid checked'),
            ('tombstones', 'id operation removed'), ('dependencies', 'parent required'),
            ('image_roles', 'sha role'), ('image_bindings', 'id sha role ready')):
        if table in tables:
            columns = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
            if not set(fields.split()) <= columns:
                raise StudioUnavailable('invalid_model_index')
    if 'assets' not in tables or db.execute("""
            SELECT 1 FROM assets WHERE typeof(name)!='text' OR typeof(source)!='text'
            OR typeof(license)!='text' OR typeof(format)!='text' OR typeof(note)!='text'
            OR typeof(created)!='text' LIMIT 1""").fetchone():
        raise StudioUnavailable('invalid_model_index')
    if db.execute("""SELECT 1 FROM assets GROUP BY name,sha,source,license
                     HAVING count(*)>1 LIMIT 1""").fetchone():
        raise StudioUnavailable('invalid_model_index')
    copies, references, bindings = set(), {}, {}
    trashed = 0
    for ident, sha, size, trash, fmt, gguf in db.execute("""
            SELECT id,sha,size,trash,format,instr(note,'Ollama') FROM assets"""):
        if (not re.fullmatch('[a-f0-9]{32}', ident) or ident in references
                or not re.fullmatch('[a-f0-9]{64}', sha) or type(size) is not int or size < 0
                or type(trash) is not int or trash not in (0, 1)):
            raise StudioUnavailable('invalid_model_index')
        if files.get(MODEL_DIR + '/' + sha) != [size, sha]:
            raise StudioUnavailable('model_copy_mismatch')
        copies.add(sha)
        kind = 'gguf' if fmt == 'GGUF' and gguf else 'tensor' if fmt == 'SafeTensors' else None
        references[ident] = (sha, trash, kind)
        trashed += trash
    if 'image_bindings' in tables:
        for ident, sha, role, ready in db.execute("SELECT id,sha,role,ready FROM image_bindings"):
            if (references.get(ident) != (sha, 0, 'tensor') or ident in bindings
                    or role not in FOLDERS or type(ready) is not int or ready not in (0, 1)):
                raise StudioUnavailable('invalid_model_index')
            bindings[ident] = (role, ready)
    for ident, pin, role in _queued_models(studio):
        required = (pin, 0, 'gguf' if role == 'gguf' else 'tensor')
        if references.get(ident) != required or (role != 'gguf' and bindings.get(ident) != (role, 1)):
            raise StudioUnavailable('model_reference_changed')
    # Cleanup entries can still refer to shared bytes after a purge. An
    # interrupted copy.part and missing optional HF shards are not assets.
    cleanup = {r[0] for r in db.execute('SELECT sha FROM cleanup')} if 'cleanup' in tables else set()
    for key in files:
        name = key.removeprefix(MODEL_DIR + '/')
        if (name != key and re.fullmatch('[A-Fa-f0-9]{64}', name)
                and name not in copies and name not in cleanup):
            raise StudioUnavailable('untracked_model_copy')
    if not references:
        return {}
    held = 0
    if 'verification' in tables:
        held = sum(sha in copies for sha, in db.execute(
            "SELECT DISTINCT sha FROM verification WHERE valid IS NOT 1"))
    return {'model_assets': {'status': 'matched', 'references': len(references),
                             'copies': len(copies), 'in_trash': trashed, 'held_copies': held,
                             'execution_authority': False}}


def _model_status(root, files, studio):
    """Read only the fixed, anchored index. Never run Assets initialization or cleanup."""
    for key in files:
        lower = key.casefold()
        if ((lower in (MODEL_DIR, MODEL_INDEX) and lower != key) or
                (lower.startswith(MODEL_DIR + '/') and not key.startswith(MODEL_DIR + '/'))):
            raise StudioUnavailable('ambiguous_path')
    try:
        if MODEL_DIR not in files:
            if next(_queued_models(studio), None) is not None:
                raise StudioUnavailable('model_reference_changed')
            return {}
        if not files.get(MODEL_INDEX) or not files[MODEL_INDEX][0]:
            raise StudioUnavailable('invalid_model_index')
        path = plain(root / MODEL_INDEX)
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            return _model_counts(db, files, studio)
    except StudioUnavailable:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, LookupError, AttributeError, OverflowError):
        raise StudioUnavailable('invalid_model_index') from None


def _studio_status(root, files, required):
    """Check a stopped Studio without opening a live instance or migrating a copy."""
    if any(key.casefold() == STUDIO and key != STUDIO for key in files):
        raise StudioUnavailable('ambiguous_path')
    if STUDIO not in files:
        if required:
            raise StudioUnavailable('missing')
        return {'status': 'absent'}
    if not files[STUDIO] or not files[STUDIO][0]:
        raise StudioUnavailable('empty')
    from .studio import IncompleteReceipts, verify_database
    path = plain(root / STUDIO)
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            counts = verify_database(db, full=True)
            counts.update(_model_status(root, files, db))
    except StudioUnavailable:
        raise
    except IncompleteReceipts:
        raise StudioUnavailable('incomplete_receipts') from None
    except (sqlite3.Error, TypeError, LookupError, ValueError, AttributeError, RecursionError):
        # Do not include stored task text, SQLite details or the source path.
        raise StudioUnavailable('invalid_database_or_receipts') from None
    if hashfile(path) != files[STUDIO][1]:
        raise StudioUnavailable('changed')
    return {'status': 'verified', **counts}


def _change_summary(root, files):
    """Separate advisory only. Never restore a lease or block a rescue copy."""
    marker = 'synthetic.marker'
    ledger = STATE + 'mini-packs-v1.sqlite3'
    known = {marker, ledger}
    present = [key for key in files if key.casefold() in known]
    if not present:
        return {}
    result = {'status': 'unconfirmed'}
    if (len(present) == 2 and files.get(marker) and files.get(ledger)
            and 0 < files[marker][0] <= 1024 and files[ledger][0]):
        try:
            from mini_center.archive_review import summarize
            result = summarize(root / marker, root / STUDIO, root / ledger, files[marker][1])
        except (ImportError, OSError, sqlite3.Error, ValueError, TypeError, LookupError,
                AttributeError, RuntimeError, OverflowError):
            # Optional plugin unavailable, old format, or unverified history.
            # Don't report partial counts or include identifiers in diagnostics.
            pass
    result['execution_authority'] = False
    return {'mini_changes': result}


def _inspect_package(package, anchor, require_studio, review_changes):
    """First pass. Callers must recheck the inventory after all ledger reads."""
    files = checked(package, anchor)
    studio = _studio_status(package / 'data', files, require_studio)
    if review_changes and studio['status'] == 'verified':
        studio.update(_change_summary(package / 'data', files))
    return files, studio


def _archived_install(root, files):
    """An advisory about this copy only. Never reject rescue for a lost pull reply."""
    name = STATE + 'remote-access.sqlite3'
    if any(key.casefold() == name and key != name for key in files):
        return 'state_unavailable'
    if name not in files:
        return None
    if not files[name] or not files[name][0]:
        return 'state_unavailable'
    path = plain(root / name)
    if hashfile(path) != files[name][1]:
        raise StudioUnavailable('changed')
    try:
        from .ship_update import installation_record_hold
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('BEGIN')
            return installation_record_hold(db)
    except (ImportError, sqlite3.Error, ValueError, TypeError, LookupError):
        return 'state_unavailable'


def preflight(package, anchor, *, require_studio=False, review_changes=True, read_install=False):
    """Return the checked inventory and a content-free Studio recovery summary."""
    package = location(package)
    files, studio = _inspect_package(package, anchor, require_studio, review_changes)
    if read_install:
        hold = _archived_install(package / 'data', files)
        if hold:
            studio['archived_install_hold'] = hold
    if _package_entries(package) != files:
        raise StudioUnavailable('changed')
    return files, studio


def _resolved(studio):
    if studio.get('unresolved'):
        raise StudioUnavailable('unresolved_tasks')


def _recoverable(package, anchor, required):
    files, studio = preflight(package, anchor, require_studio=required, review_changes=False)
    _resolved(studio)
    return files


def _explicit_copy(path):
    p = Path(path)
    if not p.is_absolute() or p == p.parent or '..' in p.parts or p.drive.startswith('\\\\'):
        raise ValueError('explicit local path required')
    return p


def check_studio_restore(package, anchor):
    """Apply the same offline Studio restore gate without creating a target."""
    try:
        path = _explicit_copy(package)
        if type(anchor) is not str or not re.fullmatch('[0-9a-f]{64}', anchor):
            raise ValueError('independent archive digest required')
        _, studio = preflight(path, anchor, require_studio=True, review_changes=False, read_install=True)
        _resolved(studio)
    except StudioUnavailable:
        raise
    except (OSError, ValueError, sqlite3.Error, RuntimeError, TypeError, LookupError, OverflowError):
        raise StudioUnavailable('copies_unconfirmed') from None
    report = dict(state='preflight_passed', scope='offline_studio_restore', activated=False,
                  current_match='not_checked', rollback='not_checked')
    if 'archived_install_hold' in studio:
        report['archived_install_hold'] = studio['archived_install_hold']
    return report


def compare_studio(current, package, anchor):
    """Compare explicitly selected stopped copies. Never issue a launch grant."""
    try:
        current, package = location(_explicit_copy(current)), location(_explicit_copy(package))
        if not disjoint(current, package):
            raise ValueError('overlapping trees')
        files, studio = preflight(package, anchor, require_studio=True)
        _resolved(studio)
        require_finished_copy(plain(current))
        for name in ('instance.toml', STUDIO):
            if not plain(current / name).is_file():
                raise ValueError('missing Studio file')
        inventory(current, expected=files)
        if _package_entries(package) != files:
            raise StudioUnavailable('changed')
        inventory(current, expected=files)
        require_finished_copy(current)
    except StudioUnavailable:
        raise
    except (OSError, ValueError, sqlite3.Error, RuntimeError, TypeError, LookupError, OverflowError):
        raise StudioUnavailable('copies_unconfirmed') from None
    result = {'state': 'matched', 'scope': 'cold_files_and_studio_receipts', 'activated': False}
    for name in ('mini_changes', 'model_assets'):
        if name in studio:
            result[name] = studio[name]
    return result


def _seal(dest, files, *, damaged=False, recheck=None, previous=None):
    # A successful write alone cannot certify the copy. Keep the marker until
    # the final manifest and payload have been read back together.
    saved = digest(files)
    if previous is not None:
        put(dest / PAIR, _pair_bytes(previous, saved, damaged))
    if recheck is not None:
        recheck()
    if _package_entries(dest, damaged=damaged, staging=True, previous=previous,
                        allow_pair=previous is not None) != files:
        raise ValueError('copy changed before publication')
    (dest / 'INCOMPLETE').unlink()
    syncdir(dest)
    syncdir(dest.parent)
    return saved


def build(src, destination, anchor=None, upgrade=False, *, require_studio=False):
    src, dest = location(src), location(destination)
    if not disjoint(src, dest):
        raise ValueError('overlapping trees')
    if anchor is None:
        if require_studio:
            raise ValueError('Studio preflight requires an anchored copy')
        return _backup(src, dest, upgrade=upgrade)
    files = _recoverable(src, anchor, require_studio)

    def recheck():
        if _package_entries(src) != files:
            raise ValueError('source archive changed')

    return _copy(src / 'data', dest, files, upgrade=upgrade, recheck=recheck)


def _backup(src, dest, *, upgrade=False, previous=None):
    require_finished_copy(src)
    files = inventory(src)
    validate(src, files)

    def recheck():
        require_finished_copy(src)
        if inventory(src) != files:
            raise ValueError('source changed before publication')

    return _copy(src, dest, files, upgrade=upgrade, recheck=recheck, previous=previous)


def _copy(src, dest, files, *, upgrade=False, recheck=None, previous=None):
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
    return _seal(dest, files, recheck=recheck, previous=previous)


def quarantine_copy(src, dest, *, previous=None):
    """Keep bytes after a failed migration. Never claim a usable SQLite snapshot."""
    files = inventory(src, quarantine=True)
    dest.mkdir(mode=0o700)
    marker = dest / 'INCOMPLETE'
    put(marker, b'Preserving unverified bytes')
    data = dest / 'unverified'
    data.mkdir(mode=0o700)
    copy_tree(src, data, files)
    if inventory(src, quarantine=True) != files:
        raise ValueError('quarantine mismatch')
    put(dest / 'QUARANTINE.json', raw({'database_verified':False, 'entries':files}))
    return _seal(dest, files, damaged=True, previous=previous)


def _rollback_paths(current, old, rescue, target):
    paths = list(map(location, (current, old, rescue, target)))
    for i, p in enumerate(paths):
        if any(not disjoint(p, other) for other in paths[:i]):
            raise ValueError('overlapping rollback paths')
    return paths


def _compare_pending(old, old_files, rescue, saved_files):
    """An older queue or review must not undo an attempt, decision or revocation."""
    if STUDIO not in old_files:
        return

    def ledger(package):
        path = plain(package / 'data' / STUDIO)
        return closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True))

    with ledger(old) as before:
        before.execute('PRAGMA trusted_schema=OFF')
        rows = before.execute("SELECT id,fingerprint,state,hash FROM tasks WHERE state IN ('queued','review')")
        if STUDIO not in saved_files:
            if rows.fetchone() is not None:
                raise StudioUnavailable('pending_tasks_unconfirmed')
            return
        with ledger(rescue) as after:
            after.execute('PRAGMA trusted_schema=OFF')
            for ident, fingerprint, state, checksum in rows:
                if old_files.get('owner.toml') != saved_files.get('owner.toml'):
                    raise StudioUnavailable('pending_policy_changed')
                match = after.execute("SELECT fingerprint,state,hash FROM tasks WHERE id=?", (ident,))
                if match.fetchmany(2) != [(fingerprint, state, checksum)]:
                    raise StudioUnavailable('pending_tasks_changed')


def _check_pair(current, old, anchor, rescue, saved, damaged, required):
    _check_binding(rescue, saved, damaged, anchor)
    old_files, old_studio = _inspect_package(old, anchor, required, False)
    _resolved(old_studio)
    if damaged:
        saved_files = {}  # Raw bytes never establish permission or task state.
    else:
        require_finished_copy(current)
        saved_files, saved_studio = _inspect_package(rescue, saved, required, False)
        _resolved(saved_studio)
    _compare_pending(old, old_files, rescue, saved_files)
    if digest(inventory(current, quarantine=damaged)) != saved:
        raise ValueError('current instance changed')
    # Keep the second full pass until after comparing both ledgers and the
    # stopped source. An intact pair marker alone cannot confirm their bytes.
    if _package_entries(old) != old_files:
        raise StudioUnavailable('changed')
    if digest(_package_entries(rescue, damaged=damaged, previous=anchor)) != saved:
        raise StudioUnavailable('changed')
    return old_files


def _previous(current, old, anchor, rescue, saved, target, damaged, required, *, resume=False, copy=False):
    def recheck():
        return _check_pair(current, old, anchor, rescue, saved, damaged, required)

    old_files = recheck()
    result = {'rescue': saved, 'quarantined': damaged}
    if resume:
        try:
            target.lstat()
        except FileNotFoundError:
            if not copy:
                return dict(result, state='ready_to_copy')
        else:
            # The process may have published the target but lost its reply.
            # Only confirm what is readable now. Never repair or replay it.
            try:
                # A separate rescue can have identical data but a different
                # purpose. It is never the previous-copy destination.
                if any(p.name == PAIR for p in plain(target).iterdir()):
                    raise StudioUnavailable('target_unconfirmed')
                _recoverable(target, anchor, True)
            except (OSError, ValueError, sqlite3.Error, RuntimeError):
                raise StudioUnavailable('target_unconfirmed') from None
            recheck()
            try:
                final = _package_entries(target, allow_pair=False)
            except (OSError, ValueError, RuntimeError):
                raise StudioUnavailable('target_unconfirmed') from None
            if final != old_files:
                raise StudioUnavailable('target_unconfirmed')
            return dict(result, state='already_verified', previous=anchor)
        result['state'] = 'copied'
    previous = _copy(old / 'data', target, old_files, recheck=recheck)
    return dict(result, previous=previous)


def rollback(current, old, anchor, rescue, target, *, damaged=False, require_studio=False):
    if type(damaged) is not bool:
        raise ValueError('explicit options required')
    current, old, rescue, target = _rollback_paths(current, old, rescue, target)
    # Preserve a rescue even if structurally valid old receipts are unresolved.
    preflight(old, anchor, require_studio=require_studio, review_changes=False)
    preserve = quarantine_copy if damaged else _backup
    saved = preserve(current, rescue, previous=anchor)
    return _previous(current, old, anchor, rescue, saved, target, damaged, require_studio)


def resume_rollback(current, old, anchor, rescue, target, *, damaged=False, copy_previous=False):
    """Reconcile a stopped Studio with its finished rescue. Never repair in place."""
    if type(damaged) is not bool or type(copy_previous) is not bool:
        raise ValueError('explicit options required')
    current, old, rescue, target = _rollback_paths(current, old, rescue, target)
    # An interrupted command may never have returned a rescue hash. Compare
    # against the independently selected stopped source, never a self-sealed index.
    if not damaged:
        require_finished_copy(current)
    saved = digest(inventory(current, quarantine=damaged))
    return _previous(current, old, anchor, rescue, saved, target, damaged, True,
                     resume=True, copy=copy_previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--offline-research-copy', required=True, action='store_true')
    commands = parser.add_subparsers(dest='op', required=True)
    for name, fields in {
        'backup': 'source destination', 'verify': 'source anchor',
        'restore': 'source destination anchor', 'upgrade': 'source destination anchor',
        'rollback': 'current old anchor rescue target',
        'resume-rollback': 'current old anchor rescue target',
        'compare-studio': 'current source anchor'
    }.items():
        sub = commands.add_parser(name, allow_abbrev=name not in ('resume-rollback', 'verify'))
        if name == 'resume-rollback':
            sub.add_argument('--copy-previous', action='store_true', help='allow a new Studio target only')
        elif name not in ('backup', 'compare-studio'):
            sub.add_argument('--require-studio', action='store_true',
                             help='reject archives without a Studio database')
        if name in ('rollback', 'resume-rollback'):
            sub.add_argument('--damaged', action='store_true', help='quarantine raw bytes only')
        if name == 'verify':
            sub.add_argument('--for-restore', action='store_true',
                             help='Check offline Studio restore prerequisites without copying or activating')
        for field in fields.split():
            sub.add_argument(field)
    args = parser.parse_args()
    if args.op == 'compare-studio':
        result = compare_studio(args.current, args.source, args.anchor)
    elif args.op == 'resume-rollback':
        try:
            result = resume_rollback(args.current, args.old, args.anchor, args.rescue, args.target,
                                     damaged=args.damaged, copy_previous=args.copy_previous)
        except StudioUnavailable:
            raise
        except (OSError, ValueError, sqlite3.Error, RuntimeError):
            raise StudioUnavailable('copies_unconfirmed') from None
    elif args.op == 'rollback':
        result = rollback(args.current, args.old, args.anchor, args.rescue, args.target,
                          damaged=args.damaged, require_studio=args.require_studio)
    elif args.op == 'verify' and args.for_restore:
        result = check_studio_restore(args.source, args.anchor)
    elif args.op == 'verify':
        files, studio = preflight(args.source, args.anchor, require_studio=args.require_studio)
        result = {'entries': len(files), 'studio': studio}
    else:
        result = {'sha256': build(args.source, args.destination, getattr(args, 'anchor', None),
                                  args.op == 'upgrade', require_studio=getattr(args, 'require_studio', False))}
        if args.op == 'backup':
            result['studio'] = {'status': 'not_checked'}
    print(json.dumps(dict(result, activated=False)))


if __name__ == '__main__':
    try:
        main()
    except StudioUnavailable as error:
        print(json.dumps(dict(activated=False, studio=dict(status='blocked', reason=error.reason))))
        raise SystemExit(1)
