"""Candidate management history. Integrity checks, not signatures or access control."""
import hashlib
import json
import re

ZERO = '0' * 64


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(encode(value)).hexdigest()


def head(c):
    return c.execute('SELECT seq,hash FROM history ORDER BY seq DESC LIMIT 1').fetchone() or (0,ZERO)


def projection(c):
    return {
        'batches': {i:[s,h,p] for i,s,h,p in c.execute(
            "SELECT id,scope,manifest,predecessor FROM requests WHERE state='published'")},
        'notes': {f'{k}:{i}:{v}':json.loads(b) for k,i,v,b in c.execute(
            'SELECT kind,id,version,body FROM notes')},
        'withdrawn': {i:True for i, in c.execute('SELECT id FROM withdrawn')}
    }


def append(c, kind, value):
    # Caller owns the same transaction as the corresponding state change.
    if not c.in_transaction:
        raise RuntimeError('history requires transaction')
    n, prev = head(c)
    body = {'kind':kind,'value':value}
    digest = sha([n+1,prev,body])
    c.execute('INSERT INTO history VALUES(?,?,?,?)',
              (n+1,prev,encode(body).decode(),digest))
    return n+1,digest


def ident(value):
    return isinstance(value,str) and re.fullmatch('[A-Za-z0-9_-]{1,80}',value) is not None


def fold(rows, state=None, anchor=(0,ZERO)):
    """Pure verification/replay; never execute historical actions."""
    n, prev = anchor
    if state is not None:
        state = json.loads(encode(state))
    for seq, prior, body, digest in rows:
        item=json.loads(body)
        if seq!=n+1 or prior!=prev or digest!=sha([seq,prior,item]):
            raise ValueError('broken management history')
        kind, value = item['kind'],item['value']
        if kind=='baseline' and seq==1 and state is None:
            if set(value)!= {'batches','notes','withdrawn'} or any(not isinstance(v,dict) for v in value.values()):
                raise ValueError('bad baseline')
            state=value
        elif state is None:
            raise ValueError('missing history baseline')
        elif kind=='publish':
            i,s,h,p=value
            if not ident(i) or not ident(s) or not isinstance(h,str) or not re.fullmatch('[0-9a-f]{64}',h) or i in state['batches'] or i in state['withdrawn']:
                raise ValueError('invalid publication history')
            if p is not None and (p not in state['batches'] or state['batches'][p][0]!=s or p in state['withdrawn']):
                raise ValueError('invalid predecessor history')
            state['batches'][i]=[s,h,p]
        elif kind=='note':
            k,i,v,b=value
            if k not in ('method','correction','grant') or not ident(i) or type(v) is not int or v<1:
                raise ValueError('invalid note history')
            name=f'{k}:{i}:{v}'
            if name in state['notes'] or (v>1 and f'{k}:{i}:{v-1}' not in state['notes']):
                raise ValueError('invalid note version history')
            state['notes'][name]=b
        elif kind=='withdraw':
            if not ident(value) or value in state['withdrawn']:
                raise ValueError('invalid withdrawal history')
            state['withdrawn'][value]=True
        else:
            raise ValueError('unknown history event')
        n,prev=seq,digest
    if state is None:
        raise ValueError('empty management history')
    return state,(n,prev)


def verify(c):
    state, anchor=fold(c.execute('SELECT * FROM history ORDER BY seq'))
    if encode(state)!=encode(projection(c)):
        raise ValueError('management history projection mismatch')
    return state,anchor


def migrate(c):
    """A v1 baseline is observed state, not reconstructed past events."""
    c.execute('BEGIN IMMEDIATE')
    with c:
        if c.execute('PRAGMA user_version').fetchone()!=(1,):
            raise ValueError('unexpected migration source')
        if c.execute('PRAGMA integrity_check').fetchone()!=('ok',):
            raise ValueError('damaged migration source')
        c.execute('ALTER TABLE requests ADD COLUMN predecessor TEXT')
        c.execute('CREATE TABLE history(seq INTEGER PRIMARY KEY,previous TEXT NOT NULL,body TEXT NOT NULL,hash TEXT NOT NULL)')
        append(c,'baseline',projection(c))
        c.execute('PRAGMA user_version=2')
        verify(c)


def preview(c, rows, latest):
    """Read-only suffix replay. latest is an independently trusted external head.
    Result is review evidence, not an activated instance or proof of freshness."""
    state,anchor=verify(c)
    state,actual=fold(rows,state,anchor)
    if latest is None or actual!=tuple(latest):
        raise ValueError('missing latest management history')
    return {'mode':'isolated-review-only','head':list(actual),'state':state}
