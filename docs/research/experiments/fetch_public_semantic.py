"""Explicit download of one six-file public synthetic CPU model, never on startup.

Fixed remote revision and SHA-256, no model discovery, token, provider or user data.
Destination must be a new directory in a disposable test environment.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import ssl
import time
from urllib.request import urlopen

from cognitive_os.file_semantic import ARTIFACTS,REVISION,verified_artifacts
from cognitive_os.vault_candidate import plain

BASE="https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    root=args.destination.absolute()
    plain(root.parent)
    root.mkdir(mode=0o700)
    context=ssl.create_default_context(cafile=os.environ.get("REQUESTS_CA_BUNDLE"))
    for name,(size,digest) in ARTIFACTS.items():
        target=root/name
        staged=target.with_suffix(target.suffix+".part")
        deadline=time.monotonic()+300
        sha=hashlib.sha256()
        total=0
        try:
            with urlopen(BASE+REVISION+"/"+name,timeout=45,context=context) as response, staged.open("xb") as out:
                while data:=response.read(1<<20):
                    total+=len(data)
                    if total>size or time.monotonic()>deadline:
                        raise ValueError("artifact download budget exceeded")
                    sha.update(data)
                    out.write(data)
                out.flush()
                os.fsync(out.fileno())
            if total!=size or sha.hexdigest()!=digest:
                raise ValueError("artifact integrity")
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
    verified_artifacts(root)
    print(json.dumps({"revision":REVISION,"files":len(ARTIFACTS),
                      "bytes":sum(size for size,_ in ARTIFACTS.values()),"verified":True}))


if __name__=="__main__":
    main()
