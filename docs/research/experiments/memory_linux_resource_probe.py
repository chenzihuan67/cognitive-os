"""Opt-in Linux resource/cancellation probe on the existing synthetic sandbox.

Per-process limits are inherited, not aggregate tenant quotas. Uses only
disposable data and approved host namespace facilities; no private mounts.
"""
import json
from pathlib import Path
import select
import shutil
import subprocess
import sys
from time import monotonic

from workflow_linux_isolation_probe import sandbox_base

# Bound each process. No aggregate cgroup quota is claimed.
ADDRESS = 1536 * 1024 * 1024
FILE = 16 * 1024 * 1024
FDS = 256
LIMITS = {"address_space_bytes":[ADDRESS,ADDRESS],"file_size_bytes":[FILE,FILE],
          "open_files":[FDS,FDS],"cpu_seconds":[20,21]}

GUARD = """import errno,json,mmap,os,resource,signal,subprocess,sys,tempfile
limits=json.loads(sys.argv[1])
actual={key:list(resource.getrlimit(resource_id)) for key,resource_id in
 [('address_space_bytes',resource.RLIMIT_AS),('file_size_bytes',resource.RLIMIT_FSIZE),
  ('open_files',resource.RLIMIT_NOFILE),('cpu_seconds',resource.RLIMIT_CPU)]}
assert actual==limits
try:
    mapping=mmap.mmap(-1,limits['address_space_bytes'][1]+1)
except OSError as e:
    as_denied=e.errno==errno.ENOMEM
else:
    mapping.close();as_denied=False
descriptors=[]
try:
    for i in range(limits['open_files'][1]+1):
        descriptors.append(os.open('/dev/null',os.O_RDONLY))
except OSError as e:
    fd_denied=e.errno==errno.EMFILE
else:
    fd_denied=False
finally:
    for descriptor in descriptors: os.close(descriptor)
with tempfile.TemporaryFile() as f:
    try:
        os.ftruncate(f.fileno(),limits['file_size_bytes'][1]+1)
    except OSError as e:
        file_denied=e.errno==errno.EFBIG
    else:
        file_denied=False
try:
    resource.setrlimit(resource.RLIMIT_AS,(limits['address_space_bytes'][1]+1,)*2)
except (ValueError,OSError):
    hard_raise_denied=True
else:
    hard_raise_denied=False
# Run bounded synthetic CPU work in a child; hard limit stops it without host resource contention.
child=subprocess.run([sys.executable,'-c','import resource; resource.setrlimit(resource.RLIMIT_CPU,(1,2)); exec("while True: pass")'],
                     timeout=6,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
cpu_denied=child.returncode in (-signal.SIGXCPU,-signal.SIGKILL)
result={'limits_inherited':actual,'oversized_virtual_mapping_denied':as_denied,'descriptor_exhaustion_denied':fd_denied,
        'oversized_file_denied':file_denied,'hard_limit_raise_denied':hard_raise_denied,'cpu_child_terminated':cpu_denied}
print(json.dumps(result)); assert all(v for k,v in result.items() if k!='limits_inherited')
"""


def run():
    root,base=sandbox_base()
    if not shutil.which("prlimit"):
        raise RuntimeError("requires installed util-linux prlimit")
    # Invoke prlimit inside the isolated namespace before Python: both Python and
    # descendants inherit these ceilings. Existing parser limits can be lower.
    command=base[:-1]+["/usr/bin/prlimit",f"--as={ADDRESS}:{ADDRESS}",
                      f"--fsize={FILE}:{FILE}",f"--nofile={FDS}:{FDS}","--cpu=20:21","--",base[-1]]
    guard=subprocess.run([*command,"-c",GUARD,json.dumps(LIMITS)],check=True,capture_output=True,text=True,timeout=20)
    result=subprocess.run([*command,"-m","cognitive_os.butler.memory_agent_candidate"],
                          check=True,capture_output=True,text=True,timeout=120)
    # Kill the sandbox's outer process after a synthetic descendant inherits its
    # stdout. Closing the inherited pipe within the deadline tests cleanup of
    # this observed descendant, not every possible adversarial fork pattern.
    code=("import subprocess,sys,time; "
          "subprocess.Popen([sys.executable,'-c','import time; time.sleep(15)']); "
          "print('ready',flush=True); time.sleep(15)")
    with subprocess.Popen([*command,"-c",code],stdout=subprocess.PIPE,stderr=subprocess.PIPE) as process:
        start=monotonic()
        try:
            assert select.select([process.stdout],[],[],5)[0] and process.stdout.readline()==b"ready\n"
            process.kill()
            output,errors=process.communicate(timeout=5)
            cancelled=(monotonic()-start)<10
        finally:
            if process.poll() is None:
                process.kill()
            # Child sleep is bounded even when the cleanup assertion fails.
            process.communicate(timeout=20)
    assert cancelled
    return {"suite":"memory-linux-resource-probe:1","synthetic":True,
            "resource_checks":json.loads(guard.stdout),"memory_probe":json.loads(result.stdout),
            "observed_descendant_pipe_closed_after_cancel":cancelled,
            "aggregate_quota_verified":False,"cgroup_fs_available":Path("/sys/fs/cgroup").exists(),
            "complete_os_isolation_verified":False,"production_approved":False}


if __name__=="__main__":
    print(json.dumps(run()))
