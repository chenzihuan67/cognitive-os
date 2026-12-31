"""Compare CPython capture with bounded worker transport on public synthetic output."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tracemalloc

from cognitive_os.worker_transport import run_worker, WorkerTransportError

SIZE=32<<20
LIMIT=2_000_000
CODE="import os; b=b'x'*32768\nfor _ in range(1024): os.write(1,b)"


def measured(function):
    tracemalloc.start()
    start=time.monotonic()
    try:
        result=function()
        _,peak=tracemalloc.get_traced_memory()
        return result|{"python_parent_peak_bytes":peak,"seconds":round(time.monotonic()-start,3)}
    finally:
        tracemalloc.stop()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        command=[sys.executable,"-I","-c",CODE]
        def capture():
            p=subprocess.run(command,cwd=directory,input=b"",capture_output=True,timeout=20)
            assert p.returncode==0 and len(p.stdout)==SIZE
            return {"received_bytes":len(p.stdout)}
        def bounded():
            try:
                run_worker(command,cwd=directory,env=None,input=b"",timeout=20,stdout_limit=LIMIT)
            except WorkerTransportError as exc:
                assert str(exc)=="worker output budget exceeded"
                return {"rejected":True,"configured_stdout_bytes":LIMIT}
            raise AssertionError("unexpected oversized output acceptance")
        report={"fixture":"32 MiB synthetic stdout; no private data",
                "capture":measured(capture),"bounded":measured(bounded)}
        assert report["bounded"]["python_parent_peak_bytes"]<4*1024*1024,report
        assert report["capture"]["python_parent_peak_bytes"]>=SIZE,report
        out=json.dumps(report,indent=2)+"\n"
        if args.output: args.output.write_text(out,encoding="utf-8")
        print(out,end="")


if __name__=="__main__":
    main()
