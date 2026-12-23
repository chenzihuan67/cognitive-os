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
const challenge = () => new Response("Private gateway credentials required", {status:401,headers:{
  "WWW-Authenticate":'Basic realm="Cognitive OS private gateway", charset="UTF-8"',
  "Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Content-Type":"text/plain; charset=utf-8"}});
async function gatewayAuth(request,env,aud) {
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
  const header=request.headers.get("authorization")||"";
  let user,secret;
  try {
    if (!/^Basic [A-Za-z0-9+/]{1,128}={0,2}$/.test(header)) throw Error();
    const [u,p,...tail]=atob(header.slice(6)).split(":");
    if (tail.length || !/^[A-Za-z0-9_-]{1,32}$/.test(u)||!(/^[A-Za-z0-9_-]{43}$/.test(p)))throw Error();
    user=u; secret=p;
  } catch {return {error:challenge()};}
  const digest=hex(await crypto.subtle.digest("SHA-256",encoder.encode(secret)));
  let matched;
  for (const x of identities) if (same(digest,x.sha256)&&x.username===user) matched=x;
  if (!matched)return {error:challenge()};
  try {
    const key=await crypto.subtle.importKey("pkcs8",Uint8Array.from(atob(env.GATEWAY_SIGNING_KEY),c=>c.charCodeAt(0)),
      {name:"ECDSA",namedCurve:"P-256"},false,["sign"]);
    const iat=Math.floor(Date.now()/1000);
    const unsigned=jwtPart({alg:"ES256",typ:"JWT"})+"."+jwtPart({iss:gatewayIssuer,aud,sub:matched.identity,iat,exp:iat+30});
    const signature=await crypto.subtle.sign({name:"ECDSA",hash:"SHA-256"},key,encoder.encode(unsigned));
    return {jwt:unsigned+"."+b64url(signature)};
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
    if (url.origin !== "https://" + host || url.search || url.username || url.password)
      return fail(403, "Host or URL rejected");
    let jwt;
    if (env.GATEWAY_MODE === "pinned-v1") {
      const auth=await gatewayAuth(request,env,aud);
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
      return new Response(upstream.body, {status: upstream.status, headers: out});
    } catch {
      // No automatic retry: a submitted task might have executed.
      return fail(502, "Origin unavailable or response interrupted; verify existing task before retrying");
    }
  }
};
