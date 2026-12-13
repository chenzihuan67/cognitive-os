"""One local intake at a time. Status contains no source paths."""
from contextlib import nullcontext
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import unquote
from .vault_candidate import key
from .vault_cli import disjoint, opened

LIMIT = 64 * 1024 * 1024


class Intake:
    def __init__(self, instance):
        self.instance = instance
        self.lock = Lock()
        self.state = {'phase':'空闲', 'running':False}

    def status(self):
        with self.lock:
            return self.state.copy()

    def submit(self, headers, stream, size):
        batch = key(headers['X-Batch'])
        previous = key(headers['X-Previous']) if headers.get('X-Previous') else None
        name = unquote(headers.get('X-File', ''), errors='strict')
        if name:
            if (name in ('.','..') or Path(name).name != name or PureWindowsPath(name).name != name
                    or name.rstrip(' .') != name or PureWindowsPath(name).is_reserved()
                    or any(ord(c)<32 or c in ':*?"<>|\\/' for c in name)):
                raise ValueError('invalid file')
        elif size > 8192:
            raise ValueError('invalid source')
        with self.lock:
            if self.state['running']:
                raise ValueError('busy')
            self.state = dict(batch=batch, phase='接收中', running=True)

        def report(phase, done=0, total=0, running=True, **extra):
            with self.lock:
                self.state = dict(batch=batch, phase=phase, done=done, total=total,
                                  running=running, **extra)

        temp = TemporaryDirectory if name else nullcontext
        context = None
        try:
            context = temp()
            if name:
                source = Path(context.name)
                with (source / name).open('xb') as out:
                    while size:
                        chunk = stream.read(min(size, 1024*1024))
                        if not chunk:
                            raise ValueError('short upload')
                        out.write(chunk)
                        size -= len(chunk)
            else:
                body = stream.read(size)
                if len(body) != size:
                    raise ValueError('short path')
                source = Path(body.decode('utf-8'))
            if (not source.is_absolute() or not disjoint(source, self.instance.parent)
                    or not disjoint(source, Path(__file__).resolve().parents[1])):
                raise ValueError('invalid source')

            def work():
                try:
                    with context, opened(self.instance) as vault:
                        vault.ingest(batch, 'private', source, previous=previous, progress=report)
                        report('校验归档内容')
                        digest = vault.verify(batch)
                    report('校验通过', running=False, sha256=digest)
                except Exception:
                    report('未确认成功。请检查批次、来源或占用情况。拖放重试请使用新编号。', running=False)

            Thread(target=work, daemon=False).start()
        except Exception:
            report('接收失败，请检查文件与路径。', running=False)
            if name and context:
                context.cleanup()
            raise
