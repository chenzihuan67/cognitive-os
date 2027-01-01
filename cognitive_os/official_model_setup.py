"""One explicitly authorized, fixed-source Windows Ollama + local Qwen setup.

The authenticated owner can start this bounded job; no client URLs, paths,
commands, versions, model names, or digests are accepted. The original
software/model roots are reused, never replaced. No cloud inference.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import re
import shutil
import stat
import tempfile
from threading import RLock, Thread
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from zipfile import ZipFile

from . import inventory, ollama_adapter, studio_import, studio_tools
from .vault_candidate import plain

GIB = 1 << 30
ENGINE_VERSION = '0.40.18'
ENGINE_URL = 'https://github.com/ollama/ollama/releases/download/v0.40.18/ollama-windows-amd64.zip'
ENGINE_SHA = 'ca97292ac1e9acc77fcf473bb2741fa6acd12e3798f261b419680068b7cc4c16'
MODEL_URL = 'https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf'
MODEL_SHA = '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5'
MODEL_NAME = 'cos-qwen3-4b-7485fe6f:latest'
MODEL_SOURCE = 'https://huggingface.co/Qwen/Qwen3-4B-GGUF'
MODEL_LICENSE = 'Apache-2.0'
MODEL_PROMPT = '请只用阿拉伯数字回答：7 加 5 等于多少？'
ENGINE_HOSTS = {'github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}
# Exact official Hub/Xet/CDN hostnames documented in the Hub's download guide
# and https://huggingface.co/.well-known/meta.json (2026-12-24).
# No wildcard, generic cloud-storage host, arbitrary URL or token. Only the
# fixed Qwen URL can start a transfer, and the complete pinned SHA is required.
MODEL_HOSTS = {'huggingface.co','hf.co','cas-bridge.xethub.hf.co','cdn-lfs.huggingface.co','cdn-lfs.hf.co',
               'cdn-lfs-us-1.hf.co','cdn-lfs-eu-1.hf.co',
               'cas-server.xethub.hf.co','cas-server.xethub-eu.hf.co',
               'transfer.xethub.hf.co','transfer.xethub-eu.hf.co',
               'aws.cdn.hf.co','us.aws.cdn.hf.co','us-east-1.aws.cdn.hf.co',
               'us-west-2.aws.cdn.hf.co','eu-west-3.aws.cdn.hf.co','ap-southeast-1.aws.cdn.hf.co',
               'us.gcp.cdn.hf.co','us-east1.us.gcp.cdn.hf.co','us-central1.us.gcp.cdn.hf.co',
               'us-west4.us.gcp.cdn.hf.co','europe-west4.us.gcp.cdn.hf.co','asia-southeast1.us.gcp.cdn.hf.co'}
ACTIVE = ('checking','engine_download','engine_extract','engine_start','model_download','model_import','inference')
TERMINAL = ('idle','completed','failed','interrupted')
DIGEST = re.compile(r'(?:sha256:)?[a-f0-9]{64}\Z')


class SetupError(ValueError):
    """Known safe status code; never include URLs, paths or raw exceptions."""


def require(condition, code):
    if not condition:
        raise SetupError(code)


def supported(root):
    return root is not None and os.name == 'nt' and platform.machine().lower() in ('amd64','x86_64')


def folder(root, *parts):
    current = plain(Path(root))
    require(current.is_dir(), 'root_unavailable')
    for part in parts:
        current = current / part
        if not current.exists() and not current.is_symlink():
            current.mkdir(exist_ok=True)
        plain(current)
        require(current.is_dir(), 'root_unavailable')
    return current


def allowed_url(url, hosts):
    try:
        p = urlsplit(url)
        return (p.scheme == 'https' and p.hostname in hosts and p.port in (None,443)
                and p.username is None and p.password is None)
    except ValueError:
        return False


class FixedRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(allowed_url(newurl, self.hosts), 'unexpected_download_origin')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, expected, cap, hosts, target, authorized, progress):
    require(allowed_url(url, hosts), 'unexpected_download_origin')
    deadline = time.monotonic() + 1200
    total = 0
    sha = hashlib.sha256()
    opener = build_opener(FixedRedirect(hosts))
    with opener.open(Request(url,headers={'User-Agent':'Cognitive-OS-Official-Setup','Accept-Encoding':'identity'}),
                     timeout=30) as response, target.open('xb') as out:
        require(response.status == 200 and allowed_url(response.geturl(),hosts), 'download_response')
        length = response.headers.get('Content-Length')
        require(length is None or (length.isdecimal() and 0 < int(length) <= cap), 'download_size')
        size = int(length) if length is not None else 0
        progress(0,size)
        marked = 0
        while True:
            authorized()
            require(time.monotonic() < deadline,'download_timeout')
            block = response.read(1 << 20)
            if not block:
                break
            total += len(block)
            require(total <= cap and (not size or total <= size),'download_size')
            sha.update(block)
            out.write(block)
            if total-marked >= 16 << 20:
                progress(total,size)
                marked = total
        require(total > 0 and (not size or total == size),'download_truncated')
        require(sha.hexdigest() == expected,'download_checksum')
        out.flush()
        os.fsync(out.fileno())
    progress(total,total)


def archive_entries(z):
    result, names, total = [], {}, 0
    for entry in z.infolist():
        # ZipInfo normalizes host separators and truncates NUL in filename.
        # Validate the raw decoded archive name, before either transformation.
        require(entry.orig_filename == entry.filename,'unsafe_archive_path')
        name = entry.orig_filename.rstrip('/')
        parts = name.split('/')
        require(name and all(part not in ('','.','..') and part.rstrip(' .') == part and
            not PureWindowsPath(part).is_reserved() and not any(ord(c)<32 or c in '\\:*?"<>|' for c in part)
            for part in parts),'unsafe_archive_path')
        p = PurePosixPath(name)
        require(not p.is_absolute(),'unsafe_archive_path')
        mode = stat.S_IFMT(entry.external_attr >> 16)
        require(mode in (0,stat.S_IFREG,stat.S_IFDIR) and not entry.flag_bits&1 and
                not entry.external_attr & 0x400,'unsafe_archive_member')
        folded = name.casefold()
        require(folded not in names,'duplicate_archive_path')
        names[folded] = entry.is_dir()
        total += entry.file_size
        require(len(result)<4096 and total<=6*GIB,'archive_size')
        result.append((entry,p))
    for _,p in result:
        for parent in p.parents:
            if parent != PurePosixPath('.'):
                require(names.get(parent.as_posix().casefold(),True),'unsafe_archive_path')
    require(names.get('ollama.exe') is False,'missing_engine_binary')
    return result,total


def install_engine(root, authorized, stage):
    software = folder(root,'Software')
    dest = software/'Ollama'
    exe = dest/'ollama.exe'
    if dest.exists() or dest.is_symlink():
        plain(dest)
        require(dest.is_dir(),'engine_path_conflict')
        if exe.exists() or exe.is_symlink():
            plain(exe)
            require(exe.is_file(),'engine_path_conflict')
            return False
        require(not any(dest.iterdir()),'engine_path_conflict')
    require(shutil.disk_usage(software).free>=9*GIB,'disk_space')
    # Same volume for atomic publication; remove only this invocation's temp files.
    with tempfile.TemporaryDirectory(prefix='.cos-engine-setup-',dir=software) as temp:
        temp = Path(temp)
        archive = temp/'engine.zip'
        stage('engine_download')
        download(ENGINE_URL,ENGINE_SHA,2*GIB,ENGINE_HOSTS,archive,authorized,
                 lambda n,t:stage('engine_download',n,t))
        stage('engine_extract')
        code = temp/'engine';code.mkdir()
        with ZipFile(archive) as z:
            entries,total = archive_entries(z)
            require(shutil.disk_usage(software).free>=total+GIB,'disk_space')
            for entry,p in entries:
                authorized()
                out=code.joinpath(*p.parts)
                if entry.is_dir():
                    out.mkdir(parents=True,exist_ok=True)
                else:
                    out.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(entry) as source,out.open('xb') as sink:
                        while block:=source.read(1<<20):
                            authorized()
                            sink.write(block)
        authorized()
        plain(code/'ollama.exe')
        # rmdir refuses nonempty directories. Windows rename refuses an
        # unexpected destination. No existing executable or file is removed.
        if dest.exists() or dest.is_symlink():
            plain(dest)
            dest.rmdir()
        code.rename(dest)
        plain(exe)
    return True


def pinned_model(root, item, authorized):
    """Check the exact local manifest AND weight bytes, not just a tag name."""
    require(item['name']==MODEL_NAME and DIGEST.fullmatch(item.get('digest','')),'model_identity')
    base=folder(root,'Resources','Models','Ollama')
    # Match Ollama's resolveManifestPath priority. Only an absent path
    # permits fallback. Never ignore a redirected or mismatched active file.
    for directory, host in (('manifests-v2','ollama.com'),
                            ('manifests','registry.ollama.ai'),
                            ('manifests','ollama.com')):
        manifest=base
        try:
            for part in (directory,host,'library',MODEL_NAME.split(':')[0],'latest'):
                manifest=plain(manifest/part)
        except FileNotFoundError:
            continue
        break
    else:
        raise SetupError('model_manifest')
    require(manifest.is_file() and manifest.stat().st_size<=1<<20,'model_manifest')
    raw=manifest.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==item['digest'].removeprefix('sha256:'),'model_manifest')
    data=json.loads(raw)
    layers=[v for v in data['layers'] if v.get('mediaType')=='application/vnd.ollama.image.model']
    require(len(layers)==1 and layers[0].get('digest')=='sha256:'+MODEL_SHA,'model_source_mismatch')
    blob=plain(base/'blobs'/('sha256-'+MODEL_SHA))
    require(blob.is_file() and blob.stat().st_size==layers[0].get('size') and
            0<blob.stat().st_size<=3*GIB,'model_blob')
    sha=hashlib.sha256()
    with blob.open('rb') as source:
        while block:=source.read(1<<20):
            authorized()
            sha.update(block)
    require(sha.hexdigest()==MODEL_SHA,'model_source_mismatch')
    return item['digest']


def import_model(root, authorized, stage):
    base=folder(root,'Resources','Models','Ollama')
    entries=[m for m in studio_tools.catalog(import_target=MODEL_NAME) if m['name']==MODEL_NAME]
    if entries:
        require(len(entries)==1,'model_identity')
        stage('model_import')
        return pinned_model(root,entries[0],authorized)
    require(shutil.disk_usage(base).free>=7*GIB,'disk_space')
    with tempfile.TemporaryDirectory(prefix='.cos-model-setup-',dir=base) as temp:
        target=Path(temp)/'model.gguf'
        stage('model_download')
        download(MODEL_URL,MODEL_SHA,3*GIB,MODEL_HOSTS,target,authorized,
                 lambda n,t:stage('model_download',n,t))
        stage('model_import')
        require(shutil.disk_usage(base).free>=target.stat().st_size+GIB,'disk_space')
        result=json.loads(studio_import.install({'name':MODEL_NAME,'pin':MODEL_SHA},authorized,target))
        require(result['source_sha256']==MODEL_SHA,'model_source_mismatch')
        return pinned_model(root,result['installed'],authorized)


def inference(pin, authorized):
    authorized()
    info=studio_tools.describe('text',MODEL_NAME)
    require(info['digest']==pin,'model_identity')
    gpu=inventory.probe_nvidia()
    require(gpu['status']=='ok' and len(gpu['devices'])==1 and
            (gpu['devices'][0].get('memory_free_mib') or 0)>=4096,'gpu_unavailable')

    def verify_tag():
        matches = [item['digest'] for item in studio_tools.catalog(import_target=MODEL_NAME)
                   if item['name'] == MODEL_NAME]
        require(matches == [pin], 'model_identity')

    verify_tag()
    require(not studio_tools.resident(),'another_model_resident')
    authorized()
    result=ollama_adapter.request_json('/api/generate',
        {'model':MODEL_NAME,'prompt':MODEL_PROMPT,'think':False,'stream':False,'keep_alive':'45s',
         'options':{'num_ctx':2048,'num_predict':32,'temperature':0}},timeout=120)
    # With no matching completed call, leave its bounded keep-alive alone.
    require(isinstance(result,dict) and result.get('done') is True and result.get('model')==MODEL_NAME,
            'inference_unverified')
    # An earlier empty inventory does not prove current ownership. Never
    # send a name-based unload to a replacement or ambiguous resident.
    verify_tag()
    live = studio_tools.resident()
    if live:
        require(set(live) == {MODEL_NAME} and live[MODEL_NAME].get('digest') == pin,
                'gpu_execution_unverified')
        ollama_adapter.request_json('/api/generate',{'model':MODEL_NAME,'keep_alive':0},timeout=20)
        for delay in (0, 0.1, 0.2, 0.4, 0.8, 1.5):
            if delay:
                time.sleep(delay)
            remaining = studio_tools.resident()
            if not remaining:
                break
            require(set(remaining) == {MODEL_NAME} and remaining[MODEL_NAME].get('digest') == pin,
                    'gpu_execution_unverified')
        else:
            raise SetupError('model_release_unverified')
    verify_tag()
    try:
        _,answer=ollama_adapter._completion(result,MODEL_NAME)
    except (ollama_adapter.IncompleteText,ollama_adapter.UnconfirmedModel) as exc:
        raise SetupError('inference_answer') from exc
    answer=answer.strip()
    count=ollama_adapter.engine_counter(result.get('eval_count'))
    require(count and re.fullmatch(r'12[。.!！]?',answer),'inference_answer')
    vram=live.get(MODEL_NAME,{})
    require(vram.get('digest')==pin and ollama_adapter.engine_counter(vram.get('bytes')),
            'gpu_execution_unverified')
    return dict(model=MODEL_NAME,source_sha256=MODEL_SHA,digest=pin,answer=answer,
                eval_count=count,done_reason=result.get('done_reason'),
                gpu_bytes=vram['bytes'],engine_version=info['version'],
                source=MODEL_SOURCE,license=MODEL_LICENSE,
                eval_duration_ns=ollama_adapter.engine_counter(result.get('eval_duration')))


class OfficialSetup:
    def __init__(self, access):
        self.access=access
        self.lock=RLock()
        self.thread=None
        with access.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS official_model_setup(id INTEGER PRIMARY KEY CHECK(id=1),
                stage TEXT NOT NULL, bytes INTEGER NOT NULL, total INTEGER NOT NULL,
                error TEXT NOT NULL, receipt TEXT NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO official_model_setup VALUES(1,'idle',0,0,'','')")
            db.execute("UPDATE official_model_setup SET stage='interrupted', error='restart_interrupted' WHERE stage NOT IN ('idle','completed','failed','interrupted')")

    def status(self):
        with self.access.db() as db:
            stage,n,total,error,receipt=db.execute('SELECT stage,bytes,total,error,receipt FROM official_model_setup WHERE id=1').fetchone()
        control=self.access.control
        return dict(supported=bool(control and supported(control.services.root)),stage=stage,bytes=n,total=total,
                    error=error,receipt=json.loads(receipt) if receipt else None)

    def stage(self, stage,n=0,total=0,error=''):
        with self.access.db() as db:
            db.execute('UPDATE official_model_setup SET stage=?,bytes=?,total=?,error=? WHERE id=1',(stage,n,total,error))

    def start(self, authorized):
        with self.lock:
            current=self.status()
            require(current['supported'],'unsupported_windows_root')
            authorized()
            if (self.thread is not None and self.thread.is_alive()) or current['stage']=='completed':
                return current
            self.stage('checking')
            self.thread=Thread(target=self.run,args=(authorized,),name='official-model-setup')
            self.thread.start()
            return self.status()

    def join(self):
        with self.lock:
            thread=self.thread
        if thread is not None:
            thread.join()

    def run(self, authorized):
        access=self.access
        try:
            with access.gpu_guard():
                authorized()
                with access.app.transaction(False) as db:
                    require(not db.execute("SELECT 1 FROM tasks WHERE lane='gpu' AND state IN ('running','unknown')").fetchone(),
                            'gpu_lane_busy')
                # Respect the existing independent local executor policy.
                try:access.app.policy('text',MODEL_NAME)
                except ValueError:raise SetupError('owner_model_policy') from None
                control=access.control
                service=control.services
                s=service.status()
                require(s['owned'] or s['port_busy'] is False,'unmanaged_engine')
                root=plain(service.root)
                # Validate the fixed model directory before the engine writes.
                folder(root,'Resources','Models','Ollama')
                installed=install_engine(root,authorized,self.stage)
                self.stage('engine_start')
                authorized()
                control.runtime.manual_start()
                deadline=time.monotonic()+90
                while True:
                    authorized()
                    if ollama_adapter.status()['api']=='ready':
                        break
                    require(service.status()['owned'] and time.monotonic()<deadline,'engine_start_failed')
                    time.sleep(0.5)
                require(service.status()['owned'],'unmanaged_engine')
                if installed:
                    require(ollama_adapter.request_json('/api/version').get('version')==ENGINE_VERSION,'engine_version')
                require(not studio_tools.resident(),'another_model_resident')
                pin=import_model(root,authorized,self.stage)
                self.stage('inference')
                receipt=inference(pin,authorized)
                # Atomic grant of exactly one verified model to personal scope.
                # Concurrent local account/entitlement edits cannot be lost.
                with access.lock,access.db() as db:
                    authorized()
                    db.execute('BEGIN IMMEDIATE')
                    pins=json.loads(db.execute('SELECT models FROM settings WHERE id=1').fetchone()[0])
                    personal=pins['personal']
                    require(MODEL_NAME in personal or len(personal)<32,'model_pin_capacity')
                    require(MODEL_NAME not in personal or personal[MODEL_NAME]==pin,'model_pin_conflict')
                    personal[MODEL_NAME]=pin
                    db.execute('UPDATE settings SET models=? WHERE id=1',(json.dumps(pins),))
                    db.execute("UPDATE official_model_setup SET stage='completed',bytes=0,total=0,error='',receipt=? WHERE id=1",
                               (json.dumps(receipt,ensure_ascii=False),))
        except SetupError as exc:
            self.stage('failed',error=str(exc))
        except Exception as exc:
            # Do not expose vendor response content, local paths, tokens or
            # tracebacks through a remote status endpoint.
            self.stage('failed',error='operation_failed_'+type(exc).__name__)
