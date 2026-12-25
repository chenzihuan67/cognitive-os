"""Owner-only free gateway provisioning using official Wrangler. No repo secrets."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption, PublicFormat

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id",required=True,help="Verified PERSONAL Cloudflare account ID")
    parser.add_argument("--public-key",type=Path,required=True,help="New local public-key PEM path outside repository")
    args=parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{32}",args.account_id): parser.error("invalid account ID")
    if args.public_key.exists(): parser.error("public-key file already exists; use a new path for rotation")
    wrangler=shutil.which("wrangler") or shutil.which("wrangler.cmd")
    if not wrangler: parser.error("install/login to official Wrangler first; no automatic installation")
    print("Target: PERSONAL Cloudflare account",args.account_id,"/ Worker cognitive-os")
    print("This rotates the two gateway possession credentials; it does not change app accounts, original data or billing.")
    if input("Type cognitive-os to confirm the verified target: ").strip()!="cognitive-os": return 1
    private=ec.generate_private_key(ec.SECP256R1())
    public=private.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo)
    signing=base64.b64encode(private.private_bytes(Encoding.DER,PrivateFormat.PKCS8,NoEncryption())).decode()
    aud=secrets.token_hex(32)
    entries=[]; passwords={}
    for name in ("owner","handoff"):
        secret=secrets.token_urlsafe(32)
        passwords[name]=secret
        entries.append({"username":name,"sha256":hashlib.sha256(secret.encode()).hexdigest(),"identity":"service:domainless-"+name})
    values={"GATEWAY_MODE":"pinned-v1","GATEWAY_AUD":aud,"GATEWAY_SIGNING_KEY":signing,"GATEWAY_IDENTITIES":json.dumps(entries,separators=(",",":"))}
    args.public_key.parent.mkdir(parents=True,exist_ok=True)
    with args.public_key.open("xb") as f: f.write(public)
    print("Save the following random credentials in your PERSONAL password manager. Do not paste into chat or GitHub.")
    for name,secret in passwords.items(): print("Gateway",name,":",secret)
    print("Origin team: cognitive-local-gateway\nOrigin audience:",aud)
    print("Origin public key:",args.public_key.resolve())
    print("App identity mapping: service:domainless-owner / service:domainless-handoff")
    env=dict(os.environ,CLOUDFLARE_ACCOUNT_ID=args.account_id)
    # Isolated cwd avoids picking up another project's Wrangler config.
    with tempfile.TemporaryDirectory() as d:
        result=subprocess.run([wrangler,"secret","bulk","--name","cognitive-os"],
            input=json.dumps(values),text=True,env=env,cwd=d,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if result.returncode:
        print("Wrangler returned failure. Cloud application state may be ambiguous; inspect dashboard before retrying. Keep this public key and credentials for verification.")
        return 2
    print("Wrangler accepted the secret update; verify external challenge and origin before enabling remote entry.")
    print('In the SAME CMD window before starting the existing app, set:')
    print('set "COGNITIVE_GATEWAY_PUBLIC_KEY_FILE='+str(args.public_key.resolve())+'"')
    return 0

if __name__=="__main__":
    raise SystemExit(main())
