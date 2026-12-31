import test from 'node:test';
import assert from 'node:assert/strict';
import worker from './worker.mjs';
const host = 'unit.fixture.workers.dev', base = 'https://' + host, aud = 'a'.repeat(64);
const jwt = 'fixture.header.signature', ctx = {access:{aud}};
const auth = {'cf-access-jwt-assertion':jwt};
function fixture(response = () => new Response('ok')) {
  const seen = [];
  const env = {PUBLIC_HOST:host, ACCESS_AUD:aud, COGNITIVE_ORIGIN:{async fetch(r){seen.push(r); return response(r);}}};
  return {seen, env, call:(path,init={},context=ctx)=>worker.fetch(new Request(base+path,{...init,headers:{...auth,...init.headers}}),env,context)};
}
test('no binding, no Access, wrong audience, malformed JWT, alternate host never call origin', async()=>{
 const f=fixture();
 assert.equal((await f.call('/',{},{})).status,403);
 assert.equal((await f.call('/',{},{access:{aud:'b'.repeat(64)}})).status,403);
 assert.equal((await f.call('/',{headers:{'cf-access-jwt-assertion':'bad'}})).status,403);
 assert.equal((await worker.fetch(new Request('https://other.fixture.workers.dev/',{headers:auth}),f.env,ctx)).status,403);
 assert.equal((await worker.fetch(new Request(base,{headers:auth}),{...f.env,COGNITIVE_ORIGIN:undefined},ctx)).status,503);
 assert.equal(f.seen.length,0);
});
test('only fixed host path, JWT and app cookie, range and csrf headers pass',async()=>{
 const f=fixture(()=>new Response('abc',{status:206,headers:{'Content-Range':'bytes 0-2/9','ETag':'"a"','Cache-Control':'public'}}));
 const res=await f.call('/vault-content/abc/1',{headers:{cookie:'CF_Authorization=secret; __Host-CognitiveRemote=session; x=y',range:'bytes=0-2','if-range':'"a"','x-session':'csrf','x-forwarded-host':'evil','authorization':'secret','cf-access-client-secret':'secret'}});
 const r=f.seen[0]; assert.equal(r.url,'http://'+host+'/vault-content/abc/1');
 assert.equal(r.headers.get('cookie'),'__Host-CognitiveRemote=session');
 assert.equal(r.headers.get('cf-access-jwt-assertion'),jwt);
 for(const k of ['x-forwarded-host','authorization','cf-access-client-secret'])assert.equal(r.headers.has(k),false);
 assert.equal(r.headers.get('range'),'bytes=0-2');assert.equal(r.headers.get('if-range'),'"a"');
 assert.equal(res.status,206);assert.equal(res.headers.get('content-range'),'bytes 0-2/9');assert.match(res.headers.get('cache-control'),/no-store/);
 assert.equal(await res.text(),'abc');
});
test('POST body is exact, redirect and secure cookie preserved without follow',async()=>{
 const f=fixture(()=>new Response(null,{status:303,headers:{location:'/remote-control','set-cookie':'__Host-CognitiveRemote=abc; Secure; HttpOnly; SameSite=Strict; Path=/'}}));
 const res=await f.call('/handoff',{method:'POST',headers:{origin:base,'content-type':'application/x-www-form-urlencoded'},body:'name=test&password=fixture'});
 assert.equal(f.seen[0].redirect,'manual');assert.equal(await f.seen[0].text(),'name=test&password=fixture');
 assert.equal(f.seen[0].headers.get('content-length'),'26');
 assert.equal(res.status,303);assert.equal(res.headers.get('location'),'/remote-control');assert.match(res.headers.get('set-cookie'),/HttpOnly/);
});
test('cross origin, duplicate cookie, unsupported methods, queries and over-limit rejected',async()=>{
 const f=fixture();
 for (const [path,init,status] of [
  ['/api',{method:'POST',headers:{origin:'https://evil.invalid'},body:'x'},403],
  ['/api',{method:'POST',headers:{origin:base,'sec-fetch-site':'cross-site'},body:'x'},403],
  ['/',{headers:{cookie:'__Host-CognitiveRemote=a; __Host-CognitiveRemote=b'}},403],
  ['/',{method:'DELETE'},405],['/?target=evil',{},403],
  ['/handoff',{method:'POST',headers:{origin:base},body:'x'.repeat(4097)},413],
  ['/vault-chunk/'+'a'.repeat(32)+'/0',{method:'POST',headers:{origin:base},body:new Uint8Array(4*1024*1024+1)},413],
  ['/api',{method:'POST',headers:{origin:base},body:new Uint8Array(12*1024*1024+1)},413]
 ]) assert.equal((await f.call(path,init)).status,status,path);
 assert.equal(f.seen.length,0);
});
test('origin errors and unexpected redirects fail without retry',async()=>{
 const f=fixture(()=>{throw Error('private address');});
 assert.equal((await f.call('/')).status,502);assert.equal(f.seen.length,1);
 const g=fixture(()=>new Response(null,{status:303,headers:{location:'https://evil.invalid'}}));
 assert.equal((await g.call('/')).status,502);assert.equal(g.seen.length,1);
});
test('binary chunk forwarded exactly',async()=>{
 const f=fixture(); const body=new Uint8Array(4*1024*1024);body[123]=99;
 assert.equal((await f.call('/vault-chunk/'+'a'.repeat(32)+'/0',{method:'POST',headers:{origin:base,'content-type':'application/octet-stream','x-session':'x'},body})).status,200);
 assert.deepEqual(new Uint8Array(await f.seen[0].arrayBuffer()),body);
});
test('pinned free gateway signs exact local identity, rejects spoofing and strips credentials',async()=>{
 const {generateKeyPairSync,createHash,verify}=await import('node:crypto');
 const keys=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
 const f=fixture(), secret='X'.repeat(43);
 Object.assign(f.env,{GATEWAY_MODE:'pinned-v1',GATEWAY_AUD:aud,
  GATEWAY_IDENTITIES:JSON.stringify([{username:'owner',sha256:createHash('sha256').update(secret).digest('hex'),identity:'service:domainless-owner'}]),
  GATEWAY_SIGNING_KEY:keys.privateKey.export({format:'der',type:'pkcs8'}).toString('base64')});
 assert.equal((await f.call('/',{},{})).status,401);
 assert.equal((await f.call('/',{headers:{authorization:'Basic '+btoa('owner:'+'Y'.repeat(43))}},{})).status,401);
 assert.equal(f.seen.length,0);
 const res=await f.call('/',{headers:{authorization:'Basic '+btoa('owner:'+secret)}},{});
 assert.equal(res.status,200); const out=f.seen[0]; assert.equal(out.headers.has('authorization'),false);
 const [h,b,s]=out.headers.get('cf-access-jwt-assertion').split('.');
 const c=JSON.parse(Buffer.from(b,'base64url')); assert.equal(c.sub,'service:domainless-owner');assert.equal(c.aud,aud);
 assert.equal(c.iss,'urn:cognitive-os:domainless-gateway:v1');assert.equal(c.exp-c.iat,30);
 assert.equal(verify('sha256',Buffer.from(h+'.'+b),{key:keys.publicKey,dsaEncoding:'ieee-p1363'},Buffer.from(s,'base64url')),true);
 assert.equal((await f.call('/api',{method:'POST',headers:{authorization:'Basic '+btoa('owner:'+secret),origin:'https://evil.invalid'},body:'x'},{})).status,403);
 assert.equal(f.seen.length,1);
 delete f.env.GATEWAY_SIGNING_KEY;
 assert.equal((await f.call('/',{headers:{authorization:'Basic '+btoa('owner:'+secret)}},{})).status,503);
});
test('HTTPS form issues only a short lived authenticated gateway cookie, preserving app isolation',async()=>{
 const {generateKeyPairSync,createHash,verify}=await import('node:crypto');
 const keys=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
 const f=fixture(), secret='X'.repeat(43), hash=x=>createHash('sha256').update(x).digest('hex');
 const identities=[{username:'owner',sha256:hash('Y'.repeat(43)),identity:'service:domainless-owner'},
  {username:'handoff',sha256:hash(secret),identity:'service:domainless-handoff'}];
 Object.assign(f.env,{GATEWAY_MODE:'pinned-v1',GATEWAY_AUD:aud,GATEWAY_IDENTITIES:JSON.stringify(identities),
  GATEWAY_SIGNING_KEY:keys.privateKey.export({format:'der',type:'pkcs8'}).toString('base64')});
 const initial=await f.call('/handoff',{},{}); assert.equal(initial.status,401);
 assert.equal(initial.headers.has('www-authenticate'),false);
 assert.equal(initial.headers.get('referrer-policy'),'same-origin');
 assert.match(await initial.text(),/action="\/_gateway\/login"/);
 assert.match(initial.headers.get('content-security-policy'),/frame-ancestors 'none'/);
 const login=(body,origin=base,headers={})=>f.call('/_gateway/login',{method:'POST',headers:{origin,'content-type':'application/x-www-form-urlencoded',...headers},body},{});
 assert.equal((await login('username=handoff&password='+'Y'.repeat(43))).status,401);
 assert.equal((await login('username=handoff&password='+secret,'https://evil.invalid')).status,403);
 assert.equal((await login('username=handoff&password='+secret,'null')).status,403);
 assert.equal((await login('username=handoff&password='+secret,base,{'sec-fetch-site':'cross-site'})).status,403);
 assert.equal((await login('username=handoff&username=owner&password='+secret)).status,401);
 assert.equal(f.seen.length,0);
 const valid=await login('username=handoff&password='+secret);
 assert.equal(valid.status,303);assert.equal(valid.headers.get('location'),'/handoff');
 const [set,clear]=valid.headers.getSetCookie();
 assert.match(set,/Max-Age=1800; Path=\/; Secure; HttpOnly; SameSite=Strict/);
 assert.match(clear,/__Host-CognitiveRemote=; Max-Age=0/);
 const cookie=set.split(';')[0], call=(c)=>f.call('/handoff',{headers:{cookie:c}}, {});
 assert.equal((await call(cookie+'; __Host-CognitiveRemote=fixture')).status,200);
 let out=f.seen[0];assert.equal(out.headers.get('cookie'),'__Host-CognitiveRemote=fixture');
 const [h,b,s]=out.headers.get('cf-access-jwt-assertion').split('.');
 assert.equal(JSON.parse(Buffer.from(b,'base64url')).sub,'service:domainless-handoff');
 assert.equal(verify('sha256',Buffer.from(h+'.'+b),{key:keys.publicKey,dsaEncoding:'ieee-p1363'},Buffer.from(s,'base64url')),true);
 assert.equal((await call(cookie+'; '+cookie)).status,401);
 const [payload,mac]=cookie.split('=')[1].split('.');
 const forged=Buffer.from(JSON.stringify({...JSON.parse(Buffer.from(payload,'base64url')),u:'owner'})).toString('base64url');
 assert.equal((await call('__Host-CognitiveGateway='+forged+'.'+mac)).status,401);
 assert.equal((await call(cookie.slice(0,-1)+(cookie.endsWith('A')?'B':'A'))).status,401);
 const originalNow=Date.now;
 try {Date.now=()=>originalNow()+1801*1000; assert.equal((await call(cookie)).status,401);}
 finally {Date.now=originalNow;}
 identities[1].sha256=hash('Z'.repeat(43));f.env.GATEWAY_IDENTITIES=JSON.stringify(identities);
 assert.equal((await call(cookie)).status,401);
 assert.equal(f.seen.length,1);
});

