// An optional domainless transport for the existing Cognitive OS remote origin.
// Cloudflare Access authenticates the direct invocation; the origin independently
// validates the signed JWT, host, app session, CSRF and role. No network binding.
const MAX_BODY = 12 * 1024 * 1024;
const APP_COOKIE = "__Host-CognitiveRemote";
const REQUEST_HEADERS = [
  "content-type", "origin", "sec-fetch-site", "x-session", "range", "if-range"
];
const RESPONSE_HEADERS = [
  "content-type", "content-disposition", "content-range", "accept-ranges",
  "etag", "content-security-policy", "referrer-policy", "x-content-type-options"
];
const fail = (status, message) => new Response(message, {
  status, headers: {"Cache-Control": "no-store", "Content-Type": "text/plain; charset=utf-8",
    "X-Content-Type-Options": "nosniff"}
});

const gatewayIssuer = "urn:cognitive-os:domainless-gateway:v1";
const encoder = new TextEncoder();
const b64url = input => btoa(String.fromCharCode(...new Uint8Array(input))).replace(/=/g,"").replace(/\+/g,"-").replace(/\//g,"_");
const jwtPart = obj => b64url(encoder.encode(JSON.stringify(obj)));
const hex = buf => Array.from(new Uint8Array(buf), x => x.toString(16).padStart(2,"0")).join("");
const same = (a,b) => { let d = a.length ^ b.length; for(let i=0;i<a.length;i++) d |= a.charCodeAt(i) ^ (b.charCodeAt(i)||0); return d===0; };
const GATEWAY_COOKIE = "__Host-CognitiveGateway";
const GATEWAY_LOGIN = "/_gateway/login";
const GATEWAY_TTL = 1800;
const gatewayTTL = identity => identity.username === "admin" ? 8*3600 : GATEWAY_TTL;
const formHeaders = {
  "Cache-Control":"no-store", "Content-Type":"text/html; charset=utf-8",
  // Native HTML form POSTs under no-referrer can serialize Origin as null.
  // same-origin still suppresses cross-site referrers and keeps the exact Origin check.
  "X-Content-Type-Options":"nosniff", "Referrer-Policy":"same-origin",
  "Content-Security-Policy":"default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; style-src 'unsafe-inline'"
};
const challenge = (message="请输入专用网关凭据。") => new Response(
  `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cognitive OS · 安全访问</title>
  <style>body{font:16px system-ui,sans-serif;background:#eff6f3;color:#17332f;margin:0;display:grid;min-height:100vh;place-items:center}main{box-sizing:border-box;background:white;padding:2rem;border-radius:16px;width:min(90vw,420px);box-shadow:0 8px 30px #1232}label,input,button{display:block;box-sizing:border-box;width:100%}input,button{font:inherit;padding:12px;border:1px solid #b9cec8;border-radius:8px;margin:8px 0 18px}button{background:#126c5d;color:white;border:0}p{line-height:1.5}</style>
  <main><h1>Cognitive OS</h1><h2>安全网关登录</h2><p>${message}</p>
  <form method="post" action="${GATEWAY_LOGIN}"><label for="gateway-user">网关用户名</label><input id="gateway-user" name="username" autocomplete="username" required maxlength="32">
  <label for="gateway-password">网关密码</label><input id="gateway-password" name="password" type="password" autocomplete="current-password" required maxlength="43">
  <button type="submit">登录</button></form><p>私人账号将同时验证网关和本机应用；独立密码不同时可继续第二步登录。</p></main></html>`,
  {status:401,headers:formHeaders});
const readCookie = (request,name) => {
  const found=(request.headers.get("cookie")||"").split(";").map(x=>x.trim()).filter(x=>x.startsWith(name+"="));
  return found.length===1 ? found[0].slice(name.length+1) : null;
};
async function sessionMac(env, payload, identity) {
  const key=await crypto.subtle.importKey("raw",
    await crypto.subtle.digest("SHA-256",encoder.encode("cognitive-os:gateway-session:v1:"+env.GATEWAY_SIGNING_KEY)),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  return b64url(await crypto.subtle.sign("HMAC",key,encoder.encode(payload+"."+identity.sha256+"."+identity.identity)));
}
async function issueSession(env,identity) {
  const payload=jwtPart({u:identity.username,exp:Math.floor(Date.now()/1000)+gatewayTTL(identity),n:b64url(crypto.getRandomValues(new Uint8Array(16)))});
  return payload+"."+await sessionMac(env,payload,identity);
}
async function verifySession(request,env,identities) {
  const cookie=readCookie(request,GATEWAY_COOKIE);
  if (!cookie || !/^[A-Za-z0-9_-]{1,400}\.[A-Za-z0-9_-]{43}$/.test(cookie)) return null;
  try {
    const [payload,sig]=cookie.split(".");
    const claim=JSON.parse(atob(payload.replace(/-/g,"+").replace(/_/g,"/")));
    const now=Math.floor(Date.now()/1000), identity=identities.find(x=>x.username===claim.u);
    if (!identity || !Number.isSafeInteger(claim.exp) || claim.exp<=now || claim.exp>now+gatewayTTL(identity) || !/^[A-Za-z0-9_-]{22}$/.test(claim.n)) return null;
    return same(sig,await sessionMac(env,payload,identity)) ? identity : null;
  } catch {return null;}
}
async function credentialMatch(identities,user,secret) {
  if (!/^[A-Za-z0-9_-]{1,32}$/.test(user)||!(/^[A-Za-z0-9_-]{43}$/.test(secret)))return null;
  const digest=hex(await crypto.subtle.digest("SHA-256",encoder.encode(secret)));
  return identities.find(x=>same(digest,x.sha256)&&x.username===user)||null;
}
// Optional, separately throttled human login. It only grants the existing
// owner identity at the gateway; the origin must independently authenticate. Existing
// high-entropy owner/handoff credentials and their cookies remain unchanged.
function adminCredential(env, identities) {
  if (!env.GATEWAY_ADMIN_CREDENTIAL || typeof env.GATEWAY_ADMIN_LIMIT?.limit !== "function" ||
      identities.some(x=>x.username==="admin") ||
      !identities.some(x=>x.identity==="service:domainless-owner")) return null;
  try {
    const {pepper,proof}=JSON.parse(env.GATEWAY_ADMIN_CREDENTIAL);
    if (!/^[a-f0-9]{64}$/.test(pepper)||!(/^[a-f0-9]{64}$/.test(proof))) return null;
    return {username:"admin",sha256:proof,identity:"service:domainless-owner",pepper};
  } catch {return null;}
}
async function adminMatch(env, admin, password) {
  if (!admin || typeof password!=="string" || password.length<16 || password.length>43) return null;
  // The proof and random pepper are stored only in a Worker secret, not in
  // source or plaintext. The platform limiter is mandatory, never optional.
  if (!(await env.GATEWAY_ADMIN_LIMIT.limit({key:"admin-login"})).success) return null;
  const key=await crypto.subtle.importKey("raw",Uint8Array.from(admin.pepper.match(/../g),x=>parseInt(x,16)),
    {name:"HMAC",hash:"SHA-256"},false,["sign"]);
  const proof=hex(await crypto.subtle.sign("HMAC",key,encoder.encode(password)));
  return same(proof,admin.sha256)?admin:null;
}
async function signOrigin(env,aud,identity) {
  const key=await crypto.subtle.importKey("pkcs8",Uint8Array.from(atob(env.GATEWAY_SIGNING_KEY),c=>c.charCodeAt(0)),
    {name:"ECDSA",namedCurve:"P-256"},false,["sign"]);
  const iat=Math.floor(Date.now()/1000);
  const unsigned=jwtPart({alg:"ES256",typ:"JWT"})+"."+jwtPart({iss:gatewayIssuer,aud,sub:identity.identity,iat,exp:iat+30});
  const signature=await crypto.subtle.sign({name:"ECDSA",hash:"SHA-256"},key,encoder.encode(unsigned));
  return unsigned+"."+b64url(signature);
}
// The password lives only in a single authorized form request. The origin
// performs its existing password, expiry, role, identity and throttle checks.
// Never forward an existing app cookie, mint an app session, or retry a POST.
async function adminAppCookie(env,aud,url,identity,password) {
  const body=encoder.encode(new URLSearchParams({name:"admin",password}).toString());
  const headers=new Headers({"cf-access-jwt-assertion":await signOrigin(env,aud,identity),
    "origin":url.origin,"sec-fetch-site":"same-origin","content-type":"application/x-www-form-urlencoded",
    "content-length":String(body.byteLength)});
  const response=await env.COGNITIVE_ORIGIN.fetch(new Request("http://"+url.host+"/login",
    {method:"POST",headers,body,redirect:"manual"}));
  // With independent credentials, retain the normal second login screen.
  if(response.status===403)return null;
  if(response.status!==303 || response.headers.get("location")!=="/")throw Error("Unexpected origin login result");
  const cookies=response.headers.getSetCookie().filter(c=>c.startsWith(APP_COOKIE+"="));
  if(cookies.length!==1 || !/^__Host-CognitiveRemote=[A-Za-z0-9_-]{43}; Secure; HttpOnly; SameSite=Strict; Path=\/$/.test(cookies[0]))
    throw Error("Invalid origin session");
  return cookies[0];
}
async function gatewayAuth(request,env,aud,url) {
  if (!env.GATEWAY_IDENTITIES || !env.GATEWAY_SIGNING_KEY) return {error:fail(503,"Gateway not configured")};
  let identities;
  try {
    identities=JSON.parse(env.GATEWAY_IDENTITIES);
    if (!Array.isArray(identities) || identities.length<1 || identities.length>8 ||
      identities.some(x=>!x||!(/^[A-Za-z0-9_-]{1,32}$/.test(x.username))||
        !(/^[a-f0-9]{64}$/.test(x.sha256))||!(/^service:[A-Za-z0-9._-]{1,128}$/.test(x.identity))) ||
      new Set(identities.map(x=>x.username)).size!==identities.length ||
      new Set(identities.map(x=>x.identity)).size!==identities.length) throw Error();
  } catch { return {error:fail(503,"Gateway not configured")}; }
  const admin=adminCredential(env,identities);
  if (url.pathname===GATEWAY_LOGIN) {
    if (request.method==="GET")return {error:challenge()};
    if (request.method!=="POST")return {error:fail(405,"Method rejected")};
    if (request.headers.get("origin")!==url.origin || request.headers.get("sec-fetch-site")==="cross-site")return {error:fail(403,"Origin rejected")};
    if ((request.headers.get("content-type")||"").split(";")[0]!=="application/x-www-form-urlencoded")return {error:fail(415,"Unsupported form")};
    let matched,password;
    try {
      const body=await boundedBody(request,1024);
      if(!body)return {error:fail(413,"Invalid body size")};
      const params=new URLSearchParams(new TextDecoder().decode(body));
      if ([...params].length!==2 || params.getAll("username").length!==1 || params.getAll("password").length!==1)return {error:challenge("网关凭据无效。")};
      password=params.get("password");
      matched=params.get("username")==="admin" ? await adminMatch(env,admin,password) :
        await credentialMatch(identities,params.get("username"),password);
    }catch{return {error:challenge("网关凭据无效。")};}
    if(!matched)return {error:challenge("网关凭据无效。")};
    let appCookie=null;
    if(matched.username==="admin"){
      try { appCookie=await adminAppCookie(env,aud,url,matched,password); }
      catch { return {error:challenge("本机认证暂时不可用，请稍后重试。")}; }
    }
    const session=await issueSession(env,matched);
    const headers=new Headers({"Cache-Control":"no-store","Location":matched.identity==="service:domainless-handoff"?"/handoff":"/"});
    headers.append("Set-Cookie",GATEWAY_COOKIE+"="+session+"; Max-Age="+gatewayTTL(matched)+"; Path=/; Secure; HttpOnly; SameSite=Strict");
    // A new first-layer login must not inherit an app session from a different role.
    headers.append("Set-Cookie",appCookie || APP_COOKIE+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict");
    return {error:new Response(null,{status:303,headers})};
  }
  let matched;
  const header=request.headers.get("authorization")||"";
  // Retain explicitly supplied Basic credentials for existing non-browser clients.
  if (header) {
    try {
      if (!/^Basic [A-Za-z0-9+/]{1,128}={0,2}$/.test(header)) throw Error();
      const [u,p,...tail]=atob(header.slice(6)).split(":");
      if(tail.length)throw Error();
      matched=await credentialMatch(identities,u,p);
    }catch{return {error:challenge()};}
  } else matched=await verifySession(request,env,admin?[...identities,admin]:identities);
  if (!matched)return {error:challenge()};
  try {
    return {jwt:await signOrigin(env,aud,matched)};
  } catch {return {error:fail(503,"Gateway not configured")};}
}

async function boundedBody(request, limit) {
  if (!request.body) return null;
  const declared = request.headers.get("content-length");
  if (declared !== null && (!/^\d+$/.test(declared) || Number(declared) > limit)) return null;
  const reader = request.body.getReader();
  const parts = [];
  let count = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      count += value.byteLength;
      if (count > limit) { await reader.cancel(); return null; }
      parts.push(value);
    }
  } finally { reader.releaseLock(); }
  if (!count || (declared !== null && Number(declared) !== count)) return null;
  const result = new Uint8Array(count);
  let offset = 0;
  for (const part of parts) { result.set(part, offset); offset += part.byteLength; }
  return result;
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const host = env.PUBLIC_HOST;
    const aud = env.GATEWAY_MODE === "pinned-v1" ? env.GATEWAY_AUD : env.ACCESS_AUD;
    // Missing settings or direct invocations without Access fail closed.
    if (typeof host !== "string" || !/^[a-z0-9-]+\.[a-z0-9-]+\.workers\.dev$/.test(host) ||
        typeof aud !== "string" || !/^[a-f0-9]{64}$/.test(aud) ||
        !env.COGNITIVE_ORIGIN || typeof env.COGNITIVE_ORIGIN.fetch !== "function")
      return fail(503, "Gateway not configured");
    if (url.origin !== "https://" + host || url.username || url.password)
      return fail(403, "Host or URL rejected");
    if (url.search) {
      // ChatGPT adds this exact analytics parameter to links opened from chat.
      // Canonicalize only the two public GET entry pages; never forward a query.
      if (request.method==="GET" && ["/","/handoff"].includes(url.pathname) &&
          url.search==="?utm_source=chatgpt.com")
        return new Response(null,{status:303,headers:{"Location":url.pathname,"Cache-Control":"no-store","Referrer-Policy":"same-origin"}});
      return fail(403,"Host or URL rejected");
    }
    let jwt;
    if (env.GATEWAY_MODE === "pinned-v1") {
      const auth=await gatewayAuth(request,env,aud,url);
      if(auth.error)return auth.error;
      jwt=auth.jwt;
    } else if (env.GATEWAY_MODE === undefined || env.GATEWAY_MODE === "access") {
      jwt=request.headers.get("cf-access-jwt-assertion");
      if (ctx?.access?.aud !== aud || !jwt || jwt.length > 16384 ||
          !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(jwt))
        return fail(403, "Access required");
    } else return fail(503,"Gateway not configured");
    if (!["GET", "POST"].includes(request.method)) return fail(405, "Method rejected");
    if (request.method === "POST" && (request.headers.get("origin") !== url.origin ||
        request.headers.get("sec-fetch-site") === "cross-site"))
      return fail(403, "Origin rejected");
    // A VPC Service (not a VPC Network) fixes the actual target to loopback:51191.
    // The HTTP URL supplies the exact public Host expected by the existing origin.
    const target = new URL("http://" + host);
    target.pathname = url.pathname;
    const headers = new Headers({"cf-access-jwt-assertion": jwt});
    for (const name of REQUEST_HEADERS) {
      if (request.headers.has(name)) headers.set(name, request.headers.get(name));
    }
    const cookies = (request.headers.get("cookie") || "").split(";").map(x => x.trim())
      .filter(x => x.startsWith(APP_COOKIE + "="));
    if (cookies.length > 1) return fail(403, "Ambiguous session");
    if (cookies.length === 1) headers.set("cookie", cookies[0]);
    let body;
    if (request.method === "POST") {
      const limit = url.pathname === "/login" || url.pathname === "/handoff" ? 4096 :
        url.pathname.startsWith("/vault-chunk/") ? 4 * 1024 * 1024 : MAX_BODY;
      try { body = await boundedBody(request, limit); }
      catch { return fail(400, "Incomplete request"); }
      if (!body) return fail(413, "Invalid body size");
      // A fixed-size buffer allows the platform to supply Content-Length.
      headers.set("content-length", String(body.byteLength));
    }
    try {
      const upstream = await env.COGNITIVE_ORIGIN.fetch(new Request(target, {
        method: request.method, headers, body, redirect: "manual"
      }));
      const out = new Headers({"Cache-Control":"private, no-store, no-transform"});
      for (const name of RESPONSE_HEADERS) {
        if (upstream.headers.has(name)) out.set(name, upstream.headers.get(name));
      }
      if (upstream.status >= 300 && upstream.status < 400) {
        const loc = upstream.headers.get("location");
        if (upstream.status !== 303 || !["/", "/remote-control"].includes(loc))
          return fail(502, "Unexpected origin redirect");
        out.set("location", loc);
      }
      for (const cookie of upstream.headers.getSetCookie()) {
        if (cookie.startsWith(APP_COOKIE + "=")) out.append("set-cookie", cookie);
      }
      // Clear both browser credentials only after the existing authenticated
      // origin has accepted an explicit logout. Never turn another API into logout.
      if(request.method==="POST" && url.pathname==="/api" && upstream.status===200 && body?.byteLength<=1024){
        try {
          const req=JSON.parse(new TextDecoder().decode(body));
          if(req.action==="remoteLogout" && req.args && typeof req.args==="object" &&
             !Array.isArray(req.args) && Object.keys(req.args).length===0){
            out.append("Set-Cookie",APP_COOKIE+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict");
            out.append("Set-Cookie",GATEWAY_COOKIE+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Strict");
          }
        } catch {}
      }
      return new Response(upstream.body, {status: upstream.status, headers: out});
    } catch {
      // No automatic retry: a submitted task might have executed.
      return fail(502, "Origin unavailable or response interrupted; verify existing task before retrying");
    }
  }
};
