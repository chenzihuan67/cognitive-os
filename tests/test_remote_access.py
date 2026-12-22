"""Actual HTTP/SQLite/Studio/Vault qualification on synthetic data only."""
import base64
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from cognitive_os import ship

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:jwt=None


HOST = 'ship-qualification.example.invalid'
PASSWORD = 'synthetic-test-password-012345'
TEAM='ship-qualification'
AUD='1'*64
KID='2'*64


@unittest.skipIf(jwt is None,'optional requirements-remote.txt not installed')
class RemoteTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.instance=self.root/'ship'
        self.sentinel=self.root/'private-outside.txt';self.sentinel.write_text('not an uploaded document')
        self.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()));jwk.update(kid=KID,alg='RS256',use='sig')
        mock=patch('jwt.PyJWKClient.fetch_data',return_value={'keys':[jwk]});mock.start();self.addCleanup(mock.stop)
        self.tokens={'company-test':self.token('service'), 'private-owner':self.token('personal')}
        self.open_ship()
        self.owner('account',name='company-test',password=PASSWORD,hours=1,role='test',identity='service:fixture.access')
        self.owner('account',name='private-owner',password=PASSWORD+'p',hours=1,role='personal',identity='email:owner@example.invalid')
        reply=self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},
                         protected_transport=True,resume=False,team=TEAM,audience=AUD)
        self.remote_port=reply['port']
        self.test=self.login('company-test',PASSWORD)
        self.personal=self.login('private-owner',PASSWORD+'p')

    def token(self,role,**overrides):
        now=int(time.time());claims=dict(iss='https://'+TEAM+'.cloudflareaccess.com',aud=[AUD],iat=now,exp=now+3600,type='app')
        claims.update(dict(sub='',common_name='fixture.access') if role=='service' else dict(sub='fixture-owner',email='owner@example.invalid'))
        claims.update(overrides)
        return jwt.encode(claims,self.key,algorithm='RS256',headers={'kid':KID})

    def open_ship(self):
        self.context=ship.workspaces(self.instance,remote_port=0)
        self.studio,url,self.control,self.config=self.context.__enter__()
        self.addr=urlsplit(url)
        self.thread=Thread(target=self.studio.serve_forever);self.thread.start()
        self.addCleanup(self.close_ship)

    def close_ship(self):
        if self.context is not None:
            self.studio.shutdown(); self.thread.join(); self.context.__exit__(None,None,None);self.context=None

    def request(self,port,method,path,body=None,headers=None):
        with_connection=HTTPConnection('127.0.0.1',port,timeout=15)
        try:
            with_connection.request(method,path,body,headers or {})
            res=with_connection.getresponse()
            return res.status,dict(res.getheaders()),res.read()
        finally:with_connection.close()

    def local(self,action,args):
        status,_,data=self.request(self.addr.port,'POST','/api',json.dumps({'action':action,'args':args}),
            {'Origin':'http://'+self.addr.netloc,'X-Session':self.addr.fragment,'Content-Type':'application/json'})
        self.assertEqual(status,200,data);return json.loads(data)

    def owner(self,op,**args):
        return self.local('remoteOwner',{'operation':op,**args})

    def login(self,name,password):
        identity=self.tokens[name]
        status,headers,_=self.request(self.remote_port,'POST','/login',urlencode({'name':name,'password':password}),
            {'Host':HOST,'Origin':'https://'+HOST,'Content-Type':'application/x-www-form-urlencoded','Cf-Access-Jwt-Assertion':identity})
        self.assertEqual(status,303)
        cookie=headers['Set-Cookie'];self.assertIn('Secure; HttpOnly; SameSite=Strict; Path=/',cookie)
        cookie=cookie.split(';')[0]
        status,_,data=self.request(self.remote_port,'GET','/',headers={'Host':HOST,'Cookie':cookie,'Cf-Access-Jwt-Assertion':identity})
        self.assertEqual(status,200);csrf=re.search(rb'name="remote-csrf" content="([^"]+)"',data).group(1).decode()
        self.assertNotIn(self.addr.fragment.encode(),data)
        return cookie,csrf,identity

    def api(self,session,action,args=None,want=200,origin=None):
        cookie,csrf,identity=session
        status,_,data=self.request(self.remote_port,'POST','/api',json.dumps({'action':action,'args':args or {}}),
            {'Host':HOST,'Origin':origin or 'https://'+HOST,'Cookie':cookie,'X-Session':csrf,'Content-Type':'application/json','Cf-Access-Jwt-Assertion':identity})
        self.assertEqual(status,want,data)
        return json.loads(data) if data else None

    def report(self,session,project):
        task=self.api(session,'submit',{'project':project,'request':uuid4().hex,'kind':'report',
              'data':base64.b64encode(b'id,amount\na,12\na,\nb,7\n').decode()})
        self.api(session,'run',{'ident':task})
        data=self.api(session,'result',{'ident':task,'preview':True})
        self.assertEqual(data['suffix'],'json')
        self.assertTrue(base64.b64decode(data['data']))
        snapshot=self.api(session,'snapshot');entry=next(x for x in snapshot['tasks'] if x['id']==task)
        self.api(session,'decide',{'ident':task,'action':'accept','note':entry['hash']})
        self.assertEqual(self.api(session,'result',{'ident':task})['data'],data['data'])
        return task

    def test_real_role_isolation_and_studio_report_workflow(self):
        private=self.api(self.personal,'project',{'title':'private synthetic project'})
        private_task=self.report(self.personal,private)
        self.assertEqual(self.api(self.test,'snapshot')['projects'],[])
        self.api(self.test,'result',{'ident':private_task},want=403)
        self.api(self.test,'close',{'project':private},want=403)
        test=self.api(self.test,'project',{'title':'remote synthetic qualification'})
        test_task=self.report(self.test,test)
        snap=self.api(self.test,'snapshot')
        self.assertEqual([x['id'] for x in snap['projects']],[test])
        self.assertEqual([x['id'] for x in snap['tasks']],[test_task])
        self.assertNotIn('private synthetic project',json.dumps(snap))
        self.assertNotIn('companion_port',snap)
        self.assertEqual(len(self.local('snapshot',{})['projects']),2)
        self.assertEqual(len(self.api(self.personal,'snapshot')['projects']),2)
        self.api(self.test,'close',{'project':test})

    def test_vault_real_upload_verification_and_scope(self):
        payload=base64.b64encode(b'public test fixture').decode()
        p=self.api(self.personal,'vaultUpload',{'name':'private.txt','data':payload})
        t=self.api(self.test,'vaultUpload',{'name':'test.txt','data':payload})
        self.assertEqual([x['name'] for x in self.api(self.test,'vaultList')],['test.txt'])
        self.assertEqual([x['name'] for x in self.api(self.personal,'vaultList')],['private.txt'])
        self.assertEqual(self.api(self.test,'vaultVerify',{'batch':t['batch']})['receipt'],t['receipt'])
        self.assertEqual(self.api(self.test,'vaultDownload',{'batch':t['batch'],'name':'test.txt'})['data'],payload)
        item=self.api(self.test,'vaultList')[0]
        found=self.api(self.test,'vaultSearchContent',{'selection':[[item['batch'],item['occurrence']]],'query':'fixture'})
        self.assertEqual(found['matched_units'],1)
        self.assertEqual(found['hits'][0]['source_sha256'],t['sha'])
        private=self.api(self.personal,'vaultList')[0]
        self.api(self.test,'vaultSearchContent',{'selection':[[private['batch'],private['occurrence']]],'query':'fixture'},want=403)
        self.api(self.test,'vaultDownload',{'batch':p['batch'],'name':'private.txt'},want=403)
        self.api(self.test,'vaultUpload',{'name':'../private-outside.txt','data':payload},want=403)
        self.api(self.test,'vaultUpload',{'name':'test.txt','data':payload,'source':str(self.sentinel)},want=403)
        self.assertEqual(self.sentinel.read_text(),'not an uploaded document')
        self.assertEqual(self.request(self.remote_port,'GET','/remote-vault',headers={'Host':HOST,'Cookie':self.test[0],'Cf-Access-Jwt-Assertion':self.test[2]})[0],200)

    def test_security_denials_and_revocation(self):
        self.assertEqual(self.request(self.remote_port,'GET','/',headers={'Host':'wrong.example.invalid'})[0],403)
        self.assertEqual(self.request(self.remote_port,'GET','/studio.js',headers={'Host':HOST})[0],403)
        self.assertEqual(self.request(self.remote_port,'GET','/studio.js',headers={'Host':HOST,'Cf-Access-Jwt-Assertion':self.test[2]})[0],401)
        self.api(self.test,'snapshot',want=403,origin='https://untrusted.example.invalid')
        self.api((self.test[0],self.addr.fragment,self.test[2]),'snapshot',want=403)
        self.api((self.test[0],self.test[1],self.personal[2]),'snapshot',want=403)
        for bad in (self.token('service',aud=['3'*64]),self.token('service',exp=1),self.token('service',type='org'),self.token('service',iss='https://other.cloudflareaccess.com')):
            self.api((self.test[0],self.test[1],bad),'snapshot',want=403)
        self.api(self.test,'remoteOwner',{'operation':'status'},want=403)
        self.api(self.test,'describe',{'kind':'text','name':'unapproved-model'},want=403)
        self.api(self.test,'assetStart',{'action':'folder'},want=403)
        for path in ('/vault','/api/status','/logs/ollama','/diagnostics','/actions','/api/tags'):
            self.assertEqual(self.request(self.remote_port,'GET',path,headers={'Host':HOST,'Cookie':self.test[0],'Cf-Access-Jwt-Assertion':self.test[2]})[0],404)
        self.owner('disable-account',name='company-test')
        self.api(self.test,'snapshot',want=403)
        self.api(self.personal,'snapshot')
        self.owner('account',name='private-owner',password=PASSWORD+'new',hours=1,role='personal',identity='email:owner@example.invalid')
        self.api(self.personal,'snapshot',want=403)
        new=self.login('private-owner',PASSWORD+'new')
        self.api(new,'snapshot')
        self.api(new,'remoteLogout')
        self.api(new,'snapshot',want=403)

    def test_resumable_asset_intake_reuses_verified_library(self):
        data=b'GGUF'+bytes([3])+bytes(30)
        digest=hashlib.sha256(data).hexdigest()
        def stage(session,sha):
            ident=uuid4().hex
            args=dict(id=ident,name='fixture.gguf',sha=sha,size=len(data),source='synthetic',license='test fixture')
            self.assertEqual(self.api(session,'assetUploadStart',args)['received'],0)
            chunk=dict(id=ident,offset=0,data=base64.b64encode(data[:8]).decode())
            self.assertEqual(self.api(session,'assetUploadChunk',chunk)['received'],8)
            self.assertEqual(self.api(session,'assetUploadChunk',chunk)['received'],8)
            self.api(session,'assetUploadChunk',dict(chunk,data=base64.b64encode(b'not same').decode()),want=403)
            self.api(session,'assetUploadFinish',{'id':ident},want=403)
            self.api(session,'assetUploadChunk',dict(id=ident,offset=8,data=base64.b64encode(data[8:]).decode()))
            self.api(session,'assetUploadFinish',{'id':ident})
            until=time.monotonic()+10
            while time.monotonic()<until:
                st=self.api(session,'assetUploadStatus',{'id':ident})
                if st['state']!='importing': return st
                time.sleep(.02)
            self.fail('Import worker timed out')
        private=stage(self.personal,digest)
        self.assertEqual(private['state'],'done')
        self.assertEqual(self.api(self.test,'assetPage')['total'],0)
        self.api(self.test,'assetUploadStatus',{'id':private['id']},want=403)
        self.api(self.test,'assetStart',{'action':'trash','ident':private['asset']},want=403)
        self.owner('admitAsset',ident=private['asset'])
        self.assertEqual(self.api(self.test,'assetPage')['total'],1)
        self.api(self.test,'assetStart',{'action':'trash','ident':private['asset']},want=403)
        self.owner('revokeAsset',ident=private['asset'])
        result=stage(self.test,digest)
        self.assertEqual(result['state'],'done')
        self.assertNotEqual(result['asset'],private['asset'])
        rows=self.api(self.test,'assetPage')['items']
        self.assertEqual([r['id'] for r in rows],[result['asset']])
        self.assertEqual(rows[0]['sha'],digest)
        bad=stage(self.test,'a'*64)
        self.assertEqual(bad['state'],'failed')
        self.assertEqual(self.api(self.test,'assetPage')['total'],1)
        self.api(self.test,'assetUploadCancel',{'id':bad['id']})
        self.assertEqual(self.sentinel.read_text(),'not an uploaded document')

    def test_reboot_settings_and_session_recovery(self):
        settings=self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},protected_transport=True,resume=True,team=TEAM,audience=AUD)
        self.assertTrue(settings['resume'])
        saved=self.login('company-test',PASSWORD)
        self.close_ship();self.open_ship()
        status=self.owner('status')
        self.assertTrue(status['listening']);self.remote_port=status['port']
        self.api(saved,'snapshot',want=403)
        self.api(self.login('company-test',PASSWORD),'snapshot')
        self.assertFalse(self.owner('disable')['listening'])
        self.close_ship();self.open_ship()
        self.assertFalse(self.owner('status')['listening'])

    def test_retire_test_scope_and_keep_personal_live(self):
        private=self.api(self.personal,'project',{'title':'private synthetic'})
        test=self.api(self.test,'project',{'title':'test synthetic'})
        self.report(self.test,test)
        payload=base64.b64encode(b'synthetic').decode()
        p=self.api(self.personal,'vaultUpload',{'name':'p.txt','data':payload})
        t=self.api(self.test,'vaultUpload',{'name':'t.txt','data':payload})
        result=self.owner('retireTest',confirm='RETIRE_TEST_SCOPE')
        self.assertEqual(result['accounts_revoked'],1)
        self.assertEqual(result['projects_removed'],1)
        self.assertEqual(result['vault_withdrawn'],1)
        self.api(self.test,'snapshot',want=403)
        self.assertEqual([r['id'] for r in self.api(self.personal,'snapshot')['projects']],[private])
        self.assertEqual(self.api(self.personal,'vaultDownload',{'batch':p['batch'],'name':'p.txt'})['data'],payload)
        self.owner('account',name='company-test',password=PASSWORD,hours=1,role='test',identity='service:fixture.access')
        new=self.login('company-test',PASSWORD)
        self.assertEqual(self.api(new,'vaultList'),[])
        self.api(new,'vaultDownload',{'batch':t['batch'],'name':'t.txt'},want=403)

    def test_remote_update_requires_local_trust_and_signature(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cognitive_os.ship_update import canonical,REPOSITORY
        from zipfile import ZipFile
        from io import BytesIO
        out=BytesIO()
        with ZipFile(out,'w') as z:z.writestr('cognitive_os/ship.py','raise SystemExit(1)')
        archive=out.getvalue()
        key=Ed25519PrivateKey.generate()
        manifest=dict(repository=REPOSITORY,commit='4'*40,tree='5'*40,sha256=hashlib.sha256(archive).hexdigest(),
                      size=len(archive),state_contract='ship-v1')
        args=dict(manifest=manifest,signature=base64.b64encode(key.sign(canonical(manifest))).decode(),archive=base64.b64encode(archive).decode())
        self.api(self.test,'updateStage',args,want=400)
        self.api(self.test,'remoteOwner',{'operation':'releaseTrust','public_key':key.public_key().public_bytes_raw().hex(),'automatic':True},want=403)
        self.owner('releaseTrust',public_key=key.public_key().public_bytes_raw().hex(),automatic=False)
        result=self.api(self.test,'updateStage',args)
        self.assertIsNone(result['active'])
        self.assertEqual(result['releases'][0]['state'],'staged')
        self.api(self.test,'updateStage',{**args,'manifest':{**manifest,'tree':'6'*40}},want=400)


if __name__=='__main__': unittest.main()
