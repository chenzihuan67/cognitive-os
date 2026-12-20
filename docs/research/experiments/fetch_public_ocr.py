"""Explicit pinned public tessdata_fast acquisition; not an app startup hook."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import ssl
from urllib.request import urlopen

from cognitive_os.ocr_worker import DATA,REVISION,checked_data
from cognitive_os.vault_candidate import plain

BASE="https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    root=args.destination.absolute()
    plain(root.parent)
    root.mkdir(mode=0o700)
    context=ssl.create_default_context(cafile=os.environ.get("REQUESTS_CA_BUNDLE"))
    for language,(size,digest) in DATA.items():
        name=language+".traineddata"
        p=root/name
        with urlopen(BASE+REVISION+"/"+name,timeout=30,context=context) as request:
            body=request.read(size+1)
        if len(body)!=size or hashlib.sha256(body).hexdigest()!=digest:
            raise ValueError("public OCR data integrity failure")
        with p.open("xb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
    checked_data(root)
    print(json.dumps({"revision":REVISION,"languages":sorted(DATA),
                      "verified":True,"bytes":sum(x[0] for x in DATA.values())}))


if __name__=="__main__":
    main()
