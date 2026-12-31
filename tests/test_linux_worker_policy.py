"""Real Linux kernel filter differential; loopback socket creation only."""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform.startswith("linux"),"actual Linux seccomp filter required")
class LinuxWorkerPolicyTests(unittest.TestCase):
    def test_native_filter_differential_and_thread_inheritance(self):
        code = r"""
import ctypes,errno,json,os,socket,subprocess,sys,tempfile,threading
from cognitive_os.worker_limits import apply_worker_limits
def socket_open(family):
    with socket.socket(family,socket.SOCK_STREAM): pass
def socket_pair():
    a,b=socket.socketpair(); a.close(); b.close()
def child():
    subprocess.run([sys.executable,'-I','-c','pass'],check=True,timeout=5)
# Actual unfiltered (inherited host restrictions remain) positive controls.
socket_open(socket.AF_INET)
socket_open(socket.AF_INET6)
socket_pair()
child()
go=threading.Event()
preexisting={}
def old_thread():
    go.wait(10)
    try: socket_open(socket.AF_INET)
    except OSError as exc: preexisting["existing_thread_socket_denied"]=exc.errno==errno.EPERM
    else: preexisting["existing_thread_socket_denied"]=False
old=threading.Thread(target=old_thread);old.start()
canary=tempfile.TemporaryDirectory()
path=os.path.join(canary.name,"synthetic.txt")
with open(path,"w") as f: f.write("public synthetic canary")
receipt=apply_worker_limits()
go.set(); old.join(3)
assert not old.is_alive()
def denied(function):
    try: function()
    except OSError as exc: return exc.errno == errno.EPERM
    return False
def fork():
    pid=os.fork()
    if pid==0: os._exit(0)
    os.waitpid(pid,0)
def execute():
    os.execve(sys.executable,[sys.executable,'-c','raise SystemExit(99)'],{})
libc=ctypes.CDLL(None,use_errno=True)
libc.syscall.restype=ctypes.c_long
def io_uring():
    result=libc.syscall(425,0,0)
    if result<0: raise OSError(ctypes.get_errno(),'io_uring unavailable')
    os.close(result)
checks=preexisting|{'ipv4_denied':denied(lambda:socket_open(socket.AF_INET)),
        'ipv6_denied':denied(lambda:socket_open(socket.AF_INET6)),
        'unix_denied':denied(lambda:socket_open(socket.AF_UNIX)),
        'socketpair_denied':denied(socket_pair),
        'io_uring_denied':denied(io_uring),
        'fork_denied':denied(fork),'spawn_denied':denied(child),'exec_denied':denied(execute)}
def thread():
    checks['thread_socket_denied']=denied(lambda:socket_open(socket.AF_INET))
    checks['thread_ran']=True
worker=threading.Thread(target=thread);worker.start();worker.join(3)
assert not worker.is_alive()
# A syscall filter is intentionally not a filesystem sandbox.
with open(path) as f: readable=f.read()=="public synthetic canary"
canary.cleanup()
print(json.dumps({'receipt':receipt,'checks':checks,'unrestricted_filesystem_canary_readable':readable}),flush=True)
"""
        process = subprocess.run([sys.executable,"-c",code],capture_output=True,timeout=20,text=True)
        self.assertEqual(process.returncode,0,process.stderr)
        data = json.loads(process.stdout)
        self.assertTrue(data["receipt"]["filter_loaded"])
        self.assertTrue(data["receipt"]["no_new_privileges"])
        self.assertFalse(data["receipt"]["os_isolation_verified"])
        self.assertEqual(len(data["checks"]),11)
        self.assertTrue(data["unrestricted_filesystem_canary_readable"])
        self.assertTrue(all(data["checks"].values()),data)

    def test_library_unavailable_fails_closed(self):
        from cognitive_os.linux_worker_policy import apply_linux_policy
        with patch("cognitive_os.linux_worker_policy._load",side_effect=OSError("no library")):
            with self.assertRaises(OSError):
                apply_linux_policy()
