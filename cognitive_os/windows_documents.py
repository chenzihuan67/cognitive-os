"""Local opt-in bridge to a pinned Convira Windows AppContainer launcher.

Only a fresh Python copy and reviewed worker scripts receive read grants.
The native command, interpreter, profile and grant list are never client input.
Stand-alone qualification uses disposable documents, never real owner data.
"""
import argparse
import base64
from contextlib import contextmanager
import ctypes
from hashlib import sha256
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import file_parsers as parser
from .private_state import state_database
from .vault_candidate import hashfile, plain, put
from .worker_transport import run_worker

UPSTREAM = '9013c323725155f1e2e3e95c597715c172dff0c1'
CHECK = parser.check
PACKAGES = {'python-docx':'docx', 'openpyxl':'openpyxl', 'pypdf':'pypdf',
            'et-xmlfile':'et_xmlfile', 'defusedxml':'defusedxml',
            'lxml':'lxml', 'typing-extensions':'typing_extensions.py'}
KINDS = ('docx', 'xlsx', 'pdf')


def setting(instance):
    return state_database(instance, 'windows-documents.json')


def verify_launcher(path, digest):
    CHECK(sys.platform == 'win32' and isinstance(digest, str)
          and re.fullmatch('[0-9a-f]{64}', digest), 'Windows and pinned launcher required')
    launcher = plain(Path(path).absolute())
    CHECK(launcher.is_file() and launcher.stat().st_nlink == 1
          and launcher.name.lower() == 'convira_sbx_launch.exe'
          and hashfile(launcher) == digest, 'Native launcher needs local verification')
    return launcher


def stage_python(runtime):
    """Copy a dedicated interpreter, stdlib and only required distributions.

    Do not copy the owner's site-packages tree, .pth files, customization
    modules, sources from a user site or any instance directory.
    """
    base = plain(Path(sys.base_prefix).resolve())
    runtime.mkdir()
    total = 0

    def copy(src, dst):
        nonlocal total
        CHECK(src.is_file() and not src.is_symlink() and
              not getattr(src.lstat(), 'st_file_attributes', 0) & 0x400, 'Redirected runtime file')
        total += src.stat().st_size
        CHECK(total <= 512 << 20, 'Runtime too large')
        dst.parent.mkdir(parents=True, exist_ok=True)
        with src.open('rb') as inp, dst.open('xb') as out:
            shutil.copyfileobj(inp, out)

    for path in [base/'python.exe', *base.glob('*.dll')]:
        copy(path, runtime/path.name)
    for name in ('Lib','DLLs'):
        for folder, dirs, files in os.walk(plain(base/name)):
            parent = plain(Path(folder))
            dirs[:] = [d for d in dirs if d.lower() not in
                       ('site-packages', '__pycache__', 'test', 'tests', 'ensurepip')]
            for f in files:
                path = parent/f
                if path.suffix.lower() not in ('.py','.pyd','.dll') or f.lower() in (
                        'sitecustomize.py','usercustomize.py'):
                    continue
                copy(path, runtime/path.relative_to(base))
    site = runtime/'Lib'/'site-packages'
    for name, package in PACKAGES.items():
        dist = distribution(name)
        source = plain(Path(dist.locate_file('')).resolve())
        CHECK(source in (base/'Lib'/'site-packages', Path(sys.prefix).resolve()/'Lib'/'site-packages'),
              'Use a dedicated Windows Python environment')
        for rel in dist.files or ():
            path = Path(rel)
            if (path.is_absolute() or '..' in path.parts or '__pycache__' in path.parts or
                    not (path.parts[0] == package or
                         (path.parts[0].endswith('.dist-info') and path.name == 'METADATA'))):
                continue
            if path.name != 'METADATA' and path.suffix.lower() not in ('.py','.pyd','.dll'):
                continue
            plain((source/path).parent)
            copy(source/path, site/path)


def validate_units(kind, units):
    CHECK(kind in KINDS and type(units) is list and len(units) <= parser.MAX_UNITS, 'Invalid result')
    total = 0
    for unit in units:
        CHECK(type(unit) is dict and set(unit) == {'text','location'} and
              type(unit['text']) is str and unit['text'].strip() and '\0' not in unit['text']
              and len(unit['text']) <= parser.MAX_UNIT, 'Invalid unit')
        unit['text'].encode('utf-8')
        total += len(unit['text'])
        loc = unit['location']
        CHECK(type(loc) is dict, 'Invalid location')
        def positive(k, limit):
            return type(loc.get(k)) is int and 1 <= loc[k] <= limit
        if kind == 'pdf':
            valid = set(loc) == {'page'} and positive('page', 16)
        elif kind == 'xlsx':
            valid = (set(loc) == {'sheet','row'} and positive('row', parser.MAX_ROWS)
                     and type(loc['sheet']) is str and 0 < len(loc['sheet']) <= 31
                     and loc['sheet'].isprintable())
        else:
            valid = positive('block', 1000000) and (
                (set(loc) == {'block','kind'} and loc['kind'] == 'paragraph') or
                (set(loc) == {'block','kind','row'} and loc['kind'] == 'table_row'
                 and positive('row', 1000000)))
        CHECK(valid and total <= parser.MAX_TEXT, 'Invalid worker evidence')
    return units


