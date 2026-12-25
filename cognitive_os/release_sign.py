"""Local-only signing helper for the owner-reviewed public Git candidate.

The private key is an encrypted PEM chosen by the owner outside the checkout.
The helper never uploads a key or artifact; the returned three public files
can be submitted through the remote control page.
"""
import argparse
from getpass import getpass
import hashlib
from pathlib import Path
import re
import subprocess
from .ship_update import canonical,REPOSITORY,MAX_ARCHIVE


def main(argv=None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    generate=sub.add_parser('generate');generate.add_argument('key',type=Path)
    sign=sub.add_parser('sign');sign.add_argument('key',type=Path);sign.add_argument('commit');sign.add_argument('output',type=Path)
    a=p.parse_args(argv);checkout=Path(__file__).resolve().parents[1];key=a.key.absolute()
    if key==checkout or checkout in key.parents:p.error('Keep the private signing key outside the repository')
    if a.command=='generate':
        password=getpass('New private signing key passphrase: ')
        if len(password)<16 or password!=getpass('Confirm passphrase: '):p.error('Passphrase mismatch or too short')
        k=Ed25519PrivateKey.generate()
        data=k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                             serialization.BestAvailableEncryption(password.encode()))
        with key.open('xb') as f:f.write(data)
        print('Owner public key:',k.public_key().public_bytes_raw().hex());return 0
    if not re.fullmatch('[a-f0-9]{40}',a.commit):p.error('Use the complete reviewed commit SHA')
    k=serialization.load_pem_private_key(key.read_bytes(),password=getpass('Private signing key passphrase: ').encode())
    if not isinstance(k,Ed25519PrivateKey):p.error('Expected Ed25519 key')
    def git(*args):return subprocess.check_output(['git',*args],cwd=checkout,stderr=subprocess.PIPE)
    if git('rev-parse','--verify',a.commit+'^{commit}').decode().strip()!=a.commit:p.error('Commit not found')
    tree=git('rev-parse',a.commit+'^{tree}').decode().strip()
    archive=git('archive','--format=zip',a.commit)
    if len(archive)>MAX_ARCHIVE:p.error('Archive exceeds current staged release limit')
    manifest=dict(repository=REPOSITORY,commit=a.commit,tree=tree,sha256=hashlib.sha256(archive).hexdigest(),
                  size=len(archive),state_contract='ship-v1')
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'release.json').write_bytes(canonical(manifest))
    (a.output/'release.sig').write_bytes(k.sign(canonical(manifest)))
    (a.output/'release.zip').write_bytes(archive)
    print('Signed reviewed commit:',a.commit,'tree:',tree)
    return 0


if __name__=='__main__':raise SystemExit(main())
