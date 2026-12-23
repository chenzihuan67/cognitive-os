"""Sign only the exact explicitly requested, released PR #6 head; never execute its code."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile
from io import BytesIO

REPO = "chenzihuan67/cognitive-os"
CANDIDATE = "work/oss-adoption-20261220"
COORD = "coordination/cognitive-os-writer"
SHA = re.compile(r"[a-f0-9]{40}\Z")
SEED = re.compile(r"[a-f0-9]{64}\Z")
PINNED_URL = "https://github.com/" + REPO + ".git"

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

def git(repo, *args):
    return subprocess.check_output(["git", "--git-dir", str(repo), *args], stderr=subprocess.PIPE)

def check_request(request, claim, candidate):
    if set(request) != {"schema", "commit"} or request["schema"] != "cognitive-os-ship-request:1":
        raise ValueError("Invalid release request")
    commit = request["commit"]
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise ValueError("No valid release requested")
    if (claim.get("schema") != "cognitive-os-single-writer:1" or claim.get("state") != "RELEASED"
            or claim.get("pr") != 6 or claim.get("candidateBranch") != CANDIDATE
            or claim.get("candidateHead") != commit or candidate != commit):
        raise ValueError("Released CAS candidate does not match requested commit")
    return commit

def sign(repo, commit, out, seed):
    if not SHA.fullmatch(commit) or not SEED.fullmatch(seed):
        raise ValueError("Invalid signing input")
    tree = git(repo, "rev-parse", commit + "^{tree}").decode().strip()
    archive = git(repo, "archive", "--format=zip", commit)
    if not archive or len(archive) > 8 << 20:
        raise ValueError("Archive exceeds the existing Ship transport limit")
    with ZipFile(BytesIO(archive)) as bundle:
        if "cognitive_os/ship.py" not in bundle.namelist():
            raise ValueError("Missing Ship entry")
    manifest = canonical(dict(repository=REPO, commit=commit, tree=tree,
        sha256=hashlib.sha256(archive).hexdigest(), size=len(archive), state_contract="ship-v1"))
    out.mkdir(parents=True, exist_ok=False)
    (out / "release.json").write_bytes(manifest)
    (out / "release.zip").write_bytes(archive)
    # RFC 8410 PKCS#8 representation of a 32-byte Ed25519 private seed.
    with tempfile.TemporaryDirectory() as tmp:
        key=Path(tmp)/"sign.der"
        with os.fdopen(os.open(key, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600),"wb") as stream:
            stream.write(bytes.fromhex("302e020100300506032b657004220420"+seed))
        subprocess.run(["openssl","pkeyutl","-sign","-rawin","-keyform","DER","-inkey",str(key),
                        "-in",str(out/"release.json"),"-out",str(out/"release.sig")],check=True,
                        env={k:v for k,v in os.environ.items() if k!="COGNITIVE_SHIP_SIGNING_SEED"})
    if (out/"release.sig").stat().st_size != 64:
        raise ValueError("Unexpected signature")
    return tree

def main():
    request = json.loads(Path(sys.argv[1]).read_bytes())
    out = Path(sys.argv[2]).absolute()
    # Fetch without checkout, hooks, candidate imports or candidate workflows.
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)/"source.git"
        subprocess.run(["git","init","--bare",str(repo)],check=True,stdout=subprocess.DEVNULL)
        git(repo,"fetch","--no-tags","--depth=1",PINNED_URL,
            "refs/heads/"+CANDIDATE+":refs/heads/candidate",
            "refs/heads/"+COORD+":refs/heads/coord")
        claim=json.loads(git(repo,"show","refs/heads/coord:COGNITIVE-OS-WRITER-CLAIM.json"))
        head=git(repo,"rev-parse","refs/heads/candidate").decode().strip()
        commit=check_request(request,claim,head)
        seed=os.environ.pop("COGNITIVE_SHIP_SIGNING_SEED","")
        tree=sign(repo,commit,out,seed)
        print("Signed released candidate:",commit,"tree:",tree)

if __name__=="__main__":
    main()