def remove_profile(name):
    delete = ctypes.WinDLL('userenv', use_last_error=True).DeleteAppContainerProfile
    delete.argtypes = [ctypes.c_wchar_p]
    delete.restype = ctypes.c_long
    CHECK(delete(name) & 0xffffffff in (0,0x80070490,0x80070002,0x80070003),
          'Temporary profile cleanup failed')


@contextmanager
def isolated_parser(launcher, digest, approved=None):
    launcher = verify_launcher(launcher, digest)
    with TemporaryDirectory(prefix='ship-parser-') as tmp:
        root = plain(Path(tmp))
        CHECK(not any(c in str(root) for c in '\t\r\n'), 'Invalid staging location')
        runtime, work, denied = root/'python', root/'work', root/'denied'
        work.mkdir()
        denied.mkdir()
        stage_python(runtime)
        for name in ('file_parsers.py','worker_limits.py','ocr_worker.py'):
            shutil.copyfile(plain(Path(__file__).with_name(name)), work/name)
        fingerprint = sha256()
        for folder in (runtime,work):
            for path in sorted(folder.rglob('*')):
                if path.is_file():
                    fingerprint.update(path.relative_to(root).as_posix().encode('utf-8') + b'\0')
                    fingerprint.update(bytes.fromhex(hashfile(plain(path))))
        runtime_hash = fingerprint.hexdigest()
        if approved is not None:
            CHECK(runtime_hash == approved, 'Requalify changed parser runtime locally')
        env = {k:os.environ[k] for k in ('LOCALAPPDATA','SystemRoot','WINDIR') if k in os.environ}
        env.update(HOME=str(work), TEMP=str(work), TMP=str(work),
                   PATH=str(Path(env['SystemRoot'])/'System32'))

        def extract(kind, body):
            if kind in ('txt','md','csv'):
                return parser.worker_extract(kind, body)
            CHECK(kind in KINDS and type(body) is bytes and 0 < len(body) <= parser.MAX_BYTES,
                  'Invalid document')
            verify_launcher(launcher, digest)
            profile = 'CognitiveOS.Documents.' + uuid4().hex
            grants, report = root/(profile+'.txt'), root/(profile+'.report')
            grants.write_text(f'deny\t{denied}\nread\t{runtime}\nread\t{work}\n', encoding='utf-8')
            request = json.dumps({'kind':kind,'body':base64.b64encode(body).decode('ascii')}).encode()
            try:
                result = run_worker([str(launcher),profile,str(grants),'--probe-report',str(report),
                                     '--',str(runtime/'python.exe'),'-I','-B',str(work/'file_parsers.py'),
                                     '--appcontainer-worker'], input=request,cwd=work,env=env,
                                    timeout=25,stdout_limit=parser.MAX_RESPONSE)
                CHECK(result.returncode == 0 and not grants.exists() and
                      plain(report).stat().st_size < 65536 and
                      report.read_text().splitlines()[:1] == ['caged=1'], 'Unconfirmed native worker')
                return validate_units(kind, json.loads(result.stdout))
            finally:
                remove_profile(profile)
        extract.runtime_hash = runtime_hash
        yield extract


@contextmanager
def configured(instance):
    path = setting(instance)
    CHECK(path.exists(), 'Windows isolation is not enabled')
    CHECK(plain(path).stat().st_nlink == 1 and path.stat().st_size < 8192, 'Invalid local approval')
    info = json.loads(path.read_bytes())
    CHECK(info['revision'] == UPSTREAM, 'Requalify worker')
    CHECK(re.fullmatch('[0-9a-f]{64}',info['runtime']), 'Requalify worker runtime')
    with isolated_parser(info['launcher'], info['sha256'], info['runtime']) as extract:
        yield extract


def qualify(launcher, digest):
    from .butler.file_fixture import create_fixture
    with TemporaryDirectory() as tmp, isolated_parser(launcher, digest) as extract:
        root = Path(tmp)
        vault, _, _ = create_fixture(root)
        vault.close()
        for name in ('invoice.pdf','memo.docx','inventory.xlsx'):
            path = root/'source'/name
            kind, data = path.suffix[1:], path.read_bytes()
            result = extract(kind, data)
            CHECK(result and result == parser.worker_extract(kind, data), 'Parser qualification failed')
        try:
            extract('pdf', b'invalid document')
        except ValueError as error:
            CHECK(str(error) == 'Unconfirmed native worker','Unexpected qualification failure')
        else:
            raise ValueError('Invalid fixture accepted')
        return extract.runtime_hash


def main():
    from .ship import default_instance
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--instance',type=Path,default=default_instance())
    sub = args.add_subparsers(dest='mode',required=True)
    enable = sub.add_parser('enable')
    enable.add_argument('launcher',type=Path)
    enable.add_argument('sha256')
    sub.add_parser('disable')
    a = args.parse_args()
    target = setting(a.instance/'instance.toml')
    if a.mode == 'disable':
        target.unlink(missing_ok=True)
        print('Remote complex document parsing disabled.')
        return
    launcher = verify_launcher(a.launcher, a.sha256)
    CHECK(not target.exists(), 'Disable previous approval first')
    runtime = qualify(launcher, a.sha256)
    put(target, json.dumps(dict(launcher=str(launcher),sha256=a.sha256,revision=UPSTREAM,runtime=runtime)).encode())
    print('Isolated PDF, DOCX and XLSX qualification passed. Enabled for this instance.')


if __name__ == '__main__':
    main()
