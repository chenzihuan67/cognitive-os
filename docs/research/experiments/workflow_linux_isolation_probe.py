"""Opt-in synthetic Bubblewrap+unshare qualification on a permitted Linux test host.

Run with the isolated workflow-lab venv. Never mount a private instance or HOME.
A rejection is a failed qualification, not a reason to weaken host protections.
"""
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile


def sandbox_base():
    if sys.platform!="linux" or sys.prefix==sys.base_prefix:
        raise RuntimeError("requires Linux and its disposable workflow lab venv")
    if not shutil.which("bwrap") or not shutil.which("unshare"):
        raise RuntimeError("requires installed Bubblewrap and unshare")
    root=Path(__file__).resolve().parents[3]
    venv=Path(sys.prefix).resolve()
    runtime=Path(sys.executable).resolve().parent.parent
    if not Path(venv/"bin/python").exists() or not runtime.is_dir():
        raise RuntimeError("unsupported venv")
    # Use parent user+net namespace rather than asking bwrap to configure loopback.
    # No private mounts, host root, home, network socket or inherited environment.
    base=["unshare","--user","--map-root-user","--net","bwrap","--unshare-user","--unshare-pid",
          "--unshare-ipc","--unshare-uts","--unshare-cgroup-try","--die-with-parent","--new-session",
          "--clearenv","--ro-bind","/usr","/usr","--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
          "--symlink","usr/bin","/bin","--ro-bind",str(runtime),str(runtime),"--ro-bind",str(venv),"/venv",
          "--ro-bind",str(root/"cognitive_os"),"/lab/src/cognitive-os/cognitive_os",
          "--ro-bind",str(root/"init_instance.py"),"/lab/src/cognitive-os/init_instance.py",
          "--ro-bind",str(root/"check_instance.py"),"/lab/src/cognitive-os/check_instance.py","--ro-bind",
          str(root/"docs/research/experiments"),"/lab/src/cognitive-os/docs/research/experiments","--proc","/proc","--dev","/dev",
          "--tmpfs","/tmp","--dir","/home","--chdir","/lab/src/cognitive-os","--setenv","PATH","/venv/bin:/usr/bin",
          "--setenv","HOME","/home","--setenv","PYTHONUTF8","1","--setenv","PYTHONDONTWRITEBYTECODE","1",
          "--setenv","LANGGRAPH_STRICT_MSGPACK","true","--setenv","LANGSMITH_TRACING","false","/venv/bin/python"]
    return root,base


def run():
    root,base=sandbox_base()
    guard="""import json,sys,pathlib,socket
canary=pathlib.Path(sys.argv[1]); target=pathlib.Path('/lab/src/cognitive-os/cognitive_os/ISOLATION-CANARY')
read_denied=not canary.exists()
try: target.write_text('synthetic'); write_denied=False
except OSError: write_denied=True
with socket.socket() as s:
 s.settimeout(2)
 try: s.connect(('127.0.0.1',int(sys.argv[2]))); network_denied=False
 except OSError: network_denied=True
pathlib.Path('/tmp/ok').write_text('synthetic'); tmp_write=pathlib.Path('/tmp/ok').read_text()=='synthetic'
result=dict(host_synthetic_canary_not_visible=read_denied,code_write_denied=write_denied,host_loopback_listener_unreachable=network_denied,isolated_tmp_write_works=tmp_write)
print(json.dumps(result)); assert all(result.values())
"""
    with tempfile.TemporaryDirectory(prefix="workflow-isolation-canary-") as tmp,socket.socket() as listener:
        sentinel=Path(tmp)/"canary.txt"
        sentinel.write_text("synthetic canary",encoding="utf8")
        listener.bind(("127.0.0.1",0)); listener.listen(1)
        result=subprocess.run([*base,"-c",guard,str(sentinel),str(listener.getsockname()[1])],
                              check=True,capture_output=True,text=True,timeout=20)
        boundary=json.loads(result.stdout)
        assert all(boundary.values()) and not (root/"cognitive_os/ISOLATION-CANARY").exists()
    result=subprocess.run([*base,"docs/research/experiments/file_workflow_probe.py"],
                          check=True,capture_output=True,text=True,timeout=180)
    return {"suite":"workflow-linux-isolation-probe:1","synthetic":True,
            "bubblewrap_version":subprocess.check_output(["bwrap","--version"],text=True).strip(),
            "boundary_checks":boundary,"process_probe":json.loads(result.stdout),
            "production_approved":False,"complete_os_isolation_verified":False}


if __name__=="__main__":
    print(json.dumps(run()))
