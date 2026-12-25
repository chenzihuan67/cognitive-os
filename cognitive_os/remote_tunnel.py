"""Local-owner managed Cloudflare connector; never accepts a remote command.

Tokens stay in the child environment, optionally DPAPI-encrypted at rest on
Windows. No quick tunnels, service-account installation or public raw ports.
"""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
from http.client import HTTPConnection,HTTPException
from threading import RLock

from .vault_candidate import plain, hashfile


def dpapi(data, decrypt=False):
    if os.name!='nt':raise ValueError('Persistent tunnel secrets require Windows DPAPI')
    class Blob(ctypes.Structure):
        _fields_=[('size',ctypes.c_uint32),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    source=Blob(len(data),raw);out=Blob()
    api=ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    api.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,
                  ctypes.c_void_p,ctypes.c_uint32,ctypes.POINTER(Blob)]
    api.restype=ctypes.c_int
    if not api(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out)):
        raise OSError('Windows DPAPI could not unlock tunnel credential')
    try:return ctypes.string_at(out.data,out.size)
    finally:
        free=ctypes.windll.kernel32.LocalFree;free.argtypes=[ctypes.c_void_p];free.restype=ctypes.c_void_p
        ctypes.memset(out.data,0,out.size);free(out.data)


class Tunnel:
    def __init__(self,state):
        self.root=Path(state)/'remote-tunnel';self.root.mkdir(mode=0o700,exist_ok=True);plain(self.root)
        self.config=self.root/'connector.json';self.secret=self.root/'token.dpapi'
        self.process=None;self.metrics=0;self.lock=RLock();self.last_error=False

    def executable(self):
        candidate=shutil.which('cloudflared.exe' if os.name=='nt' else 'cloudflared')
        if not candidate and os.name=='nt':
            for name in ('ProgramFiles','ProgramFiles(x86)'):
                if os.environ.get(name):
                    p=Path(os.environ[name])/'cloudflared'/'cloudflared.exe'
                    if p.is_file():candidate=str(p);break
        if not candidate:return None
        path=Path(candidate).resolve()
        if not plain(path).is_file():return None
        return path

    def available(self):
        path=self.executable()
        return hashfile(path) if path else None

    def put(self,path,data):
        plain(self.root)
        pending=self.root/(path.name+'.pending')
        with pending.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        try:pending.replace(path)
        finally:pending.unlink(missing_ok=True)

    def settings(self):
        if not self.config.exists():return {}
        p=plain(self.config)
        if p.stat().st_nlink!=1 or p.stat().st_size>4096:raise ValueError('Connector settings invalid')
        data=json.loads(p.read_bytes())
        if set(data)!={'sha','resume'} or not re.fullmatch('[a-f0-9]{64}',data['sha']) or type(data['resume']) is not bool:
            raise ValueError('Connector settings invalid')
        return data

    def status(self):
        with self.lock:
            running=self.process is not None and self.process.poll() is None
            ready=False
            if running:
                try:
                    c=HTTPConnection('127.0.0.1',self.metrics,timeout=.5)
                    try:c.request('GET','/ready');response=c.getresponse();ready=response.status==200
                    finally:c.close()
                except (OSError,HTTPException):pass
            return dict(process_running=running,edge_connected=ready,public_verified=False,
                        saved=self.secret.exists(),resume=self.settings().get('resume',False),error=self.last_error)

    def configure(self,token,sha,resume):
        if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_+/=-]{40,8192}',token):
            raise ValueError('Enter the dedicated remotely-managed Tunnel token')
        if not isinstance(sha,str) or sha!=self.available() or type(resume) is not bool:
            raise ValueError('Verify the installed Cloudflare executable SHA-256')
        # Encrypt before changing existing state; the password is never logged.
        encrypted=dpapi(token.encode()) if resume else None
        with self.lock:
            self.stop()
            self.secret.unlink(missing_ok=True)
            if encrypted:self.put(self.secret,encrypted)
            self.put(self.config,json.dumps(dict(sha=sha,resume=resume)).encode())
            self.start(token)

    def start(self,token=None):
        with self.lock:
            if self.process is not None and self.process.poll() is None:return
            settings=self.settings()
            if token is None:
                if not settings.get('resume') or not self.secret.exists():return
                secret=plain(self.secret)
                if secret.stat().st_nlink!=1 or secret.stat().st_size>32768:raise ValueError('Credential file invalid')
                token=dpapi(secret.read_bytes(),True).decode()
            path=self.executable()
            if not path or hashfile(path)!=settings.get('sha'):
                raise ValueError('Cloudflare connector changed; local owner verification required')
            config=self.root/'empty.yml'
            if not config.exists():self.put(config,b'{}\n')
            if plain(config).read_bytes()!=b'{}\n':raise ValueError('Unexpected local tunnel configuration')
            with socket.socket() as sock:sock.bind(('127.0.0.1',0));self.metrics=sock.getsockname()[1]
            # Prevent inherited cloudflared environment options from overriding
            # the fixed command or exposing an alternate credential.
            env={k:v for k,v in os.environ.items() if not k.upper().startswith(('TUNNEL_','CLOUDFLARED_'))}
            env['TUNNEL_TOKEN']=token
            args=[str(path),'tunnel','--config',str(config),'--no-autoupdate','--metrics',
                  '127.0.0.1:'+str(self.metrics),'run']
            self.process=subprocess.Popen(args,env=env,cwd=self.root,stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,shell=False,
                  creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            self.last_error=False

    def stop(self,forget=False):
        with self.lock:
            process=self.process
            if process is not None and process.poll() is None:
                process.terminate()
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
            self.process=None
            if forget:self.secret.unlink(missing_ok=True);self.config.unlink(missing_ok=True)


def verify_trial_transport(remote, timeout=30):
    """Do not mark a signed trial ready until its opted-in transport returns.

    Locally managed connector readiness is only a loopback metrics check, not
    proof of public authentication. External connectors remain independently
    managed; for them this checks the authenticated origin only.
    """
    import time
    host, expires, _, resume, _, _ = remote.config()
    if remote.listener_error or remote.tunnel.last_error:
        raise RuntimeError("远程入口恢复失败，停止候选版本启动")
    if not host or expires <= time.time():
        return
    if not resume or remote.http is None or remote.verifier is None:
        raise RuntimeError("已授权远程入口未恢复，停止候选版本启动")
    settings = remote.tunnel.settings()
    if not settings:
        return
    if not settings.get("resume") or not remote.tunnel.secret.is_file():
        raise RuntimeError("专用连接器未配置重启恢复，停止候选版本启动")
    deadline = time.monotonic() + timeout
    while True:
        status = remote.tunnel.status()
        if status["edge_connected"] and status["process_running"] and not status["error"]:
            return
        if status["error"] or not status["process_running"] or time.monotonic() >= deadline:
            raise RuntimeError("专用连接器未恢复边缘连接，停止候选版本启动")
        time.sleep(.25)
