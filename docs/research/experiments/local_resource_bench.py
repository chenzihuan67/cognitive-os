"""Actual upstream llama-bench CPU resource/throughput probe, only pinned public weights.

Linux CPU process RSS is not whole-system available memory, GPU memory or a
measured admission profile. No real private artifacts are accepted or recorded.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import tempfile
from time import monotonic, sleep

from local_model_probe import ARCHIVE_SHA, MODEL, PUBLIC_MODELS, check_hash, require


def bench(archive, weights, model, prefill_sizes):
    require(sys.platform.startswith("linux") and platform.machine()=="x86_64","Linux x86-64 CPU only")
    check_hash(archive, ARCHIVE_SHA)
    check_hash(weights, PUBLIC_MODELS[model])
    rows=[]
    with tempfile.TemporaryDirectory(prefix="public-resource-bench-") as temp:
        root=Path(temp)
        with tarfile.open(archive) as tar:
            tar.extractall(root,filter="data")
        exe=root/"llama-b13541"/"llama-bench"
        home=root/"home"
        home.mkdir()
        env={"PATH":"/usr/bin:/bin","HOME":str(home),"LANG":"C.UTF-8"}
        for prefill in prefill_sizes:
            for repeat in range(3):
                start=monotonic()
                # Upstream bench deliberately generates synthetic tokens, not
                # semantic answers; use a new process and real OS RSS high-water.
                with (root/"output.json").open("wb") as out,(root/"error.log").open("wb") as err:
                    proc=subprocess.Popen([str(exe),"-m",str(weights),"--offline","-ngl","0","-t","4",
                                           "-pg",f"{prefill},32","-p","0","-n","0","-r","1","-o","json"],
                                           env=env,cwd=root,stdout=out,stderr=err)
                    try:
                        while True:
                            pid,status,usage=os.wait4(proc.pid,os.WNOHANG)
                            if pid:
                                proc.returncode=os.waitstatus_to_exitcode(status)
                                break
                            if monotonic()-start>120:
                                raise TimeoutError("public benchmark deadline")
                            sleep(.05)
                    finally:
                        if proc.returncode is None:
                            proc.kill()
                            proc.wait(timeout=10)
                require(proc.returncode==0,"public benchmark exited unsuccessfully")
                result=json.loads((root/"output.json").read_text())
                require(len(result)==1,"unexpected bench result count")
                r=result[0]
                require(r["build_number"]==13541 and r["n_gpu_layers"]==0 and r["n_threads"]==4 and
                        r["n_prompt"]==prefill and r["n_gen"]==32 and len(r["samples_ns"])==1,
                        "unexpected bench settings")
                item={"prefill_tokens":prefill,"generation_tokens":32,"repeat":repeat+1,
                      "combined_tokens_per_second":r["avg_ts"],"bench_seconds":r["avg_ns"]/1e9,
                      "whole_process_wall_seconds":round(monotonic()-start,3),
                      "process_peak_rss_bytes":usage.ru_maxrss*1024}
                rows.append(item)
                print(json.dumps(item),file=sys.stderr,flush=True)
    return {"suite":"public-cpu-resource-bench:1","model":model,"public_sha256":PUBLIC_MODELS[model],
            "runner":"llama.cpp b13541","actual":True,"synthetic_tokens":True,"threads":4,"gpu_layers":0,
            "cases":rows,"host_ram_delta_measured":False,"gpu_peak_measured":False,
            "admission_profile_qualified":False,"model_qualified":False,"production_approved":False}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=lambda x:Path(x).resolve())
    p.add_argument("weights",type=lambda x:Path(x).resolve())
    p.add_argument("--public-model",choices=tuple(PUBLIC_MODELS),default=MODEL)
    p.add_argument("--prefill",choices=(512,2048,8192),type=int,action="append",required=True)
    a=p.parse_args()
    print(json.dumps(bench(a.archive,a.weights,a.public_model,a.prefill)))
