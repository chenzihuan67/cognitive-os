"""Reproducible synthetic probe, compatible with da793a6 and the new branch.

Run with PYTHONPATH pointing to the checked-out version under test.
No actual model weights, existing instance, provider, or user file is read.
"""
import argparse
import json
from pathlib import Path
import tempfile
import time
import tracemalloc
from unittest.mock import patch

from cognitive_os import file_cli,model_assets as ma
from cognitive_os.studio import Studio
from init_instance import initialize


def wait(manager):
    deadline=time.monotonic()+90
    while manager.status().get("state")=="busy":
        if time.monotonic()>deadline:
            raise RuntimeError("probe timed out")
        time.sleep(.005)
    return manager.status()


def import_one(manager,path):
    with patch.object(ma,"pick",return_value=[path]):
        manager.start("files")
        selected=wait(manager)
    assert selected["state"]=="ready",selected
    original=manager.transfer
    staged=0
    def instrument(path,identity,target=None,count=True):
        nonlocal staged
        digest=original(path,identity,target,count)
        if target is not None:
            staged+=target.tell()
        return digest
    with patch.object(manager,"transfer",instrument):
        start=time.perf_counter()
        manager.start("import",token=selected["token"])
        job=wait(manager)
        duration=time.perf_counter()-start
    assert job["state"]=="done",job
    return {"staged_logical_bytes":staged,"duration_ms":round(duration*1000,2),
            "added":job["added"],"duplicate":job["duplicates"]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-current",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as name:
        root=Path(name)
        app=Studio(initialize(root/"demo"))
        manager=ma.Assets(app.path.parent,app)
        source=root/"synthetic.gguf"
        with source.open("wb") as out:
            for _ in range(64):
                out.write(b"GGUF"+b"x"*((1<<20)-4))
        first=import_one(manager,source)
        repeats=[import_one(manager,source) for _ in range(3)]
        asset={"first":first,"repeats":repeats,"unique_logical_bytes":manager.page()["size"],
               "physical_bytes_not_measured":True}
        lab=root/"butler-files-lab-probe"
        file_cli.create(lab)
        with (lab/"inbox"/"large.txt").open("wb") as out:
            for _ in range(8192):
                out.write(b"canary "+b"x"*1015+b"\n")
        try:
            ingested=file_cli.ingest(lab,"large",stream_text=True)
        except TypeError:
            try:
                file_cli.ingest(lab,"large")
            except ValueError:
                stream={"supported":False,"legacy_large_text_refused":True}
            else:
                raise AssertionError("unexpected legacy acceptance")
        else:
            ids=[r["occurrence"] for r in ingested["files"]]
            tracemalloc.start()
            start=time.perf_counter()
            try:
                result=file_cli.search(lab,ids,"canary",stream_text=True)
                _,peak=tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            stream={"supported":True,"duration_ms":round((time.perf_counter()-start)*1000,2),
                    "peak_python_traced_bytes":peak,"verified_bytes":result["verified_bytes"],
                    "matched_lines":result["matched_units"],"returned_hits":len(result["hits"])}
    if args.expect_current:
        assert first["staged_logical_bytes"]==64<<20 and asset["unique_logical_bytes"]==64<<20
        assert all(r["staged_logical_bytes"]==0 and r["duplicate"]==1 for r in repeats)
        assert stream["supported"] and stream["matched_lines"]==8192 and stream["returned_hits"]==5
        assert stream["verified_bytes"]==8380416 and stream["peak_python_traced_bytes"]<2<<20
    print(json.dumps({"asset":asset,"stream":stream},sort_keys=True))


if __name__=="__main__":
    main()
