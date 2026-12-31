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

    def test_web_preflight_matches_local_and_authenticated_browser_pages(self):
        status, _, body = self.request(self.addr.port, "GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(re.findall(rb'<script src="([^"]+)"', body), [b"/studio.js"])
        self.assertNotIn(b'name="remote-', body)
        tools = ("/remote-chat", "/remote-lab", "/remote-control")
        for role, (cookie, csrf, identity) in (("personal", self.personal), ("test", self.test)):
            for path in ("/", *tools, "/remote-vault"):
                with self.subTest(path=path, role=role):
                    status, _, body = self.request(self.remote_port, "GET", path, headers={
                        "Host": HOST, "Cookie": cookie, "Cf-Access-Jwt-Assertion": identity})
                    self.assertEqual(status, 200)
                    self.assertEqual(re.findall(rb'name="remote-role" content="([^"]+)"', body), [role.encode()])
                    self.assertEqual(re.findall(rb'name="remote-csrf" content="([^"]+)"', body), [csrf.encode()])
                    expected = [b"/remote-vault.js"]
                    if path != "/remote-vault":
                        expected = [b"/remote-recovery.js", b"/studio.js" if path == "/" else b"/remote-tools.js"]
                        self.assertEqual(body.count(b'id="reloadModels"'), 1)
                    self.assertEqual(re.findall(rb'<script src="([^"]+)"', body), expected)

    def test_private_performance_page_and_query_never_open_to_test_role(self):
        for role, session in (("personal",self.personal),("test",self.test)):
            cookie, csrf, identity = session
            headers={"Host":HOST,"Cookie":cookie,"Cf-Access-Jwt-Assertion":identity}
            for path in ("/performance","/performance.js"):
                status, _, body=self.request(self.remote_port,"GET",path,headers=headers)
                self.assertEqual(status,200 if role=="personal" else 403)
                if role=="test":
                    self.assertNotIn(b"performanceRead",body)
                elif path=="/performance":
                    self.assertIn(b'name="remote-role" content="personal"',body)
            self.api(session,"performanceRead",want=200 if role=="personal" else 403)
        self.api(self.personal,"performanceRead",{"sql":"SELECT input"},want=403)

    def test_pinned_gateway_keeps_role_isolation_and_existing_accounts(self):
        from cognitive_os.remote_identity import GATEWAY_TEAM,GATEWAY_ISSUER
        from cognitive_os.remote_access import Denied
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
        key=ec.generate_private_key(ec.SECP256R1())
        pub=self.root/'gateway-public.pem'
        pub.write_bytes(key.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo))
        self.owner('account',name='gateway-test',password=PASSWORD,hours=1,role='test',identity='service:domainless-handoff')
        with patch.dict('os.environ',{'COGNITIVE_GATEWAY_PUBLIC_KEY_FILE':str(pub)}):
            self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},protected_transport=True,
                       resume=False,team=GATEWAY_TEAM,audience=AUD)
            self.owner('account',name='gateway-owner',password=PASSWORD+'p',hours=1,role='personal',identity='service:domainless-owner')
            with self.assertRaises(Denied):
                self.studio.remote_access.owner('account',name='wrong-role',password=PASSWORD,hours=1,role='personal',identity='service:domainless-handoff')
            with self.assertRaises(Denied):
                self.studio.remote_access.owner('account',name='wrong-test',password=PASSWORD,hours=1,role='test',identity='service:domainless-owner')
            now=int(time.time())
            for name,ident in [('gateway-test','service:domainless-handoff'),('gateway-owner','service:domainless-owner')]:
                self.tokens[name]=jwt.encode(dict(iss=GATEWAY_ISSUER,aud=AUD,sub=ident,iat=now,exp=now+30),key,algorithm='ES256')
            self.login('gateway-test',PASSWORD)
            self.login('gateway-owner',PASSWORD+'p')
            # Existing Access account records are preserved; previous credentials no longer reach the origin.
            status,_,_=self.request(self.remote_port,'GET','/',headers={'Host':HOST,'Cf-Access-Jwt-Assertion':self.tokens['private-owner']})
            self.assertEqual(status,403)
            names={a['name'] for a in self.studio.remote_access.status()['accounts']}
            self.assertTrue({'company-test','private-owner','gateway-test','gateway-owner'}<=names)

    def test_pinned_gateway_reboot_clock_and_local_failure_classification(self):
        from cognitive_os.remote_identity import GATEWAY_TEAM,GATEWAY_ISSUER
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
        key=ec.generate_private_key(ec.SECP256R1())
        pub=self.root/'gateway-reboot.pem'
        pub.write_bytes(key.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo))
        with patch.dict('os.environ',{'COGNITIVE_GATEWAY_PUBLIC_KEY_FILE':str(pub)}):
            self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},
                       protected_transport=True,resume=True,team=GATEWAY_TEAM,audience=AUD)
            self.owner('account',name='gateway-owner',password=PASSWORD,hours=1,
                       role='personal',identity='service:domainless-owner')
            now=int(time.time())
            def token(signing=key,**changes):
                return jwt.encode(dict(iss=GATEWAY_ISSUER,aud=AUD,sub='service:domainless-owner',
                                       iat=now+2,exp=now+32)|changes,signing,algorithm='ES256')
            self.tokens['gateway-owner']=token()
            self.remote_port=self.owner('status')['port']
            old=self.login('gateway-owner',PASSWORD)
            self.close_ship();self.open_ship()
            self.remote_port=self.owner('status')['port']
            self.api(old,'snapshot',want=403)
            now=int(time.time())
            self.tokens['gateway-owner']=token()
            session=self.login('gateway-owner',PASSWORD)
            self.api(session,'snapshot')
            for assertion,stage in (
                (token(iat=now+15,exp=now+45),'identity-future'),
                (token(iat=now-31,exp=now-1),'identity-expired'),
                (token(aud='b'*64),'identity-audience'),
                (token(iss='urn:invalid'),'identity-issuer'),
                (token(ec.generate_private_key(ec.SECP256R1())),'identity-signature'),
                (token(iat=now,exp=now+100),'identity-format')):
                code,_,body=self.request(self.remote_port,'GET','/',headers=
                    {'Host':HOST,'Cf-Access-Jwt-Assertion':assertion})
                self.assertEqual((code,body),(403,b''))
                contact=self.owner('status')['last_contact']
                self.assertEqual(set(contact),{'stage','stamp'})
                self.assertEqual(contact['stage'],stage)
                self.assertNotIn(assertion,json.dumps(contact))
            self.api(session,'snapshot')

    def test_first_handoff_is_atomic_local_only_and_never_replaces_roles(self):
        from cognitive_os.remote_access import Denied
        args=dict(host=HOST,team=TEAM,audience=AUD,hours=8,identity='email:operator@example.invalid',
                  password=PASSWORD,protected_transport=True)
        self.api(self.test,'remoteOwner',dict(operation='firstTest',**args),want=403)
        with self.assertRaises(Denied):
            self.studio.remote_access.owner('firstTest',**args)
        self.api(self.personal,'snapshot')
        with ship.workspaces(self.root/'new',remote_port=0) as (studio,*_):
            access=studio.remote_access
            for invalid in (dict(protected_transport=False),dict(identity='service:abc'),dict(hours=169),
                            dict(password='short'),dict(models={'personal':{},'test':{}}),dict(resume=True)):
                with self.assertRaises(ValueError):
                    access.owner('firstTest',**(args|invalid))
            with patch.object(access,'start_listener',side_effect=OSError('port in use')):
                with self.assertRaises(Denied):
                    access.owner('firstTest',**args)
            self.assertFalse(access.status()['listening'])
            self.assertEqual(access.status()['accounts'],[])
            state=access.owner('firstTest',**args)
            self.assertNotIn(PASSWORD,json.dumps(state))
            self.assertEqual(state['models'],{'personal':{},'test':{}})
            self.assertFalse(state['self_models'] or state['shared_release'] or state['resume'])
            self.assertEqual([(a['name'],a['role']) for a in state['accounts']],[('handoff','test')])
            with self.assertRaises(Denied):
                access.owner('firstTest',**dict(args,password=PASSWORD+'2'))
            self.assertTrue(access.login('handoff',PASSWORD,args['identity'],test_only=True))

    def test_owner_contact_hint_never_persists_request_data(self):
        headers={'Host':HOST,'Cf-Access-Jwt-Assertion':self.test[2]}
        for stage,extra in [('host',{'Host':'untrusted.invalid'}),('missing',{}),
                            ('identity',{'Cf-Access-Jwt-Assertion':'untrusted-value'}),('entry',headers)]:
            code,_,_=self.request(self.remote_port,'GET','/handoff',headers={'Host':HOST,**extra})
            self.assertEqual(code,200 if stage=='entry' else 403)
            event=self.owner('status')['last_contact']
            self.assertEqual(set(event),{'stage','stamp'})
            self.assertEqual(event['stage'],stage)
        for stage,password in [('account',PASSWORD+'bad'),('login',PASSWORD)]:
            code,_,_=self.request(self.remote_port,'POST','/handoff',urlencode(dict(name='company-test',password=password)),
                {**headers,'Origin':'https://'+HOST,'Content-Type':'application/x-www-form-urlencoded'})
            self.assertEqual(code,303 if stage=='login' else 403)
            status=self.owner('status')
            self.assertEqual(status['last_contact']['stage'],stage)
            for value in (password,self.test[2],'untrusted-value'):
                self.assertNotIn(value,json.dumps(status))
        for session in (self.test,self.personal):
            self.assertNotIn('last_contact',self.api(session,'snapshot'))
            self.api(session,'remoteOwner',{'operation':'status'},want=403)

    def test_registration_directory_change_refuses_only_new_open_requests(self):
        from cognitive_os import studio_tools as tools
        app = self.studio.remote_access.app
        name, pin = "fixture:latest", "a"*64
        model = dict(name=name, digest=pin)
        other = dict(name=name, digest="b"*64)
        def info(path,data=None):
            if path == "/api/show":
                return dict(capabilities=["completion","embedding"],license="fixture")
            self.assertEqual(path,"/api/version")
            return dict(version="fixture")
        with patch.object(self.studio.remote_access,"pins",return_value={name:pin}), \
             patch.object(tools,"api",side_effect=info), patch.object(tools,"execute") as engine:
            for session in (self.test,self.personal):
                project = self.api(session,"project",dict(title="synthetic"))
                for kind in ("text","load","embedding","unload"):
                    key=uuid4().hex
                    args=dict(project=project,request=key,kind=kind,name=name,pin=pin,
                              data="eA==" if kind=="text" else "",source="fixture",license_note="terms",minimum=4)
                    with patch.object(tools,"catalog",side_effect=[[model],[other]]):
                        receipt=self.api(session,"submit",args,want=412)
                    self.assertEqual(receipt,dict(reason="model_version_changed",registered=False,
                                                  request=key,project=project))
                    self.assertNotIn(key,[r["id"] for r in self.api(session,"snapshot")["tasks"]])
                    with patch.object(tools,"catalog",return_value=[model]):
                        self.assertEqual(self.api(session,"submit",args),key)
                    before=self.api(session,"snapshot")["tasks"]
                    with patch.object(tools,"catalog",side_effect=[[model],[other]]):
                        self.api(session,"submit",args,want=400)
                    self.assertEqual(self.api(session,"snapshot")["tasks"],before)
                    self.api(session,"decide",dict(ident=key,action="revoke"))
                app.close_project(project)
                with patch.object(tools,"catalog",side_effect=[[model],[other]]):
                    self.api(session,"submit",dict(args,request=uuid4().hex),want=400)
        engine.assert_not_called()

    def test_stale_approval_refusal_is_bound_to_unused_request_and_open_project(self):
        from cognitive_os.studio_profiles import LOCAL_TEXT
        project=self.api(self.personal,"project",dict(title="synthetic"))
        name="gpt-oss:20b"
        args=dict(project=project,kind="text",request=uuid4().hex,name=name,
                  pin=LOCAL_TEXT[name].digest,approval_version="0"*64,
                  data=base64.b64encode(b"never stored").decode())
        refusal=self.api(self.personal,"submit",args,want=412)
        self.assertEqual(refusal,dict(reason="model_approval_changed",registered=False,
                                      request=args["request"],project=project))
        self.assertFalse(self.api(self.personal,"snapshot")["tasks"])
        for version in ("bad",None,["0"*64]):
            self.api(self.personal,"submit",dict(args,approval_version=version),want=403)
        self.api(self.personal,"submit",dict(args,project=uuid4().hex),want=403)
        self.api(self.personal,"submit",dict(args,kind="report"),want=403)
        self.api(self.personal,"submit",args,want=403,origin="https://synthetic.invalid")
        test_project=self.api(self.test,"project",dict(title="synthetic"))
        self.api(self.test,"submit",dict(args,project=test_project),want=403)
        existing=self.api(self.personal,"submit",dict(project=project,kind="report",
            request=uuid4().hex,data=base64.b64encode(b"id,amount\na,2\n").decode()))
        self.api(self.personal,"submit",dict(args,request=existing),want=403)
        tasks=self.api(self.personal,"snapshot")["tasks"]
        self.assertEqual([(t["id"],t["state"]) for t in tasks],[(existing,"queued")])

    def test_browser_requires_the_personal_model_version_before_registration(self):
        from cognitive_os import remote_access
        from cognitive_os.studio_profiles import LOCAL_TEXT
        access=self.studio.remote_access
        project=self.api(self.personal,"project",dict(title="synthetic"))
        name="gpt-oss:20b"
        pin=LOCAL_TEXT[name].digest
        tag="studio-"+uuid4().hex+":latest"
        args=dict(project=project,kind="text",request=uuid4().hex,name=name,
                  pin=pin,data=base64.b64encode(b"unregistered").decode())
        revision=uuid4().hex
        with patch.object(access,"pins",return_value={name:pin,tag:"2"*64}), \
                patch.object(access,"grant_revision",return_value=revision) as current, \
                patch.object(remote_access.studio_server,"dispatch",return_value=args["request"]) as register:
            for kind in ("text","embedding","load","unload"):
                for label,digest in ((name,pin),(tag,"2"*64)):
                    refusal=self.api(self.personal,"submit",dict(args,kind=kind,name=label,pin=digest),want=403)
                    self.assertNotIn("registered",refusal)
            register.assert_not_called()
            self.assertEqual(self.api(self.personal,"submit",dict(args,approval_version=remote_access.approval_version(revision))),
                             args["request"])
            self.assertEqual(register.call_count,1)
            current.return_value=None
            self.assertEqual(self.api(self.personal,"submit",args),args["request"])
            self.assertEqual(register.call_count,2)

    def test_chat_withdrawal_only_confirms_fresh_unregistered_followups(self):
        from cognitive_os import studio_tools as tools
        access=self.studio.remote_access
        name,pin="fixture:latest","7"*64
        with patch.object(access,"pins",return_value={name:pin}), \
                patch.object(tools,"describe",return_value=dict(name=name,digest=pin)), \
                patch.object(tools,"preflight"),patch.object(tools,"execute",return_value=b"answer") as engine:
            for session in (self.personal,self.test):
                project=self.api(session,"project",dict(title="synthetic"))
                args=dict(project=project,kind="text",name=name,pin=pin,minimum=8,
                          source="fixture",license_note="fixture",data=base64.b64encode(b"one").decode())
                original=self.api(session,"submit",dict(args,request=uuid4().hex))
                self.api(session,"run",dict(ident=original))
                row=next(t for t in self.api(session,"snapshot")["tasks"] if t["id"]==original)
                ref=dict(task=original,hash=row["hash"],input_hash=json.loads(row["spec"])["input_hash"])
                follow=dict(args,request=uuid4().hex,data=base64.b64encode(b"follow").decode(),chat_receipts=[ref])
                queued=self.api(session,"submit",follow)
                self.api(session,"decide",dict(ident=original,action="revoke"))
                fresh=dict(follow,request=uuid4().hex)
                prior=self.api(session,"snapshot")["tasks"]
                refusal=self.api(session,"submit",fresh,want=412)
                self.assertEqual(refusal,dict(reason="chat_source_withdrawn",registered=False,
                                              request=fresh["request"],project=project))
                self.assertEqual(self.api(session,"submit",follow),queued)
                self.api(session,"submit",dict(follow,data=args["data"]),want=400)
                self.api(session,"run",dict(ident=queued),want=400)
                self.api(session,"submit",fresh,want=403,origin="https://wrong.invalid")
                self.api(session,"submit",dict(fresh,project=self.api(session,"project",dict(title="other"))),want=400)
                for changes in (dict(hash="2"*64),dict(input_hash="3"*64)):
                    self.api(session,"submit",dict(fresh,chat_receipts=[dict(ref,**changes)]),want=400)
                if session==self.personal:
                    self.api(session,"submit",dict(fresh,chat_receipts=[ref,dict(ref,task=uuid4().hex)]),want=400)
                else:
                    self.api(self.personal,"submit",fresh,want=403)
                self.assertEqual(self.api(session,"snapshot")["tasks"],prior)
                self.api(session,"decide",dict(ident=queued,action="revoke"))
                access.app.close_project(project)
                self.api(session,"submit",fresh,want=400)
            self.assertEqual(engine.call_count,2)

    def test_chat_withdrawal_uncertain_source_or_transaction_never_confirms_refusal(self):
        from cognitive_os import studio_tools as tools
        access=self.studio.remote_access
        name,pin="fixture:latest","9"*64
        with patch.object(access,"pins",return_value={name:pin}), \
                patch.object(tools,"describe",return_value=dict(name=name,digest=pin)), \
                patch.object(tools,"preflight"),patch.object(tools,"execute",return_value=b"answer"):
            project=self.api(self.personal,"project",dict(title="synthetic"))
            args=dict(project=project,kind="text",name=name,pin=pin,minimum=8,
                      source="fixture",license_note="fixture",data=base64.b64encode(b"one").decode())
            source=self.api(self.personal,"submit",dict(args,request=uuid4().hex))
            self.api(self.personal,"run",dict(ident=source))
            row=self.api(self.personal,"snapshot")["tasks"][0]
            ref=dict(task=source,hash=row["hash"],input_hash=json.loads(row["spec"])["input_hash"])
            follow=dict(args,request=uuid4().hex,chat_receipts=[ref])
            self.api(self.personal,"decide",dict(ident=source,action="revoke"))
            with patch("cognitive_os.studio._result_transitions",side_effect=OSError):
                self.api(self.personal,"submit",follow,want=400)
            with access.app.transaction() as db:
                db.execute("UPDATE events SET note=? WHERE task=? AND action='review'",("0"*64,source))
            self.api(self.personal,"submit",follow,want=400)
            self.assertEqual([r["id"] for r in self.api(self.personal,"snapshot")["tasks"]],[source])

    def test_duplicate_load_receipt_does_not_expose_hidden_tasks_or_consume_permission(self):
        self.check_duplicate_operation("load")

    def test_duplicate_unload_receipt_is_scoped_to_the_exact_submission(self):
        self.check_duplicate_operation("unload")

    def check_duplicate_operation(self,kind):
        from cognitive_os import studio_tools as tools
        project=self.api(self.test,'project',dict(title='fixture'))
        name,pin="fixture:latest","a"*64
        args=dict(project=project,request=uuid4().hex,kind=kind,data="",name=name,pin=pin,
                  source="fixture",license_note="terms",minimum=12)
        with patch.object(self.studio.remote_access,"pins",return_value={name:pin}), \
                patch.object(tools,"describe",return_value=dict(name=name,digest=pin)), \
                patch.object(tools,"execute") as engine:
            private=self.api(self.personal,"submit",args)
            for session in (self.personal,self.test):
                key=args["request"] if session==self.personal else uuid4().hex
                self.assertEqual(self.api(session,"submit",dict(args,request=key)),key)
                new=uuid4().hex
                refusal=self.api(session,"submit",dict(args,request=new),want=412)
                self.assertEqual(refusal,dict(reason=kind+"_pending",registered=False,
                                              request=new,project=project))
                rows=self.api(session,"snapshot")["tasks"]
                self.assertEqual([(r["id"],r["state"]) for r in rows],[(key,"queued")])
                if session==self.test:self.assertNotIn(private,str(rows))
            engine.assert_not_called()

    def test_gpu_conflicts_keep_original_job_queued_and_redact_other_models(self):
        from cognitive_os import studio_tools as tools
        project=self.api(self.test,'project',dict(title='fixture'))
        name='fixture:latest'
        pin='a'*64
        gpu=dict(status='ok',devices=[dict(memory_free_mib=1)])
        with patch.object(self.studio.remote_access,'pins',return_value={name:pin}), \
             patch.object(tools,'describe',return_value=dict(name=name,digest=pin)), \
             patch.object(tools,'catalog',return_value=[dict(name=name,digest=pin)]), \
             patch.object(tools,'resident',return_value={}) as live, \
             patch.object(tools.inventory,'probe_nvidia',return_value=gpu), \
             patch.object(tools,'execute') as engine:
            ident=self.api(self.test,'submit',dict(project=project,request=uuid4().hex,kind='text',
                data=base64.b64encode(b'hello').decode(),name=name,pin=pin,source='fixture',license_note='fixture',minimum=2))
            original=self.api(self.test,'snapshot')['tasks'][0]['spec']
            for free in (1,None,4):
                gpu['devices'][0]['memory_free_mib']=free
                if free==4:live.return_value={'private-other-model':dict(digest='b'*64)}
                result=self.api(self.test,'run',dict(ident=ident),want=409)
                self.assertNotIn('private-other-model',str(result))
                self.assertEqual([(t['id'],t['state'],t['spec']) for t in self.api(self.test,'snapshot')['tasks']],
                                 [(ident,'queued',original)])
            with patch.object(tools,'diagnostics',return_value=dict(gpu=gpu,loaded=live.return_value,
                               models=[dict(name=name,digest=pin)])):
                info=self.api(self.test,'diagnostics')
                self.assertEqual(info['loaded'],{})
                self.assertNotIn('private-other-model',str(info))
            status,_,data=self.request(self.addr.port,'POST','/api',json.dumps(dict(action='run',args=dict(ident=ident))),
                {'Origin':'http://'+self.addr.netloc,'X-Session':self.addr.fragment,'Content-Type':'application/json'})
            self.assertEqual(status,400)
            self.assertIs(json.loads(data)['resource_conflict'],True)
            self.assertNotIn(b'private-other-model',data)
            engine.assert_not_called()
            live.return_value={}
            engine.return_value=b'fixture answer'
            self.api(self.test,'run',dict(ident=ident))
            current=self.api(self.test,'snapshot')['tasks']
            self.assertEqual([(t['id'],t['state'],t['spec']) for t in current],[(ident,'review',original)])
            result=self.api(self.test,'result',dict(ident=ident,preview=True))
            self.assertEqual(base64.b64decode(result['data']),b'fixture answer')
            self.api(self.test,'run',dict(ident=ident),want=400)
            engine.assert_called_once()

    def test_hidden_gpu_hold_returns_conflict_without_disclosing_its_owner(self):
        from cognitive_os import studio_tools as tools
        project=self.api(self.test,"project",dict(title="fixture"))
        app=self.studio.remote_access.app
        private=app.project("hidden-work")
        name,pin="fixture:latest","a"*64
        with patch.object(self.studio.remote_access,"pins",return_value={name:pin}), \
                patch.object(tools,"describe",return_value=dict(name=name,digest=pin)), \
                patch.object(tools,"preflight") as probe,patch.object(tools,"execute",side_effect=TimeoutError) as engine:
            other=app.submit(private,uuid4().hex,"unload",b"",name,pin=pin)
            ident=self.api(self.test,"submit",dict(project=project,request=uuid4().hex,kind="text",
                data=base64.b64encode(b"demo").decode(),name=name,pin=pin,source="fixture",license_note="fixture",minimum=2))
            with self.assertRaises(TimeoutError):app.run(other)
            app.decide(other,"revoke")
            probe.reset_mock()
            response=self.api(self.test,"run",dict(ident=ident),want=409)
            snap=self.api(self.test,"snapshot")
            self.assertEqual([(r["state"],r["id"]) for r in snap["tasks"]],[("queued",ident)])
            for value in (private,other,"hidden-work","unknown"):
                self.assertNotIn(value,str((response,snap)))
            probe.assert_not_called()
            engine.assert_called_once()

    def test_busy_gpu_refuses_request_without_queueing_for_later(self):
        from cognitive_os.remote_access import Denied
        from concurrent.futures import ThreadPoolExecutor
        access=self.studio.remote_access
        def attempt():
            with access.gpu_guard():
                return True
        with ThreadPoolExecutor(1) as pool:
            with self.control.action_lock:
                with self.assertRaises(Denied):
                    pool.submit(attempt).result(timeout=2)
            with patch.object(self.control.worker,'closing',True):
                with self.assertRaises(Denied):attempt()
            self.assertTrue(attempt())

    def test_private_engine_readiness_and_start_never_grants_test_access(self):
        from cognitive_os import studio_tools as tools
        installed=dict(installed=True,owned=False,state='stopped',port_busy=False,pid=123)
        private_model=dict(name='unapproved-private-model',digest='a'*64,bytes=8)
        info=dict(gpu={'status':'not_found','devices':[]},models=None,loaded=None,comfy=None,images=None)
        with patch.object(self.control.services,'status',return_value=installed), \
             patch.object(self.control.runtime,'manual_start') as start, \
             patch.object(tools,'diagnostics',return_value=info), \
             patch.object(tools,'catalog',side_effect=ValueError('offline')) as catalog:
            self.assertEqual(self.api(self.personal,'diagnostics')['engine'],
                             dict(state='stopped',can_start=True,available=None,approved=None))
            self.assertNotIn('engine',self.api(self.test,'diagnostics'))
            self.api(self.test,'engineStart',want=403)
            self.api(self.personal,'engineStart',{'path':'external.exe'},want=403)
            with self.control.action_lock:self.api(self.personal,'engineStart',want=409)
            start.assert_not_called()
            for state,updates in [('missing',dict(installed=False)),('port_busy',dict(port_busy=True)),
                                  ('starting',dict(owned=True))]:
                current=dict(installed);installed.update(updates)
                self.assertEqual(self.api(self.personal,'engineStart')['state'],state)
                installed.clear();installed.update(current)
            start.assert_not_called()
            def started():installed.update(owned=True,state='starting')
            start.side_effect=started
            self.assertEqual(self.api(self.personal,'engineStart')['state'],'starting')
            self.assertEqual(self.api(self.personal,'engineStart')['state'],'starting')
            start.assert_called_once_with()
            info['models']=[]; catalog.side_effect=None;catalog.return_value=[]
            ready=self.api(self.personal,'diagnostics')['engine']
            self.assertEqual(ready,dict(state='ready',can_start=False,available=0,approved=0))
            info['models']=[private_model];catalog.return_value=[private_model]
            personal=self.api(self.personal,'diagnostics')
            self.assertEqual(personal['engine']['available'],1)
            self.assertEqual(personal['engine']['approved'],0)
            self.assertEqual(personal['models'],[])
            self.assertNotIn(private_model['name'],str(personal))
            self.assertNotIn(private_model['name'],str(self.api(self.test,'diagnostics')))
            self.assertEqual(self.api(self.personal,'engineStart')['state'],'ready')
            start.assert_called_once_with()

    def test_official_setup_accepts_only_personal_session_and_persists_one_pin(self):
        from threading import Event
        from cognitive_os import official_model_setup as setup
        access=self.studio.remote_access
        pin='c'*64
        service=dict(installed=True,owned=True,state='ready',port_busy=True)
        prior={'test':{'test-existing':'a'*64},'personal':{'owner-existing':'b'*64}}
        with access.db() as db:
            db.execute('UPDATE settings SET models=? WHERE id=1',(json.dumps(prior),))
        self.control.services.root=self.root
        fixture={'model':setup.MODEL_NAME,'source_sha256':setup.MODEL_SHA,'digest':pin,
                 'answer':'12','eval_count':2,'gpu_bytes':1024,'engine_version':'fixture'}
        entered,release=Event(),Event()
        def install(root,authorized,stage):
            entered.set()
            if not release.wait(8):raise ValueError('fixture timeout')
            authorized()
            return False
        with patch.object(setup,'supported',return_value=True), \
             patch.object(setup,'install_engine',side_effect=install) as installed, \
             patch.object(setup,'import_model',return_value=pin), \
             patch.object(setup,'inference',return_value=fixture), \
             patch.object(setup.ollama_adapter,'status',return_value={'api':'ready'}), \
             patch.object(setup.studio_tools,'resident',return_value={}), \
             patch.object(self.control.services,'status',return_value=service), \
             patch.object(self.control.runtime,'manual_start'):
            self.api(self.test,'engineSetupStatus',want=403)
            self.api(self.test,'engineSetupStart',want=403)
            self.api(self.personal,'engineSetupStart',{'url':'https://outside.invalid'},want=403)
            self.assertEqual(self.api(self.personal,'engineSetupStatus')['stage'],'idle')
            try:
                first=self.api(self.personal,'engineSetupStart')
                self.assertEqual(first['stage'],'checking')
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.api(self.personal,'engineSetupStart')['stage'],'checking')
                installed.assert_called_once()
            finally:release.set()
            access.setup.join()
            finished=self.api(self.personal,'engineSetupStatus')
            self.assertEqual(finished['stage'],'completed')
            self.assertEqual(finished['receipt'],fixture)
            self.assertEqual(self.api(self.personal,'engineSetupStart'),finished)
            installed.assert_called_once()
            self.assertEqual(access.config()[2],{'test':prior['test'],
                'personal':dict(prior['personal'])|{setup.MODEL_NAME:pin}})
            self.api(self.test,'submit',dict(project='a'*32,request='b'*32,kind='text',data='',
                      name=setup.MODEL_NAME,pin=pin),want=403)
            # Reopening the journal neither retries nor alters the receipt.
            self.assertEqual(setup.OfficialSetup(access).status(),finished)

    def test_official_setup_stops_on_revocation_and_preserves_grants(self):
        from threading import Event
        from cognitive_os import official_model_setup as setup
        access=self.studio.remote_access
        self.control.services.root=self.root
        entered,release=Event(),Event()
        def install(root,authorized,stage):
            entered.set()
            if not release.wait(8):raise ValueError('fixture timeout')
            authorized()
        with patch.object(setup,'supported',return_value=True), \
             patch.object(setup,'install_engine',side_effect=install), \
             patch.object(self.control.services,'status',return_value=dict(owned=False,port_busy=False)), \
             patch.object(self.control.runtime,'manual_start') as start:
            try:
                self.api(self.personal,'engineSetupStart')
                self.assertTrue(entered.wait(2))
                self.owner('revoke',name='private-owner')
            finally:release.set()
            access.setup.join();start.assert_not_called()
            self.assertEqual(access.setup.status()['stage'],'failed')
            self.assertEqual(access.config()[2],{'test':{},'personal':{}})
            self.api(self.personal,'engineSetupStatus',want=403)
        with access.db() as db:
            db.execute("UPDATE official_model_setup SET stage='model_download' WHERE id=1")
        self.assertEqual(setup.OfficialSetup(access).status()['stage'],'interrupted')

    def test_handoff_is_test_only_and_stops_without_retiring_data(self):
        headers={'Host':HOST,'Origin':'https://'+HOST,'Content-Type':'application/x-www-form-urlencoded',
                 'Cf-Access-Jwt-Assertion':self.personal[2]}
        body=urlencode({'name':'private-owner','password':PASSWORD+'p'})
        before=self.owner('status')['sessions']
        self.assertEqual(self.request(self.remote_port,'POST','/handoff',body,headers)[0],403)
        self.assertEqual(self.owner('status')['sessions'],before)
        self.assertEqual(self.request(self.remote_port,'GET','/handoff',
                                     headers={**headers,'Cookie':self.personal[0]})[0],403)
        headers['Cf-Access-Jwt-Assertion']=self.test[2]
        self.assertEqual(self.request(self.remote_port,'GET','/handoff',
                                     headers={**headers,'Cookie':self.test[0]})[1]['Location'],'/remote-control')
        for action in ('handoffStart','handoffStatus','handoffConfirm'):
            self.api(self.personal,action,want=403)
        extra=self.login('company-test',PASSWORD)
        project=self.api(self.test,'project',{'title':'retained'})
        self.api(self.test,'remoteOwner',{'operation':'pauseTest'},want=403)
        state=self.owner('pauseTest')
        self.assertTrue(state['listening'])
        self.assertEqual([r['role'] for r in state['sessions']],['personal'])
        for session in (self.test,extra):
            self.api(session,'snapshot',want=403)
        self.assertEqual(self.request(self.remote_port,'POST','/handoff',
                         urlencode({'name':'company-test','password':PASSWORD}),headers)[0],403)
        self.assertIn(project,[r['id'] for r in self.api(self.personal,'snapshot')['projects']])
        self.owner('account',name='company-test',password=PASSWORD+'2',hours=1,role='test',identity='service:fixture.access')
        self.api(self.test,'snapshot',want=403)
        fresh=self.login('company-test',PASSWORD+'2')
        self.assertEqual(self.api(fresh,'snapshot')['projects'][0]['id'],project)

    def test_handoff_receipt_requires_same_session_real_work_and_fresh_nonce(self):
        other=self.login('company-test',PASSWORD)
        proof=self.api(self.test,'handoffStart')
        task=proof['task']
        self.api(self.test,'handoffConfirm',dict(proof,batch='0'*32),want=403)
        project=self.api(self.test,'project',{'title':'fixture'})
        self.api(self.test,'submit',dict(project=project,request=task,kind='report',
                      data=base64.b64encode(b'id,amount\na,9\na,\na,-2\n').decode()))
        self.api(self.test,'run',{'ident':task})
        data=self.api(self.test,'result',{'ident':task,'preview':True})
        self.api(self.test,'decide',dict(ident=task,action='accept',
                 note=hashlib.sha256(base64.b64decode(data['data'])).hexdigest()))
        self.api(self.test,'close',{'project':project})
        self.api(self.test,'result',{'ident':task})
        uploaded=self.api(self.test,'vaultUpload',dict(name='check.txt',
                          data=base64.b64encode(('Cognitive OS test '+task).encode()).decode()))
        args=dict(proof,batch=uploaded['batch'])
        self.api(self.test,'handoffConfirm',args,want=403)
        item,=self.api(self.test,'vaultList')
        self.api(self.test,'vaultSearchContent',dict(query=task,selection=[[item['batch'],item['occurrence']]]))
        self.assertEqual(self.download(other,item,Range='bytes=0-')[0],206)
        self.assertEqual(self.download(self.test,item,Range='bytes=0-2')[0],206)
        self.api(self.test,'handoffConfirm',args,want=403)
        self.assertEqual(self.download(self.test,item,Range='bytes=0-')[0],206)
        self.api(other,'handoffConfirm',args,want=403)
        self.api(self.test,'handoffConfirm',dict(proof,batch='0'*32),want=403)
        receipt=self.api(self.test,'handoffConfirm',args)
        self.assertTrue(receipt['confirmed'])
        self.assertEqual(self.api(self.test,'handoffStatus')['receipt'],task[:8])
        self.api(self.test,'handoffConfirm',args,want=403)
        self.assertEqual(self.api(other,'handoffStatus')['checked_at'],0)
        self.assertEqual([s['checked_at'] for s in self.owner('status')['sessions'] if s['checked_at']],
                         [receipt['confirmed']])
        self.api(self.test,'handoffStart')
        self.api(self.test,'handoffConfirm',args,want=403)
        self.assertEqual(self.api(self.test,'handoffStatus')['checked_at'],0)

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
        project=self.api(self.personal,'project',dict(title='Model readiness fixture'))
        pending=self.api(self.personal,'submit',dict(project=project,request=uuid4().hex,kind='import',
                         data='',asset=private['asset'],pin=digest,source='synthetic',license_note='fixture'))
        with patch('cognitive_os.studio_tools.catalog',side_effect=ValueError('offline')), \
             patch('cognitive_os.studio_import.install') as install:
            self.api(self.personal,'run',dict(ident=pending),want=409)
            install.assert_not_called()
        alias='registry.ollama.ai/library/STUDIO-'+pending
        with patch('cognitive_os.ollama_adapter.request_json',return_value={'models':[dict(name=alias)]}), \
             patch('cognitive_os.studio_import.install') as install:
            conflict=self.api(self.personal,'run',dict(ident=pending),want=409)
            self.assertIn('勿重复提交',conflict['error'])
            self.assertEqual((conflict['reason'],conflict['ident']),('import_target',pending))
            self.assertNotIn(alias,str(conflict))
            install.assert_not_called()
        self.assertEqual(next(t for t in self.api(self.personal,'snapshot')['tasks'] if t['id']==pending)['state'],'queued')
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
        # A directory-only import remains readable. It cannot establish a
        # new weight binding or replace an existing role pin.
        access=self.studio.remote_access
        task=uuid4().hex
        name='studio-'+task+':latest'
        pin='b'*64
        scope=self.api(self.test,'project',dict(title='Scoped import'))
        self.api(self.test,'submit',dict(project=scope,request=task,kind='import',data='',
                    asset=result['asset'],pin=digest,source='synthetic',license_note='fixture'))
        ready=dict(name=name,digest=pin,size=len(data))
        with patch('cognitive_os.ollama_adapter.request_json',
                   side_effect=[{'models':[]}]*3+[{'models':[ready]}]), \
             patch('cognitive_os.studio_import.upload'), \
             patch('cognitive_os.studio_import.api',return_value={'status':'success'}):
            access.app.run(task)
        self.assertNotIn(name,access.pins('test'))
        with access.db() as db:
            db.execute('UPDATE settings SET self_models=1')
        self.assertNotIn(name,access.pins('test'))
        old=json.loads(access.app.result(task,preview=True)[1])
        self.assertNotIn('weight_check',old)
        self.assertEqual(old['installed']['digest'],pin)
        for reserved in (name,'library/STUDIO-'+task):
            explicit={reserved:'c'*64}
            with access.db() as db:
                db.execute('UPDATE settings SET models=?',(json.dumps(dict(personal={},test=explicit)),))
            self.assertEqual(access.pins('test'),explicit)
            with self.assertRaises(ValueError):
                access.approved('test',name,pin)
        self.assertEqual(access.pins('personal'),{})
        # One failed verification applies to the bytes. It must neither
        # reveal the owner's reference nor send the previously queued item.
        manager=self.studio.remote_access.app.assets
        with manager.db() as db:
            db.execute("INSERT OR REPLACE INTO verification(sha,valid) VALUES(?,0)",(digest,))
        blocked=self.api(self.test,"assetPage")["items"]
        self.assertEqual([(r["id"],r["import_hold"]) for r in blocked],[(result["asset"],"failed")])
        self.assertNotIn(private["asset"],str(blocked))
        self.assertNotIn(str(manager.root),str(blocked))
        with patch("cognitive_os.studio_import.install",side_effect=AssertionError):
            error=self.api(self.personal,"run",dict(ident=pending),want=409)
            self.assertIn("重新校验",error["error"])
            self.assertNotIn(str(manager.root),str(error))
        self.assertEqual(next(t for t in self.api(self.personal,"snapshot")["tasks"] if t["id"]==pending)["state"],"queued")
        bad=stage(self.test,'a'*64)
        self.assertEqual(bad['state'],'failed')
        self.assertEqual(self.api(self.test,'assetPage')['total'],1)
        self.api(self.test,'assetUploadCancel',{'id':bad['id']})
        self.assertEqual(self.sentinel.read_text(),'not an uploaded document')

    def test_upload_continuation_keeps_origin_role_and_old_outstanding_records(self):
        raw=b'GGUF'+bytes([3])+bytes(30)
        args=dict(name="shared.gguf",sha=hashlib.sha256(raw).hexdigest(),size=len(raw))
        def begin(session,source,terms):
            return self.api(session,"assetUploadStart",dict(args,id=uuid4().hex,source=source,license=terms))
        owner=begin(self.personal,"owner-origin","owner-terms")
        first=begin(self.test,"  A  ","test-a")
        second=begin(self.test,"A","test-b")
        access=self.studio.remote_access
        with access.db() as db:
            db.executemany("""INSERT INTO uploads(id,role,name,sha,size,source,license,state)
                VALUES(?,'test','old','a',35,'unused','none','cancelled')""",[(uuid4().hex,) for _ in range(103)])
        rows=self.api(self.test,"assetUploads")
        self.assertEqual(len(rows),100)
        self.assertEqual([(r["id"],r["source"],r["license"]) for r in rows[:2]],
                         [(second["id"],"A","test-b"),(first["id"],"A","test-a")])
        self.assertNotIn(owner["id"],str(rows))
        self.assertNotIn("owner-terms",str(rows))
        self.assertNotIn("remote-test:",str(rows))
        self.assertNotIn(str(self.root),str(rows))
        self.assertNotIn("source",rows[-1])
        self.api(self.test,"assetUploadStart",dict(args,id=first["id"],source="A",license="test-b"),want=403)
        self.assertEqual(self.api(self.test,"assetUploadStatus",dict(id=first["id"])),first)
        self.assertEqual(self.api(self.personal,"assetUploads"),[owner])

    def test_intake_handoff_survives_worker_reply_loss_and_restart(self):
        from tests.test_model_assets import wait
        raw=b'GGUF'+bytes([3])+bytes(30)
        ident=uuid4().hex
        args=dict(name="sample.gguf",id=ident,sha=hashlib.sha256(raw).hexdigest(),size=len(raw),
                  source="sample origin",license="sample terms")
        self.api(self.test,"assetUploadStart",args)
        self.api(self.test,"assetUploadChunk",dict(id=ident,offset=0,data=base64.b64encode(raw).decode()))
        uploads=self.studio.remote_access.assets
        manager=uploads.manager
        finish=lambda:uploads.dispatch("test","assetUploadFinish",dict(id=ident))
        with patch.object(uploads,"prepare_intake",side_effect=OSError("fixture")):
            with self.assertRaises(OSError):finish()
        self.assertEqual(manager.page()["history"],[])
        self.assertEqual(uploads.sync("test",ident)["state"],"receiving")
        with patch.object(manager,"_start_locked",side_effect=OSError("fixture")):
            with self.assertRaises(OSError):finish()
        self.assertEqual(uploads.sync("test",ident)["state"],"interrupted")
        self.assertEqual(manager.page()["total"],0)
        start=manager.start_verified_upload
        def missing_response(*args,**kwargs):
            job=start(*args,**kwargs)
            row=uploads.upload_row("test",ident)
            self.assertEqual((row["state"],row["token"]),("importing",job["token"]))
            self.assertEqual(wait(manager)["state"],"done")
            raise OSError("fixture lost response")
        with patch.object(manager,"start_verified_upload",missing_response):
            with self.assertRaises(OSError):finish()
        item=manager.page()["items"][0]
        self.assertTrue(uploads.path(ident).exists())
        self.close_ship()
        self.open_ship()
        uploads=self.studio.remote_access.assets
        with patch.object(uploads.manager,"start_verified_upload",side_effect=AssertionError):
            result=uploads.sync("test",ident)
            self.assertEqual((result["state"],result["asset"]),("done",item["id"]))
            self.assertEqual(finish(),result)
        self.assertFalse(uploads.path(ident).exists())
        self.assertEqual(uploads.manager.page()["total"],1)
        self.assertNotIn("source",result)
        self.assertEqual(uploads.page("test",{})["history"],[])
        row=uploads.page("test",{})["items"][0]
        self.assertEqual((row["source"],row["license"]),("remote-test:"+ident+" · sample origin","sample terms"))

    def test_unavailable_registered_bytes_hold_only_that_upload_without_grant(self):
        from tests.test_model_assets import wait
        raw=b'GGUF'+bytes([3])+bytes(30)
        ident=uuid4().hex
        args=dict(name="same.gguf",id=ident,sha=hashlib.sha256(raw).hexdigest(),size=len(raw),
                  source="sample",license="terms")
        other=uuid4().hex
        uploads=self.studio.remote_access.assets
        manager=uploads.manager
        self.api(self.test,"assetUploadStart",dict(args,id=other))
        self.api(self.test,"assetUploadStart",args)
        self.api(self.test,"assetUploadChunk",dict(id=ident,offset=0,data=base64.b64encode(raw).decode()))
        start=manager.start_verified_upload
        def interrupt(*args,**kwargs):
            start(*args,**kwargs)
            self.assertEqual(wait(manager)["state"],"done")
            raise OSError("lost reply")
        with patch.object(manager,"start_verified_upload",interrupt):
            with self.assertRaises(OSError):
                uploads.dispatch("test","assetUploadFinish",dict(id=ident))
        blob=manager.blob(args["sha"])
        blob.rename(self.root/"fixture-detached")
        self.assertEqual({r["id"]:r["state"] for r in self.api(self.test,"assetUploads")},
                         {ident:"interrupted",other:"receiving"})
        self.assertEqual(self.api(self.test,"assetPage")["total"],0)
        self.assertEqual(uploads.path(ident).read_bytes(),raw)
        self.assertEqual(self.api(self.test,"assetUploadCancel",dict(id=ident))["state"],"cancelled")
        with uploads.access.db() as db:
            db.execute("UPDATE uploads SET source='no-prefix' WHERE id=?",(other,))
        self.assertNotIn("source",self.api(self.test,"assetUploadStatus",dict(id=other)))
        self.api(self.test,"assetUploadChunk",dict(id=other,offset=0,data=base64.b64encode(raw).decode()),want=403)
        self.api(self.test,"assetUploadFinish",dict(id=other),want=403)

    def test_update_defers_for_nonrestorable_remote_access(self):
        self.assertEqual(self.api(self.test,'updateStatus')['restart_hold'],'origin_resume_disabled')
        self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},
                   protected_transport=True,resume=True,team=TEAM,audience=AUD)
        session=self.login('company-test',PASSWORD)
        self.assertIsNone(self.api(session,'updateStatus')['restart_hold'])
        connector=self.config.parent/'.cognitive-os'/'remote-tunnel'/'connector.json'
        connector.write_text(json.dumps({'sha':'1'*64,'resume':False}))
        self.assertEqual(self.api(session,'updateStatus')['restart_hold'],'connector_resume_disabled')
        self.owner('connectorStop')
        self.assertIsNone(self.api(session,'updateStatus')['restart_hold'])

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

    def start_upload(self,session,data,name='file.txt'):
        from cognitive_os.remote_vault import CHUNK
        args=dict(id=uuid4().hex,name=name,size=len(data),
                  chunks=[hashlib.sha256(data[i:i+CHUNK]).hexdigest() for i in range(0,len(data),CHUNK)])
        self.assertEqual(self.api(session,'vaultStart',args)['received'],0)
        return args

    def upload_chunk(self,session,ident,offset,data,want=200):
        cookie,csrf,identity=session
        status,_,result=self.request(self.remote_port,'POST',f'/vault-chunk/{ident}/{offset}',data,
            {'Host':HOST,'Cookie':cookie,'Cf-Access-Jwt-Assertion':identity,'Origin':'https://'+HOST,
             'X-Session':csrf,'Content-Type':'application/octet-stream'})
        self.assertEqual(status,want)
        return json.loads(result)

    def download(self,session,item,**headers):
        cookie,_,identity=session
        index=item['occurrence'].split(':')[1]
        return self.request(self.remote_port,'GET',f"/vault-content/{item['batch']}/{index}",headers={
            'Host':HOST,'Cookie':cookie,'Cf-Access-Jwt-Assertion':identity,**headers})

    def finish_upload(self,session,ident,want='done'):
        args={'id':ident}
        state=self.api(session,'vaultFinish',args)
        deadline=time.monotonic()+25
        while state['state']=='verifying' and time.monotonic()<deadline:
            time.sleep(.05)
            state=self.api(session,'vaultStatus',args)
        self.assertEqual(state['state'],want)
        return state

    def test_vault_binary_resume_reboot_replay_and_range(self):
        from cognitive_os.remote_vault import CHUNK
        self.owner('enable',host=HOST,hours=1,models={'test':{},'personal':{}},
                   protected_transport=True,resume=True,team=TEAM,audience=AUD)
        session=self.login('company-test',PASSWORD)
        payload=(b'x'*1023+b'\n')*8192+b'final evidence\n'
        args=self.start_upload(session,payload,'验收.txt')
        uid=args['id']
        self.upload_chunk(session,uid,CHUNK,payload[:CHUNK],403)
        self.upload_chunk(session,uid,0,b'y'*CHUNK,403)
        self.upload_chunk(session,uid,0,payload[:CHUNK])
        self.assertEqual(self.upload_chunk(session,uid,0,payload[:CHUNK])['received'],CHUNK)
        self.api(session,'vaultFinish',{'id':uid},want=403)
        self.close_ship()
        # Crash after data write, before commit of the next acknowledged offset.
        staged=self.config.parent/'.cognitive-os'/'remote-vault-staging'/uid/'验收.txt'
        with staged.open('ab') as f:f.write(b'partial')
        self.open_ship()
        self.remote_port=self.owner('status')['port']
        session=self.login('company-test',PASSWORD)
        private=self.login('private-owner',PASSWORD+'p')
        self.api(private,'vaultStatus',{'id':uid},want=403)
        self.upload_chunk(private,uid,CHUNK,payload[:CHUNK],403)
        self.assertEqual(self.api(session,'vaultStart',args)['received'],CHUNK)
        self.api(session,'vaultStart',{**args,'chunks':['0'*64]*3},want=403)
        for i in range(CHUNK,len(payload),CHUNK):
            self.upload_chunk(session,uid,i,payload[i:i+CHUNK])
        result=self.finish_upload(session,uid)
        self.assertEqual(result['sha'],hashlib.sha256(payload).hexdigest())
        self.assertEqual(self.finish_upload(session,uid),result)
        item,=self.api(session,'vaultList')
        self.assertEqual(self.download(private,item)[0],403)
        self.assertEqual(self.download(session,item,Range='bytes=99999999-')[0],416)
        code,headers,tail=self.download(session,item,Range=f'bytes={2*CHUNK}-')
        self.assertEqual((code,tail),(206,b'final evidence\n'))
        self.assertEqual(headers['ETag'],'"'+item['sha']+'"')
        self.assertEqual(self.download(session,item)[2],payload)
        self.assertFalse(staged.exists())
        search=self.api(session,'vaultSearchContent',{'selection':[[item['batch'],item['occurrence']]],'query':'final'})
        self.assertEqual(search['verified_bytes'],len(payload))
        self.assertEqual(search['hits'][0]['location'],{'line':8193})
        self.assertNotIn('history_head',search)

    def test_vault_receipt_recovery_corruption_and_scope_retirement(self):
        from cognitive_os.remote_vault import VaultTransfers
        from cognitive_os.vault_cli import opened
        data=b'one object'
        uid=self.start_upload(self.test,data)['id']
        self.upload_chunk(self.test,uid,0,data)
        with patch.object(VaultTransfers,'complete',side_effect=OSError('interrupted')):
            self.finish_upload(self.test,uid,'retry')
        self.api(self.test,'vaultCancel',{'id':uid},want=403)
        self.finish_upload(self.test,uid)
        item,=self.api(self.test,'vaultList')
        with opened(self.config) as vault:
            p=vault.root/'objects'/'remote-test'/item['sha']
            p.write_bytes(b'!'*len(data))
        self.assertEqual(self.download(self.test,item)[0],403)
        p.write_bytes(data)
        left=self.start_upload(self.test,data)['id']
        self.upload_chunk(self.test,left,0,data)
        private=self.start_upload(self.personal,data)['id']
        self.upload_chunk(self.personal,private,0,data)
        result=self.owner('retireTest',confirm='RETIRE_TEST_SCOPE')
        self.assertEqual(result['vault_transfers_cancelled'],1)
        self.assertEqual(result['vault_withdrawn'],1)
        self.assertEqual(self.download(self.test,item)[0],401)
        self.owner('account',name='company-test',password=PASSWORD,hours=1,role='test',identity='service:fixture.access')
        other=self.login('company-test',PASSWORD)
        self.assertEqual(self.api(other,'vaultTransfers'),[])
        self.api(other,'vaultStatus',{'id':uid},want=403)
        self.assertEqual(self.download(other,item)[0],403)
        self.finish_upload(self.personal,private)

    def test_vault_reserved_quota_and_wrong_file(self):
        from cognitive_os.remote_vault import TEST_LIMIT,CHUNK
        args=dict(id=uuid4().hex,name='x.dat',size=TEST_LIMIT,chunks=['0'*64]*(TEST_LIMIT//CHUNK))
        self.api(self.test,'vaultStart',{**args,'name':'../x.dat'},want=403)
        self.api(self.test,'vaultStart',args)
        self.api(self.test,'vaultUpload',dict(name='a.txt',data='YQ=='),want=403)
        self.api(self.test,'vaultCancel',{'id':args['id']})
        self.api(self.test,'vaultUpload',dict(name='a.txt',data='YQ=='))

    def test_vault_existing_named_private_single_file(self):
        from cognitive_os.vault_cli import opened
        with opened(self.config) as vault:
            vault.ingest('original-one','private',self.sentinel)
        item,=self.api(self.personal,'vaultList')
        self.assertEqual(item['name'],self.sentinel.name)
        self.assertEqual(self.api(self.personal,'vaultList',{'query':'outside'}),[item])
        self.assertEqual(self.api(self.personal,'vaultList',{'query':str(self.root)}),[])
        self.assertNotIn(str(self.root),json.dumps(item))
        self.assertEqual(self.download(self.personal,item)[2],self.sentinel.read_bytes())
        self.api(self.personal,'vaultVerify',{'batch':'original-one'})
        self.assertEqual(self.download(self.test,item)[0],403)
        found=self.api(self.personal,'vaultSearchContent',{'selection':[['original-one',item['occurrence']]],'query':'document'})
        self.assertEqual(found['matched_units'],1)

    def test_unqualified_complex_file_never_reaches_local_parser(self):
        self.api(self.test,'vaultUpload',{'name':'sample.pdf','data':'YQ=='})
        item,=self.api(self.test,'vaultList')
        with patch('cognitive_os.file_retrieval.worker_extract') as worker:
            self.api(self.test,'vaultSearchContent',
                     {'selection':[[item['batch'],item['occurrence']]],'query':'a'},want=403)
            worker.assert_not_called()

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
