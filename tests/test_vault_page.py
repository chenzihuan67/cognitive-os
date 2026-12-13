import http.client
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode
from cognitive_os.dashboard import make_server
from cognitive_os.vault_cli import opened

class VaultPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.instance=self.root/'instance'/'instance.toml'
        self.instance.parent.mkdir()
        self.instance.write_text('schema_version = 1\n')
        self.source=self.root/'sample'
        self.source.mkdir()
        (self.source/'資料.txt').write_text('<script>alert(1)</script>',encoding='utf-8')
        self.server=make_server(self.instance,port=0,vault_research_copy=True)
        self.thread=Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
    def tearDown(self):
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()
        self.tmp.cleanup()
    def request(self,path='/vault',data=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
        try:
            hs={} if data is None else {'Origin':f'http://127.0.0.1:{self.server.server_port}','Content-Type':'application/x-www-form-urlencoded'}
            hs.update(headers or {})
            c.request('GET' if data is None else 'POST',path,body=None if data is None else urlencode(data),headers=hs)
            r=c.getresponse()
            return r.status,r.read().decode('utf-8'),dict(r.getheaders())
        finally:c.close()
    def token(self):
        status,html,h=self.request()
        self.assertEqual(status,200)
        self.assertEqual(h['Cache-Control'],'no-store')
        self.assertIn("default-src 'none'",h['Content-Security-Policy'])
        return re.search(r'name="token" value="([^"]+)"',html).group(1)
    def ingest(self,token,batch='sample',previous=''):
        return self.request('/vault/actions',dict(token=token,action='ingest',batch=batch,source=str(self.source),previous=previous))
    def test_ui_flow(self):
        t=self.token()
        code,html,_=self.ingest(t)
        self.assertEqual(code,200,html)
        self.assertIn('manifest_sha256',html)
        self.assertIn('backup_verified',html)
        self.assertIn('sample',self.request()[1])
        self.assertIn('資料.txt',self.request('/vault?'+urlencode({'q':'資料'}))[1])
        self.assertIn('資料.txt',self.request('/vault?batch=sample')[1])
        code,html,_=self.request('/vault?batch=sample&entry=1')
        self.assertEqual(code,200)
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>alert(1)</script>',html)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='verify',batch='sample'))[0],200)
        code,html,_=self.request('/vault/actions',dict(token=t,action='backup',destination=str(self.root/'backup')))
        self.assertEqual(code,200,html)
        self.assertIn('independent_medium_verified',html)
        self.assertTrue((self.root/'backup'/'manifest.json').is_file())
    def test_invalid_requests(self):
        t=self.token()
        self.assertEqual(self.ingest('bad')[0],403)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='verify',batch='sample'),{'Origin':'https://example.org'})[0],403)
        self.assertEqual(self.request('/vault',headers={'Host':'example.org'})[0],403)
        self.assertEqual(self.request('/vault?batch=../outside')[0],409)
        self.assertEqual(self.request('/vault?offset=1&offset=2')[0],409)
        self.assertEqual(self.request('/vault?entry=1')[0],409)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='ingest',batch='a',source='relative',previous=''))[0],409)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='backup',destination=str(self.instance.parent/'copy')))[0],409)
    def test_lineage_and_withdrawal(self):
        t=self.token()
        self.assertEqual(self.ingest(t)[0],200)
        (self.source/'資料.txt').write_text('new')
        self.assertEqual(self.ingest(t,'next','sample')[0],200)
        self.assertIn('前序：sample',self.request('/vault?batch=next')[1])
        with opened(self.instance) as v:v.withdraw('sample')
        self.assertEqual(self.request('/vault?batch=sample')[0],409)
        self.assertNotIn('batch=sample',self.request('/vault?'+urlencode({'q':'資料'}))[1])
    def test_busy_and_damage(self):
        t=self.token()
        self.assertEqual(self.ingest(t)[0],200)
        with opened(self.instance) as v:
            self.assertEqual(self.request()[0],409)
            next((v.root/'objects/private').iterdir()).write_bytes(b'bad')
        self.assertEqual(self.request('/vault?batch=sample&entry=1')[0],409)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='verify',batch='sample'))[0],409)
    def test_default_disabled(self):
        with make_server(self.instance,port=0) as server:
            t=Thread(target=server.serve_forever,daemon=True);t.start()
            try:
                c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                try:c.request('GET','/vault');r=c.getresponse();self.assertEqual(r.status,404);r.read()
                finally:c.close()
            finally:server.shutdown();t.join(5)

    def test_private_scope_and_backup_disclosure(self):
        t=self.token()
        with opened(self.instance) as v:v.ingest('project-only','project',self.source)
        self.assertNotIn('project-only',self.request()[1])
        self.assertEqual(self.request('/vault?batch=project-only')[0],409)
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='verify',batch='project-only'))[0],409)
        self.assertIn('所有范围',self.request()[1])
        self.assertEqual(self.request('/vault/actions',dict(token=t,action='backup',destination=str(self.root/'backup')))[0],200)

    def test_pagination(self):
        t=self.token()
        for i in range(55):(self.source/f'f{i:02}.txt').write_text(str(i))
        self.assertEqual(self.ingest(t)[0],200)
        first=self.request('/vault?batch=sample')[1]
        self.assertIn('下一页',first)
        self.assertNotIn('f54.txt',first)
        second=self.request('/vault?batch=sample&offset=50')[1]
        self.assertIn('f54.txt',second)
        self.assertIn('上一页',second)

    def test_background_concurrency(self):
        import json
        import time
        from threading import Event
        from unittest.mock import patch
        from cognitive_os.vault_candidate import Vault
        token = self.token()
        auth = {'X-Token': token}
        upload = dict(auth, **{'X-Batch': 'background', 'X-File': 'test.txt'})
        self.assertEqual(self.request('/vault/status')[0], 403)
        self.assertEqual(self.request('/vault/intake', {}, {'X-Token':'wrong'})[0], 403)
        for name in ('../test', 'CON', 'C%3Afile', '%2Ftest'):
            self.assertEqual(self.request('/vault/intake', {}, upload | {'X-File':name})[0], 409)
        start, release = Event(), Event()
        original = Vault.ingest
        def delayed(v, *args, **kwargs):
            kwargs['progress']('归档文件', 1, 2)
            start.set()
            release.wait(8)
            return original(v, *args, **kwargs)
        def status():
            return json.loads(self.request('/vault/status', headers=auth)[1])
        with patch.object(Vault, 'ingest', delayed):
            try:
                self.assertEqual(self.request('/vault/intake', {'text':'ok'}, upload)[0], 202)
                self.assertTrue(start.wait(3))
                self.assertEqual(status()['done'], 1)
                self.assertIn('正在后台导入', self.request()[1])
                self.assertEqual(self.request('/vault/intake', {}, upload)[0], 409)
                self.assertTrue(self.server.action_lock.acquire(blocking=False))
                self.server.action_lock.release()
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while status()['running'] and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn('sha256', status())
        self.assertIn('test.txt', self.request('/vault?batch=background')[1])

    def test_filtered_preview_boundary_and_corrupt_tail(self):
        t=self.token()
        content=b'x'*65535+'中文'.encode()
        (self.source/'a.txt').write_bytes(content)
        (self.source/'b.png').write_bytes(b'image')
        self.assertEqual(self.ingest(t)[0],200)
        path='/vault?'+urlencode(dict(batch='sample',category='文本',entry=1))
        code, html, _=self.request(path)
        self.assertEqual(code,200)
        self.assertIn('仅显示开头',html)
        self.assertNotIn('b.png',html)
        self.assertNotIn('�',html)
        with opened(self.instance) as v:
            import hashlib
            obj=v.root/'objects/private'/hashlib.sha256(content).hexdigest()
            obj.write_bytes(content[:-1]+b'x')
        self.assertEqual(self.request(path)[0],409)
