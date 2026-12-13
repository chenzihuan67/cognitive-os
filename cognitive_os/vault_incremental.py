"""Incremental packaging of verified isolated vault exports, not live-instance restore.

Caller supplies ordered parent paths and independently recorded manifest hashes.
The caller must use one trusted archive lineage and serialized, offline packages.
No hardlinks, automatic pruning, activation, or external action replay.
"""
from contextlib import closing
from pathlib import Path
import hashlib
import json
import os
import re
import sqlite3

from .vault_candidate import raw, hashfile, plain, put, copy, syncdir, inspect, key
from . import vault_history

HEX=re.compile(r'[0-9a-f]{64}')
OBJECT=re.compile(r'objects/[A-Za-z0-9_-]{1,80}/[0-9a-f]{64}')


def digest(value):
    if not isinstance(value,str) or not HEX.fullmatch(value):
        raise ValueError('invalid digest')
    return value


def new_destination(dst,sources):
    dst=Path(os.path.abspath(dst))
    plain(dst.parent)
    for source in sources:
        p=Path(source).resolve()
        if dst==p or dst in p.parents or p in dst.parents:
            raise ValueError('archive paths overlap')
    return dst


def sync_tree(root):
    # Linux directory durability; Windows requires separate acceptance.
    for directory,_,_ in os.walk(root,topdown=False):
        syncdir(Path(directory))


def manifest_refs(m):
    if not isinstance(m,dict) or m.get('version')!=1 or m.get('mode')!='isolated-review-only':
        raise ValueError('unsupported snapshot')
    if not isinstance(m.get('files'),dict) or 'state.db' not in m['files']:
        raise ValueError('missing management state')
    head=m.get('history')
    if not isinstance(head,list) or len(head)!=2 or type(head[0]) is not int or head[0]<1:
        raise ValueError('incremental snapshots require v2 history')
    digest(head[1])
    for rel,d in m['files'].items():
        digest(d)
        if rel!='state.db' and (not OBJECT.fullmatch(rel) or rel.rsplit('/',1)[1]!=d):
            raise ValueError('invalid payload reference')
    return set(m['files'].values())


def verified_state(m,p,previous=None):
    # A state file is never activated, even when it is the newest snapshot.
    with closing(sqlite3.connect(plain(p).resolve().as_uri()+'?mode=ro',uri=True)) as c:
        if c.execute('PRAGMA user_version').fetchone()!=(2,) or c.execute('PRAGMA integrity_check').fetchone()!=('ok',):
            raise ValueError('invalid management snapshot')
        state,head=vault_history.verify(c)
        if list(head)!=m['history'] or sorted(state['withdrawn'])!=m['withdrawn']:
            raise ValueError('management snapshot mismatch')
        expected={i:[s,h] for i,(s,h,_) in state['batches'].items() if i not in state['withdrawn']}
        actual={b['batch']:[b['scope'],hashlib.sha256(raw(b)).hexdigest()] for b in m['batches']}
        if len(actual)!=len(m['batches']) or actual!=expected:
            raise ValueError('snapshot membership mismatch')
        if previous is not None:
            seq,h=previous
            if c.execute('SELECT hash FROM history WHERE seq=?',(seq,)).fetchone()!=(h,):
                raise ValueError('snapshot history is not a continuation')


