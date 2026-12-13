from tempfile import TemporaryDirectory
from pathlib import Path
from time import perf_counter,process_time
from resource import getrusage,RUSAGE_SELF
from cognitive_os.vault_cli import opened
from init_instance import initialize
import sys
def measure(name,fn):
    a,b=perf_counter(),process_time()
    fn()
    print(name,round(perf_counter()-a,3),round(process_time()-b,3),getrusage(RUSAGE_SELF).ru_maxrss,flush=True)
with TemporaryDirectory() as t:
    root=Path(t)
    config=initialize(root/'instance')
    source=root/'source'
    source.mkdir()
    for i in range(10000):
        (source/f'{i}.txt').write_bytes(str(i%5000).encode().ljust(4096,b'x'))
    with (source/'large.bin').open('wb') as f:
        for i in range(256):f.write(bytes([i])*1048576)
    with opened(config) as v:
        measure('ingest',lambda:v.ingest('bulk','private',source))
        measure('verify',lambda:v.verify('bulk'))
        measure('notes',lambda:[v.note('method','n',i) for i in range(10000)])
        measure('history',v.history)
        measure('backup',lambda:v.backup(root/'backup'))
    if len(sys.argv)>1:
        from cognitive_os.instance_archive import build
        anchors=[]
        measure('cold',lambda:anchors.append(build(config.parent,root/'cold')))
        measure('restore',lambda:build(root/'cold',root/'restore',anchors[0]))
        print('bytes',sum(p.stat().st_size for p in config.parent.rglob('*') if p.is_file()))
