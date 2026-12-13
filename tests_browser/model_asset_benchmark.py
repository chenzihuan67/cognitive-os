"""Opt-in synthetic model store probe. Run as python -m tests_browser.model_asset_benchmark."""
from pathlib import Path
import os
import statistics
import sys
from tempfile import TemporaryDirectory
import time
import tracemalloc
from unittest.mock import patch

from cognitive_os.model_assets import Assets


def wait(store):
    while store.status()['state']=='busy':
        time.sleep(.02)
    job = store.status()
    if job['state'] not in ('ready','done'):
        raise RuntimeError(job)
    return job


def benchmark(root, large):
    state = root/'private'
    state.mkdir()
    store = Assets(state)
    source = root/'weights.bin'
    with source.open('wb') as stream:
        if large:
            if os.name != 'posix':
                raise RuntimeError('Sparse probe requires POSIX and a sparse-capable temporary filesystem')
            stream.write(b'test')
            stream.seek(100_000_000_000-1)
            stream.write(b'!')
        else:
            for i in range(128):
                stream.write(bytes([i])*(1<<20))
    with patch('cognitive_os.model_assets.pick',return_value=[source]):
        store.start('files')
        token = wait(store)['token']
    tracemalloc.start()
    start = time.perf_counter()
    store.start('import',token=token)
    job = wait(store)
    print('bytes, seconds, Python peak bytes', job['bytes'],time.perf_counter()-start,
          tracemalloc.get_traced_memory()[1],flush=True)
    tracemalloc.stop()
    item = store.page()['items'][0]
    assert store.blob(item['sha']).stat().st_size==source.stat().st_size
    store.start('verify',ident=item['id'])
    assert wait(store)['bytes']==source.stat().st_size
    print('Verified',item['sha'],flush=True)
    with store.db() as db:
        db.executemany('INSERT INTO assets(id,name,sha,size,format,note,source,license) VALUES(?,?,?,?,?,?,?,?)',
                       ((str(i),'sample-'+str(i),f'{i:064x}',100,'GGUF','test','','') for i in range(100000)))
    for q in ('','sample-123'):
        times = []
        for _ in range(12):
            start = time.perf_counter()
            page = store.page(query=q)
            times.append((time.perf_counter()-start)*1000)
        print(q,page['total'],'median / max ms',statistics.median(times),max(times))


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        benchmark(Path(tmp),'--sparse-100gb' in sys.argv)