def load_chain(parents):
    """Validate every layer, and return verified payload locations and last index."""
    known={}
    previous=None
    seen=set()
    for directory,anchor in parents:
        p=plain(Path(os.path.abspath(directory)))
        digest(anchor)
        if anchor in seen or (p/'INCOMPLETE').exists():
            raise ValueError('invalid or incomplete layer')
        seen.add(anchor)
        content=plain(p/'index.json').read_bytes()
        if hashlib.sha256(content).hexdigest()!=anchor:
            raise ValueError('layer anchor mismatch')
        index=json.loads(content)
        if index.get('version')!=1 or index.get('mode')!='vault-delta-review-only':
            raise ValueError('unknown layer format')
        if index.get('parent')!=(previous['anchor'] if previous else None):
            raise ValueError('wrong parent order')
        m=index['snapshot']
        refs=manifest_refs(m)
        if hashlib.sha256(raw(m)).hexdigest()!=index.get('snapshot_sha256'):
            raise ValueError('snapshot anchor mismatch')
        added=sorted(refs-set(known))
        if index.get('added')!=added:
            raise ValueError('layer membership mismatch')
        folder=plain(p/'blobs')
        if not folder.is_dir() or {x.name for x in p.iterdir()}!={'index.json','blobs'}:
            raise ValueError('unexpected layer files')
        if {x.name for x in folder.iterdir()}!=set(added):
            raise ValueError('unexpected layer blobs')
        for d in added:
            f=plain(folder/d)
            if not f.is_file() or hashfile(f)!=d:
                raise ValueError('damaged layer blob')
            known[d]=f
        verified_state(m,known[m['files']['state.db']],previous['snapshot']['history'] if previous else None)
        previous=dict(index,anchor=anchor)
    return known,previous


def pack(snapshot,anchor,destination,parents=()):
    """Pack a verified full export; later layers store only previously absent bytes."""
    parents=list(parents)
    snapshot=plain(Path(os.path.abspath(snapshot)))
    dst=new_destination(destination,[snapshot,*[p for p,_ in parents]])
    digest(anchor)
    m=inspect(snapshot,anchor)
    refs=manifest_refs(m)
    known,last=load_chain(parents)
    verified_state(m,snapshot/'state.db',last['snapshot']['history'] if last else None)
    added=sorted(refs-set(known))
    index=dict(version=1,mode='vault-delta-review-only',parent=last['anchor'] if last else None,
               snapshot_sha256=anchor,snapshot=m,added=added)
    sources={d:snapshot/rel for rel,d in m['files'].items()}
    dst.mkdir()
    put(dst/'INCOMPLETE',b'not verified')
    (dst/'blobs').mkdir()
    for d in added:
        copy(sources[d],dst/'blobs'/d,d)
    # Recheck source after packing; no changes to source or older layers.
    inspect(snapshot,anchor)
    body=raw(index)
    put(dst/'index.json',body)
    layer=hashlib.sha256(body).hexdigest()
    sync_tree(dst)
    # Validate while still marked incomplete by checking copied bytes and metadata.
    for d in added:
        if hashfile(dst/'blobs'/d)!=d:raise ValueError('layer copy mismatch')
    (dst/'INCOMPLETE').unlink()
    syncdir(dst)
    syncdir(dst.parent)
    load_chain([*parents,(dst,layer)])
    return {'layer_sha256':layer,'snapshot_sha256':anchor,'new_blobs':len(added),
            'new_blob_bytes':sum((dst/'blobs'/d).stat().st_size for d in added),
            'mode':'vault-delta-review-only'}


def materialize(parents,destination,latest_head,latest_withdrawn):
    """Rebuild an isolated full package at the exact independently supplied head."""
    parents=list(parents)
    dst=new_destination(destination,[p for p,_ in parents])
    known,last=load_chain(parents)
    if last is None:raise ValueError('empty backup chain')
    m=last['snapshot']
    if not isinstance(latest_head,(list,tuple)) or list(latest_head)!=m['history']:
        raise ValueError('latest history unavailable or newer snapshot required')
    if not isinstance(latest_withdrawn,(list,tuple,set,frozenset)):
        raise ValueError('unknown latest restrictions')
    latest={key(i) for i in latest_withdrawn}
    if latest!=set(m['withdrawn']):
        raise ValueError('snapshot restrictions do not match latest state')
    dst.mkdir()
    put(dst/'INCOMPLETE',b'not verified')
    for rel,d in m['files'].items():
        p=dst/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        copy(known[d],p,d)
    put(dst/'manifest.json',raw(m))
    anchor=last['snapshot_sha256']
    inspect(dst,anchor,allow_incomplete=True)
    sync_tree(dst)
    (dst/'INCOMPLETE').unlink()
    syncdir(dst)
    syncdir(dst.parent)
    return inspect(dst,anchor)
