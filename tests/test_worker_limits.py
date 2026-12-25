import json
import subprocess
import sys
import unittest

from cognitive_os.file_parsers import worker_extract
from cognitive_os.worker_limits import MEMORY_BYTES


class WorkerLimitRegression(unittest.TestCase):
    def test_parser_worker_still_reads_bounded_text(self):
        self.assertEqual(worker_extract("txt",b"Cedar\n"),[{"location":{"line":1},"text":"Cedar"}])


@unittest.skipUnless(sys.platform=="win32","actual Windows Job Object required")
class WindowsNativeJob(unittest.TestCase):
    def run_child(self,code,timeout=20):
        return subprocess.run([sys.executable,"-c",code],capture_output=True,text=True,timeout=timeout)

    def test_job_membership_memory_and_child_creation_limits(self):
        code="""import ctypes as c,json,subprocess,sys
from cognitive_os.worker_limits import apply_windows_job
limits=apply_windows_job()
k=c.WinDLL('kernel32',use_last_error=True)
k.VirtualAlloc.argtypes=[c.c_void_p,c.c_size_t,c.c_ulong,c.c_ulong]
k.VirtualAlloc.restype=c.c_void_p
k.VirtualFree.argtypes=[c.c_void_p,c.c_size_t,c.c_ulong]
k.VirtualFree.restype=c.c_int
# Commit above the hard job limit: do not touch or retain the mapping if unexpectedly allowed.
address=k.VirtualAlloc(None,limits['process_commit_bytes']+64*1024*1024,0x3000,0x04)
memory_denied=not address
if address: k.VirtualFree(address,0,0x8000)
try:
    child=subprocess.run([sys.executable,'-c',"print('unexpected child')"],capture_output=True,text=True,timeout=5)
    child_denied=child.returncode!=0 and not child.stdout
except OSError:
    child_denied=True
print(json.dumps({'limits':limits,'oversized_commit_denied':memory_denied,'child_process_denied':child_denied}),flush=True)
assert memory_denied and child_denied
"""
        result=self.run_child(code)
        self.assertEqual(result.returncode,0,result.stderr)
        data=json.loads(result.stdout)
        self.assertTrue(data["limits"]["job_assigned"])
        self.assertEqual(data["limits"]["process_commit_bytes"],MEMORY_BYTES)
        self.assertEqual(data["limits"]["job_commit_bytes"],MEMORY_BYTES)
        self.assertEqual(data["limits"]["active_processes"],1)
        self.assertTrue(data["oversized_commit_denied"] and data["child_process_denied"])

    def test_job_cpu_limit_terminates_synthetic_worker(self):
        result=self.run_child("""from cognitive_os.worker_limits import apply_windows_job
apply_windows_job(cpu_seconds=1)
print("job ready",flush=True)
while True: pass
""",timeout=10)
        self.assertIn("job ready",result.stdout)
        self.assertNotEqual(result.returncode,0)