test('only exact chat link attribution on entry GET is redirected; no query reaches origin',async()=>{
 const f=fixture();
 for (const path of ['/','/handoff']) {
   const res=await f.call(path+'?utm_source=chatgpt.com',{},{});
   assert.equal(res.status,303);assert.equal(res.headers.get('location'),path);
 }
 for(const [path,method] of [
  ['/?utm_source=chatgpt.com&token=x','GET'],['/?utm_source=chatgpt.com&utm_source=chatgpt.com','GET'],
  ['/?utm_source=another','GET'],['/remote-control?utm_source=chatgpt.com','GET'],
  ['/?utm_source=chatgpt.com','POST'],['/handoff?utm_source=chatgpt.com','HEAD']
 ])assert.equal((await f.call(path,{method},{})).status,403);
 assert.equal(f.seen.length,0);
});

test('optional admin form is throttled, produces only owner gateway cookie and never bypasses origin app login',async()=>{
 const {generateKeyPairSync,createHash,createHmac}=await import('node:crypto');
 const keys=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
 const f=fixture(r=>r.method==='POST'?new Response('denied',{status:403}):new Response('independent app login',{status:200}));
 const password='Synthetic-fixture-123',pepper='ab'.repeat(32);
 const hash=x=>createHash('sha256').update(x).digest('hex');
 let calls=0,allowed=true;
 Object.assign(f.env,{GATEWAY_MODE:'pinned-v1',GATEWAY_AUD:aud,
  GATEWAY_IDENTITIES:JSON.stringify([{username:'owner',sha256:hash('Y'.repeat(43)),identity:'service:domainless-owner'},
   {username:'handoff',sha256:hash('X'.repeat(43)),identity:'service:domainless-handoff'}]),
  GATEWAY_SIGNING_KEY:keys.privateKey.export({format:'der',type:'pkcs8'}).toString('base64'),
  GATEWAY_ADMIN_CREDENTIAL:JSON.stringify({pepper,proof:createHmac('sha256',Buffer.from(pepper,'hex')).update(password).digest('hex')}),
  GATEWAY_ADMIN_LIMIT:{async limit({key}){assert.equal(key,'admin-login');calls++;return {success:allowed}}}});
 const login=(username,password)=>f.call('/_gateway/login',{method:'POST',headers:{origin:base,'content-type':'application/x-www-form-urlencoded'},body:new URLSearchParams({username,password})},{});
 assert.equal((await login('admin','incorrect-password')).status,401);
 allowed=false;assert.equal((await login('admin',password)).status,401);
 allowed=true;assert.equal((await f.call('/',{headers:{authorization:'Basic '+btoa('admin:'+password)}},{})).status,401);
 const ok=await login('admin',password);
 assert.equal(ok.status,303);assert.equal(ok.headers.get('location'),'/');
 const [set,clear]=ok.headers.getSetCookie();assert.match(clear,/__Host-CognitiveRemote=; Max-Age=0/);
 assert.equal(calls,3);assert.equal(f.seen.length,1);
 assert.equal(f.seen[0].url,'http://'+host+'/login');
 assert.equal(f.seen[0].headers.has('cookie'),false);
 assert.equal(await f.seen[0].text(),new URLSearchParams({name:'admin',password}).toString());
 assert.match(set,/Max-Age=28800/);
 const cookie=set.split(';')[0];
 const res=await f.call('/',{headers:{cookie}},{});assert.equal(await res.text(),'independent app login');
 const r=f.seen[1];assert.equal(r.headers.has('cookie'),false);
 const claims=JSON.parse(Buffer.from(r.headers.get('cf-access-jwt-assertion').split('.')[1],'base64url'));
 assert.equal(claims.sub,'service:domainless-owner');
 delete f.env.GATEWAY_ADMIN_LIMIT;
 assert.equal((await login('admin',password)).status,401);
 assert.equal((await f.call('/',{headers:{cookie}},{})).status,401);
 assert.equal((await login('handoff','X'.repeat(43))).status,303);
 assert.equal((await login('owner','Y'.repeat(43))).status,303);
});

