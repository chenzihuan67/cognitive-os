"""Opt-in owner observation of an already running disposable Ollama. GET only."""
import argparse
import json
import platform
import re
import sys

from ..studio_tools import api, require


def observe(expected_digest):
    require(re.fullmatch("[0-9a-f]{64}",expected_digest), "expected SHA-256")
    version = api("/api/version")["version"]
    require(re.fullmatch("[0-9a-zA-Z.+-]{1,48}",version),"invalid version")
    rows = api("/api/ps")["models"]
    require(isinstance(rows,list),"invalid model inventory")
    report = dict(os=platform.system(),release=platform.release(),python=platform.python_version(),
                  ollama=version,qualified=False,loaded_count=len(rows),context_length=None,
                  model_vram_bytes=None,model_digest=None)
    if not rows:
        return dict(report,state="no_resident_model")
    if len(rows)!=1 or rows[0].get("digest")!=expected_digest:
        return dict(report,state="unexpected_residency")
    row = rows[0]
    context = row.get("context_length")
    memory = row.get("size_vram")
    if type(memory) is int and memory>=0:
        report["model_vram_bytes"] = memory
    report["model_digest"] = expected_digest
    if type(context) is not int or context<1:
        return dict(report,state="effective_context_unknown")
    report["context_length"] = context
    return dict(report,state="context_floor_only" if context>=64000 else "below_floor")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-model-sha256",required=True)
    args = parser.parse_args()
    try:
        report = observe(args.isolated_model_sha256)
    except Exception:
        sys.exit("Observation unavailable. No model action taken.")
    print(json.dumps(report))
    sys.exit(0 if report["state"]=="context_floor_only" else 2)