test('admin single-submit issues application cookie only from valid origin response; no retry or forged app session',async()=>{
 const {generateKeyPairSync,createHash,createHmac}=await import('node:crypto');
 const keys=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
 const password='Synthetic-fixture-321',pepper='cd'.repeat(32), appToken='T'.repeat(43);
 let mode='ok';
 const f=fixture(r=>{
   if(r.method==='GET')return new Response('private workbench');
   if(mode==='throw')throw Error('origin offline');
   if(mode==='badcookie')return new Response(null,{status:303,headers:{location:'/', 'set-cookie':'__Host-CognitiveRemote=bad'}});
   if(mode==='redirect')return new Response(null,{status:303,headers:{location:'https://wrong.invalid/'}});
   return new Response(null,{status:303,headers:{location:'/', 'set-cookie':'__Host-CognitiveRemote='+appToken+'; Secure; HttpOnly; SameSite=Strict; Path=/'}});
 });
 Object.assign(f.env,{GATEWAY_MODE:'pinned-v1',GATEWAY_AUD:aud,
 GATEWAY_IDENTITIES:JSON.stringify([{username:'owner',sha256:createHash('sha256').update('Y'.repeat(43)).digest('hex'),identity:'service:domainless-owner'}]),
 GATEWAY_SIGNING_KEY:keys.privateKey.export({format:'der',type:'pkcs8'}).toString('base64'),
 GATEWAY_ADMIN_CREDENTIAL:JSON.stringify({pepper,proof:createHmac('sha256',Buffer.from(pepper,'hex')).update(password).digest('hex')}),
 GATEWAY_ADMIN_LIMIT:{async limit(){return {success:true}}}});
 const login=()=>f.call('/_gateway/login',{method:'POST',headers:{origin:base,'content-type':'application/x-www-form-urlencoded',cookie:'__Host-CognitiveRemote=old-session'},body:new URLSearchParams({username:'admin',password})},{});
 const ok=await login();assert.equal(ok.status,303);assert.equal(ok.headers.get('location'),'/');
 const [g,a]=ok.headers.getSetCookie();assert.match(g,/Max-Age=28800/);
 assert.equal(a,'__Host-CognitiveRemote='+appToken+'; Secure; HttpOnly; SameSite=Strict; Path=/');
 const post=f.seen[0];assert.equal(post.url,'http://'+host+'/login');assert.equal(post.headers.get('origin'),base);
 assert.equal(post.headers.has('cookie'),false);assert.equal(post.headers.has('authorization'),false);
 assert.equal(await post.text(),new URLSearchParams({name:'admin',password}).toString());
 const res=await f.call('/',{headers:{cookie:g.split(';')[0]+'; '+a.split(';')[0]}},{});assert.equal(await res.text(),'private workbench');
 assert.equal(f.seen[1].headers.get('cookie'),'__Host-CognitiveRemote='+appToken);
 for(const failure of ['throw','badcookie','redirect']) {
   mode=failure;const before=f.seen.length;const failed=await login();
   assert.equal(failed.status,401);assert.equal(failed.headers.getSetCookie().length,0);
   assert.equal(f.seen.length,before+1);assert.match(await failed.text(),/本机认证暂时不可用/);
 }
});

test('successful explicit authenticated logout clears both browser cookies; other requests or denied logout do not',async()=>{
 const f=fixture(()=>new Response('{"logged_out":true}',{status:200}));
 const req=action=>f.call('/api',{method:'POST',headers:{origin:base,'content-type':'application/json','x-session':'fixture'},body:JSON.stringify({action,args:{}})});
 const logout=await req('remoteLogout');assert.equal(logout.status,200);
 assert.equal(logout.headers.getSetCookie().length,2);
 assert.match(logout.headers.getSetCookie()[0],/__Host-CognitiveRemote=; Max-Age=0/);
 assert.match(logout.headers.getSetCookie()[1],/__Host-CognitiveGateway=; Max-Age=0/);
 assert.equal((await req('status')).headers.getSetCookie().length,0);
 const denied=fixture(()=>new Response('denied',{status:403}));
 const res=await denied.call('/api',{method:'POST',headers:{origin:base,'content-type':'application/json'},body:JSON.stringify({action:'remoteLogout',args:{}})});
 assert.equal(res.status,403);assert.equal(res.headers.getSetCookie().length,0);
});
