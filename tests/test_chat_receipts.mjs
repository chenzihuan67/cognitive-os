import {test} from "node:test";
import assert from "node:assert/strict";
import {createHash,webcrypto} from "node:crypto";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const file=name=>readFileSync(new URL("../cognitive_os/"+name,import.meta.url),"utf8");
const html=file("remote_tools.html"), tools=file("remote_tools.js"), recovery=file("remote_recovery.js");
const project="f".repeat(32), pin="b".repeat(64);
const first={name:"first",digest:pin,official_source:"fixture",official_license:"fixture terms"};
const other={name:"second",digest:"c".repeat(64)};
const sha=bytes=>createHash("sha256").update(bytes).digest("hex");
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const id="a".repeat(32);
function deferred(){
  let resolve;
  return {promise:new Promise(fn=>{resolve=fn}),release:()=>resolve()};
}
function element(tag){
  return {tag,value:"",hidden:false,children:[],textContent:"",setAttribute(){},
    get childElementCount(){return this.children.length},
    replaceChildren(...items){this.children=items;if(tag==="select")this.value=items[0]?.value||""},
    append(...items){this.children.push(...items)},prepend(...items){this.children.unshift(...items)}};
}
async function page({mode="chat",role="personal",store={},snap,available=[first,other],reading=device(18000)}={}){
  const dom=Object.fromEntries([...html.matchAll(/<(\w+)[^>]*?\bid="([^"]+)"/g)].map(m=>[m[2],element(m[1])]));
  const main=element("main"), document={createElement:element,getElementById:name=>dom[name],
    querySelector:q=>q==="main"?main:{content:role}};
  const sessionStorage=new Proxy(store,{get(target,key){
    if(key==="getItem")return k=>target[k]??null;
    if(key==="setItem")return (k,v)=>{target[k]=v};
    if(key==="removeItem")return k=>{delete target[k]};
    return target[key];
  }});
  const calls=[],actions=()=>calls.map(c=>c.action);
  const data=snap||{projects:[{id:project,title:"synthetic",closed:0}],tasks:[],events:[]};
  const s={dom,main,data,available,calls,actions,store,answer:"合成回答",events:{},device:reading};
  document.addEventListener=(name,handler)=>{
    const prior=s.events[name];
    s.events[name]=event=>{prior?.(event);handler(event)};
  };
  s.visible=visible=>{document.hidden=!visible;s.events.visibilitychange?.()};
  const ctx=vm.createContext({location:{pathname:"/remote-"+mode},document,sessionStorage,TextEncoder,TextDecoder,btoa,atob,
    crypto:{subtle:webcrypto.subtle,randomUUID:()=>s.uuid??id},TypeError,Option:function(n,v){this.value=v;this.text=n},
    Blob,URL:{createObjectURL(){return "blob:fixture"},revokeObjectURL(url){(s.revoked??=[]).push(url)}},
    addEventListener:(name,fn)=>{
      const before=s.events[name];
      s.events[name]=event=>{before?.(event);fn(event)};
    },setTimeout,clearTimeout,
    AbortSignal:{timeout:ms=>({ms})},
    fetch:async(url,options)=>{
      assert.equal(url,"/api");
      const {action,args}=JSON.parse(options.body);
      calls.push({action,args,timeout:options.signal?.ms});
      if(s.awaited?.action===action)s.awaited.gate.release();
      let status=200,result=null;
      if(action==="diagnostics"){
        if(s.diagnosticWait)await s.diagnosticWait.promise;
        if(s.diagFailure)status=403;
        result=structuredClone({models:s.available,...s.device});
      }else if(action==="updateStatus"){
        result={active:"a".repeat(40),previous:null,pending:null,trial:null,
          trusted:true,automatic:false,last_supervised_start:{commit:"a".repeat(40),state:"ready"},restart_hold:null};
      }else if(action==="engineSetupStatus"){
        result=s.setup||{stage:"idle",supported:false};
      }else if(action==="describe"){
        result=s.meta;
        if(s.detailWait)await s.detailWait.promise;
      }else if(action==="snapshot"){
        if(s.blockRead)status=403;
        result=structuredClone(data);
        if(s.snapshotWait)await s.snapshotWait.promise;
      }else if(action==="project"){
        result="7".repeat(32);
        data.projects.unshift({id:result,title:args.title,closed:0});
      }else if(action==="submit"&&s.refusal){
        if(s.submitWait)await s.submitWait.promise;
        status=s.refusal.status??412;
        result={reason:"model_approval_changed",registered:false,request:args.request,
          project:args.project,...s.refusal.body};
      }else if(action==="submit"){
        const spec={...args,input_hash:sha(Buffer.from(args.data,"base64")),model:{digest:args.pin,name:args.name}};
        delete spec.data;
        if(spec.chat_receipts){
          spec.model.chat_receipts={role,version:1,turns:spec.chat_receipts};
          delete spec.chat_receipts;
        }
        data.tasks.unshift({id:args.request,project:args.project,revoked:0,state:"queued",spec:JSON.stringify(spec)});
        if(s.submitWait)await s.submitWait.promise;
        result=s.submitId??args.request;
        if(s.submitLost)status=502;
      }else if(action==="run"){
        if(s.wait)await s.wait.promise;
        const row=data.tasks.find(t=>t.id===args.ident);
        row.state=s.state||"review";row.hash=sha(s.answer);
        if(s.change)s.change(row);
        if(s.timeout)throw Object.assign(Error("timed out"),{name:"TimeoutError"});
        status=s.runStatus||200;
        result=s.runReceipt??null;
      }else if(action==="result"){
        if(s.waitReply)await s.waitReply.promise;
        status=s.readStatus||200;
        result={suffix:s.suffix??"txt",data:Buffer.from(s.returned??s.answer).toString("base64")};
      }else throw Error("unexpected action "+action);
      return {status,ok:status===200,headers:{get:()=>"application/json"},json:async()=>result};
    }});
  vm.runInContext(recovery,ctx);
  s.transport=vm.runInContext("remoteTasks",ctx);
  vm.runInContext(tools,ctx);
  await flush();
  s.select=name=>{dom.model.value=name;dom.model.onchange()};
  s.project=value=>{dom.project.value=value;dom.project.onchange()};
  s.send=async(q="合成问题")=>{
    dom.prompt.value=q;
    if(!dom.model.value)s.select(first.name);
    await dom.text.onclick();
  };
  s.shown=()=>dom.turns.children.map(e=>e.textContent).join("\n");
  return s;
}

for(const mode of ["chat","lab"]){
  test(mode+" visible private window return rechecks only the catalog once, retires stale grants",async()=>{
    const old={...first,approval_version:"1".repeat(64),studio_origin:"verified"};
    const s=await page({mode,available:[old]}),d=s.dom;
    const original=s.calls.length;
    s.events.focus();
    assert.equal(s.calls.length,original);
    if(mode==="chat")d.prompt.value="unsent draft";
    const draft=d.prompt.value;
    d.license.value="previous user edit";
    s.events.blur();s.events.blur();
    s.available=[{...old,approval_version:"2".repeat(64)}];
    s.events.focus();s.events.focus();await flush();
    assert.equal(d.model.value,"");assert.equal(d.license.value,"");
    assert.equal(d.prompt.value,draft);assert.equal(d.text.disabled,true);
    s.select(first.name);
    assert.equal(d.license.value,first.official_license);
    s.events.blur();s.visible(false);s.visible(true);s.events.focus();await flush();
    assert.deepEqual(s.actions().slice(original),["diagnostics","diagnostics"]);
    s.events.blur();s.events.pagehide();s.events.focus();await flush();
    assert.equal(s.calls.length,original+2);
    assert.deepEqual(s.store,{});
  });
  test(mode+" partial inventory does not suggest installing again or reselect after refresh",async()=>{
    const s=await page({mode,available:[first]});
    s.select(first.name);
    s.device={engine:{state:"ready",available:0,approved:0,catalog_incomplete:true}};
    s.available=[];
    await s.dom.reloadModels.onclick();
    assert.match(s.dom.modelNote.textContent,/重名或版本信息不完整/);
    assert.match(s.dom.engineState.textContent,/勿重复安装/);
    assert.doesNotMatch(s.dom.engineState.textContent,/导入|尚未获得/);
    assert.equal(s.dom.model.value,"");
    s.device={engine:{state:"ready",available:1,approved:1}};
    s.available=[first];
    await s.dom.reloadModels.onclick();
    assert.doesNotMatch(s.dom.modelNote.textContent+s.dom.engineState.textContent,/重名/);
    assert.equal(s.dom.model.value,"");
    assert.deepEqual(s.actions(),["snapshot","diagnostics","diagnostics","diagnostics"]);
  });
  test(mode+" tab return updates only the authorized catalog, never sends or changes a draft's model",async()=>{
    const s=await page({mode,available:[first]});
    const d=s.dom;
    d.source.value="draft origin";
    if(mode==="chat")d.prompt.value="synthetic question";
    const draft=d.prompt.value;
    s.visible(false);s.visible(false);s.available=[first,other];
    const gate=s.diagnosticWait=deferred();
    s.visible(true);s.visible(true);
    assert.ok(d.text.disabled&&d.reloadModels.disabled);
    assert.deepEqual(s.actions(),["snapshot","diagnostics","diagnostics"]);
    gate.release();await flush();
    assert.equal(d.model.children.length,3);assert.equal(d.model.value,first.name);
    assert.equal(d.source.value,"draft origin");assert.equal(d.prompt.value,draft);
    s.visible(false);s.available=[other];s.visible(true);await flush();
    assert.equal(d.model.value,"");assert.ok(d.text.disabled);
    assert.equal(d.prompt.value,draft);assert.equal(d.source.value,"");
    s.available=[first,other];await d.reloadModels.onclick();
    assert.equal(d.model.value,"");s.select(first.name);
    assert.equal(d.source.value,first.official_source);
    assert.deepEqual(s.actions(),["snapshot","diagnostics","diagnostics","diagnostics","diagnostics"]);
    assert.deepEqual(s.store,{});
  });
}
test("only the private model pages refresh on visible window focus",async()=>{
  for(const options of [{mode:"control"},{role:"test"},{role:"test",mode:"lab"}]){
    const s=await page(options),before=s.calls.length;
    s.events.blur?.();s.events.focus?.();await flush();
    assert.equal(s.calls.length,before);
  }
});
test("a first verified catalog cannot take ownership of an existing unbound chat draft",async()=>{
  const s=await page({reading:{models:null},available:[first]});
  s.dom.prompt.value="typed while offline";
  s.device=device(18000);
  s.events.blur();s.events.focus();await flush();
  assert.equal(s.dom.model.value,"");assert.equal(s.dom.text.disabled,true);
  assert.equal(s.dom.prompt.value,"typed while offline");
  s.select(first.name);
  assert.equal(s.dom.source.value,first.official_source);
  assert.deepEqual(s.actions(),["snapshot","diagnostics","diagnostics"]);
});
test("catalog return waits for in-flight execution and does not drop its answer",async()=>{
  const s=await page({available:[first]});
  s.awaited={action:"run",gate:deferred()};s.wait=deferred();
  const request=s.send();await s.awaited.gate.promise;
  s.available=[first,other];s.visible(false);s.visible(true);s.visible(false);s.visible(true);
  assert.equal(s.actions().at(-1),"run");
  s.wait.release();await request;await flush();
  assert.match(s.shown(),/合成回答/);
  assert.deepEqual(s.actions(),["snapshot","diagnostics","submit","run","snapshot","result","diagnostics"]);
});
for(const mode of ["chat","lab"]){
  test(mode+" a versioned refusal clears only its own trackers and requires explicit reselection",async()=>{
    const m={...first,approval_version:"1".repeat(64)};
    const previous="studio.pending.personal."+"e".repeat(32);
    const s=await page({mode,available:[m,other],store:{[previous]:"run"}});
    s.refusal={};s.select(m.name);s.dom.license.value="old";
    if(mode==="chat")await s.send("keep this draft");
    else await s.dom.embedding.onclick();
    assert.match(s.dom.replyStatus.textContent,/本次请求.*许可已变化.*未登记、未执行/);
    assert.deepEqual(s.store,{[previous]:"run"});
    assert.equal(s.dom.checkReply.hidden,true);assert.equal(s.dom.model.value,"");
    assert.equal(s.dom.license.value,"");assert.ok(s.dom.text.disabled);
    assert.deepEqual(s.actions(),["snapshot","diagnostics","submit"]);
    assert.equal(s.data.tasks.length,0);
    if(mode==="chat")assert.equal(s.dom.prompt.value,"keep this draft");
    await s.dom.reloadModels.onclick();
    assert.equal(s.dom.model.children.length,2); // A late cache cannot revive this grant.
    s.available=[{...m,approval_version:"2".repeat(64)},other];
    await s.dom.reloadModels.onclick();
    assert.equal(s.dom.model.children.length,3);
    assert.equal(s.dom.model.value,"");s.select(m.name);
    assert.equal(s.dom.license.value,m.official_license);
    assert.deepEqual(s.actions().slice(3),["diagnostics","diagnostics"]);
  });
}
test("an import conflict is scoped to the original run and cannot echo an engine message",async()=>{
  for(const ident of [id,"c".repeat(32)]){
    const s=await page({});
    s.data.tasks.push({id,project,state:"queued",revoked:0,spec:JSON.stringify({kind:"import",request:id,project})});
    s.state="queued";s.runStatus=409;
    s.runReceipt={ident,reason:"import_target",error:"untrusted inventory detail"};
    await assert.rejects(s.transport.api("run",{ident:id}),e=>{
      assert.equal(e.resourceConflict,true);
      assert.match(e.message,ident===id?/导入名称.*勿重复提交/:/模型资源/);
      assert.doesNotMatch(e.message,/untrusted/);
      return true;
    });
    assert.deepEqual(s.actions().slice(-2),["run","snapshot"]);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.equal(s.transport.hasPending(id),true);
  }
});
test("an earlier execution tracker cannot be overwritten by a colliding request",async()=>{
  const key="studio.pending.personal."+id;
  const s=await page({store:{[key]:"run"},available:[{...first,approval_version:"1".repeat(64)}]});
  await s.send();
  assert.deepEqual(s.actions(),["snapshot","diagnostics"]);
  assert.deepEqual(s.store,{[key]:"run"});
});
test("a late refusal does not unselect a newer model or clear its registration",async()=>{
  const m={...first,approval_version:"1".repeat(64)},s=await page({available:[m,other]});
  s.refusal={};s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
  const firstSend=s.send("first");await Promise.race([firstSend,s.awaited.gate.promise]);
  s.select(other.name);s.dom.source.value="new model";s.dom.prompt.value="new draft";
  s.submitWait.release();await firstSend;
  assert.equal(s.dom.model.value,other.name);assert.equal(s.dom.source.value,"new model");
  assert.equal(s.dom.prompt.value,"new draft");assert.deepEqual(s.store,{});
});
test("unbound, contradictory and generic refusals never release a pending receipt",async()=>{
  const m={...first,approval_version:"1".repeat(64)};
  for(const refusal of [{status:403},{status:409},{body:{registered:true}},
      {body:{project:"9".repeat(32)}},{body:{request:"e".repeat(32)}},{body:{reason:"unknown"}},
      {body:{other:"unexpected"}},{legacy:true}]){
    const s=await page({available:[refusal.legacy?first:m]});
    s.refusal=refusal;await s.send();
    assert.deepEqual(s.actions(),["snapshot","diagnostics","submit","snapshot"]);
    assert.equal(s.store["studio.reply.personal"],id);
    assert.equal(s.store["studio.pending.personal."+id],"submit");
    assert.match(s.dom.replyStatus.textContent,/无法核对/);
    assert.equal(s.dom.text.disabled,true);
    assert.equal(s.dom.checkReply.hidden,false);
  }
});
test("a rejected execution cannot be confused with an unregistered task",async()=>{
  const s=await page({available:[{...first,approval_version:"1".repeat(64)}]});
  s.state="queued";s.runStatus=412;await s.send();
  assert.equal(s.store["studio.pending.personal."+id],"run");
  assert.equal(s.store["studio.reply.personal"],id);
  assert.match(s.dom.replyStatus.textContent,/仍在排队/);
  assert.deepEqual(s.actions(),["snapshot","diagnostics","submit","run","snapshot"]);
});
for(const mode of ["chat","lab"]){
  test(mode+" invalidates a prior grant even when the same digest returned before activation",async()=>{
    const m={...first,approval_version:"1".repeat(64)};
    const s=await page({mode,available:[m]});
    s.dom.license.value="old terms";
    const latest={...m,approval_version:"2".repeat(64)};
    s.visible(false);s.available=[latest];s.visible(true);await flush();
    assert.equal(s.dom.model.value,"");
    assert.equal(s.dom.license.value,"");
    assert.equal(s.dom.text.disabled,true);
    s.select(m.name);
    assert.equal(s.dom.license.value,first.official_license);
    await s.send();
    assert.equal(s.calls.find(c=>c.action==="submit").args.approval_version,latest.approval_version);
  });
}
test("temporary file hold keeps the question and requires explicit reselection after recovery",async()=>{
  const original={...first,studio_origin:"verified",approval_version:"a".repeat(64)};
  const s=await page({available:[original]});
  s.dom.prompt.value="synthetic";
  s.device={engine:{state:"ready",available:1,approved:0,unconfirmed:1}};
  s.available=[{name:first.name,digest:pin,studio_origin:"unverified",file_hold:true}];
  await s.dom.reloadModels.onclick();
  assert.equal(s.dom.text.disabled,true);
  assert.equal(s.dom.model.value,"");
  assert.match(s.dom.modelNote.textContent,/原模型文件/);
  assert.match(s.dom.engineState.textContent,/尚未核实/);
  assert.doesNotMatch(s.dom.engineState.textContent,/尚未获得/);
  s.available=[original];s.device={engine:{state:"ready",available:1,approved:1}};
  await s.dom.reloadModels.onclick();
  assert.equal(s.dom.model.value,"");
  assert.equal(s.dom.prompt.value,"synthetic");
  assert.equal(s.dom.text.disabled,true);
  assert.equal(s.calls.some(c=>["submit","run","engineStart"].includes(c.action)),false);
});
test("return retains a negative ability check and cannot re-enable an unsupported model",async()=>{
  const s=await page({available:[first]});
  s.meta={...first,capabilities:["embedding"]};await s.dom.checkModel.onclick();
  s.visible(false);s.visible(true);await flush();
  assert.equal(s.dom.text.disabled,true);
  assert.match(s.dom.modelAbilities.textContent,/向量/);
  s.diagFailure=true;s.visible(false);s.visible(true);await flush();
  assert.equal(s.dom.model.value,"");assert.equal(s.dom.text.disabled,true);
  assert.match(s.dom.modelNote.textContent,/未确认/);
  assert.equal(s.actions().filter(a=>a==="snapshot").length,1);
});
test("a departed tab cannot refresh the catalog or update a read-only control panel",async()=>{
  const s=await page({available:[first]});
  s.visible(false);s.events.pagehide();s.visible(true);await flush();
  assert.deepEqual(s.actions(),["snapshot","diagnostics"]);
  s.events.pageshow({persisted:true});s.visible(true);await flush();
  assert.deepEqual(s.actions(),["snapshot","diagnostics","snapshot","diagnostics"]);
  const c=await page({mode:"control"}),before=c.calls.length;
  c.visible(false);c.visible(true);await flush();
  assert.equal(c.calls.length,before);
});
test("manual ability check trusts the exact model report, never its name",async()=>{
  const m={...first,name:"embedding-title"};
  const s=await page({mode:"lab",available:[m,other]}),d=s.dom;
  s.select(m.name);
  assert.ok(!s.actions().includes("describe"));
  assert.match(d.modelAbilities.textContent,/待核对/);
  s.meta={...m,capabilities:["completion","vision"]};
  await d.checkModel.onclick();
  assert.match(d.modelAbilities.textContent,/文本生成、看图.*不发送图片/);
  assert.equal(d.text.disabled,false);
  assert.equal(d.embedding.disabled,true);
  await d.embedding.onclick();
  s.select(other.name);
  s.meta={...other,capabilities:["embedding"]};
  await d.checkModel.onclick();
  assert.match(d.modelAbilities.textContent,/向量/);
  assert.equal(d.text.disabled,true);
  assert.equal(d.embedding.disabled,false);
  await d.text.onclick();
  s.select(m.name);
  assert.equal(d.embedding.disabled,true);
  assert.deepEqual(s.actions(),["snapshot","diagnostics","describe","describe"]);
  assert.deepEqual(s.calls.at(-1).args,{kind:"text",name:other.name,pin:other.digest});
});
test("model details carry the selected weights and matching permission revision",async()=>{
  const m={...first,approval_version:"8".repeat(64),studio_origin:"verified"};
  const s=await page({available:[m]});
  s.select(m.name);s.meta={...m,capabilities:["completion"]};
  await s.dom.checkModel.onclick();
  assert.deepEqual(s.calls.at(-1).args,{kind:"text",name:m.name,pin:m.digest,approval_version:m.approval_version});
});
test("switching rows isolates a late capability report and refresh keeps the exact restriction",async()=>{
  const s=await page(),d=s.dom;
  s.select(first.name);
  s.meta={...first,capabilities:["embedding"]};
  s.detailWait=deferred();
  const p=d.checkModel.onclick();
  assert.ok(d.text.disabled&&d.checkModel.disabled);
  s.select(other.name);
  s.detailWait.release();await p;
  assert.match(d.modelAbilities.textContent,/待核对/);
  s.select(first.name);
  assert.equal(d.text.disabled,true);
  await d.refresh.onclick();
  assert.match(d.modelAbilities.textContent,/不能用于文字对话/);
  assert.equal(d.text.disabled,true);
  await s.send();
  assert.ok(!s.actions().includes("submit"));
  assert.equal(s.actions().filter(a=>a==="describe").length,1);
});
test("full and menu refresh retain vector restrictions across an outage but not a new grant",async()=>{
  for(const mode of ["chat","lab"]){
    const model={...first,approval_version:"a".repeat(64)};
    const s=await page({mode,available:[model]}),d=s.dom;
    s.meta={...model,capabilities:["embedding"]};
    await d.checkModel.onclick();
    if(mode==="chat")d.prompt.value="合成草稿";
    s.diagFailure=true;
    await d.refresh.onclick();await d.reloadModels.onclick();
    s.diagFailure=false;
    await d.refresh.onclick();await d.reloadModels.onclick();
    assert.equal(d.model.value,model.name);
    assert.match(d.modelAbilities.textContent,/引擎报告向量/);
    assert.ok(d.text.disabled);
    if(mode==="chat")assert.equal(d.prompt.value,"合成草稿");
    else assert.ok(!d.embedding.disabled);
    await d.text.onclick();
    assert.ok(!s.actions().includes("submit"));
    s.available=[{...model,approval_version:"b".repeat(64)}];
    await d.refresh.onclick();
    assert.equal(d.model.value,"");
    s.select(model.name);
    assert.match(d.modelAbilities.textContent,/待核对/);
    assert.equal(s.actions().filter(a=>a==="describe").length,1);
  }
});
test("a check crossed by refresh cannot contradict the replacement row or its explicit recheck",async()=>{
  const s=await page({available:[first]}),d=s.dom;
  s.meta={...first,capabilities:["completion"]};
  s.detailWait=deferred();
  const late=d.checkModel.onclick();
  await d.refresh.onclick();
  assert.match(d.modelAbilities.textContent,/能力未核实/);
  assert.ok(d.text.disabled&&!d.checkModel.disabled);
  s.detailWait.release();await late;
  assert.ok(d.text.disabled);
  await d.refresh.onclick();
  assert.ok(d.text.disabled);
  await d.checkModel.onclick();
  assert.equal(d.text.disabled,false);
  assert.ok(!s.actions().includes("submit"));
});
test("changed or unknown abilities hold new sends and allow explicit recheck",async()=>{
  const s=await page(),d=s.dom;
  s.select(first.name);
  for(const changed of [{digest:other.digest},{name:other.name},{capabilities:null},
    {capabilities:["completion",false]},{capabilities:["vision"]}]){
    s.meta={...first,capabilities:["completion"],...changed};
    await d.checkModel.onclick();
    assert.match(d.modelAbilities.textContent,/能力未核实/);
    assert.equal(d.text.disabled,true);
    await s.send();
  }
  assert.ok(!s.actions().includes("submit"));
  s.meta={...first,capabilities:["completion"]};
  await d.checkModel.onclick();
  await s.send();
  assert.match(s.shown(),/合成回答/);
  assert.equal(s.actions().filter(a=>a==="submit").length,1);
});
test("a completed response is readable even when device checks would fail",async()=>{
  const s=await page();
  s.diagFailure=true;
  await s.send();
  assert.match(s.shown(),/合成回答/);
  assert.equal(s.actions().filter(a=>a==="diagnostics").length,1);
  assert.deepEqual(s.actions().slice(-4),["submit","run","snapshot","result"]);
});
function archiveRows(n){
  return Array.from({length:n},(_,i)=>{
    const request=(i+1).toString(16).padStart(32,"0");
    const model=i===n-1?{...first,digest:"sha256:"+other.digest}:first;
    const spec={kind:"text",request,project,model,name:model.name,pin:model.digest,
      input_hash:sha("fixture"),license_note:"not-searchable"};
    return {id:request,project,state:"review",revoked:0,spec:JSON.stringify(spec),hash:sha("合成回答")};
  });
}
function searchHistory(s,query){
  s.dom.historyQuery.value=query;
  s.dom.historyQuery.oninput();
}
for(const mode of ["chat","lab"]){
  test(mode+" searches all original task headers, never bodies, and reads only the requested answer",async()=>{
    const tasks=archiveRows(101);
    const s=await page({mode,snap:{projects:[],tasks,events:[]},available:[]}),d=s.dom;
    assert.equal(d.tasks.children.length,50);
    assert.equal(d.historyNewer.disabled,true);
    assert.equal(d.historyOlder.disabled,false);
    d.historyOlder.onclick();
    assert.match(d.historyCount.textContent,/51–100/);
    d.historyOlder.onclick();
    assert.equal(d.tasks.children.length,1);
    assert.equal(d.historyOlder.disabled,true);
    d.historyNewer.onclick();
    assert.match(d.historyCount.textContent,/51–100/);
    searchHistory(s,"FiRsT");
    assert.match(d.historyCount.textContent,/1–50.*101/);
    for(const q of ["not-searchable","合成回答",sha("fixture")]){
      searchHistory(s,q);
      assert.equal(d.tasks.children.length,0);
      assert.match(d.historyCount.textContent,/没有匹配/);
    }
    for(const q of [tasks.at(-1).id,other.digest.toUpperCase(),"sha256:"+other.digest]){
      searchHistory(s,q);
      assert.equal(d.tasks.children.length,1);
      assert.match(d.tasks.children[0].children[1].textContent,/登记版本 c{12}/);
    }
    assert.deepEqual(s.actions(),["snapshot","diagnostics"]);
    const old=historical(s);await old.read();
    assert.equal(s.calls.at(-1).args.ident,tasks.at(-1).id);
    assert.match(old.text(),/合成回答/);
    assert.equal(s.shown(),"");
    assert.deepEqual(s.actions(),["snapshot","diagnostics","result"]);
    assert.deepEqual(s.store,{});
  });
}
test("a filtered pending request stays available once and cannot inherit the current query",async()=>{
  const tasks=archiveRows(55);
  tasks.at(-1).id=id;
  tasks.at(-1).spec=JSON.stringify({...JSON.parse(tasks.at(-1).spec),request:id});
  tasks.at(-1).state="queued";
  const s=await page({store:{"studio.reply.personal":id},snap:{projects:[],tasks,events:[]}});
  searchHistory(s,"no matches");
  assert.equal(s.dom.tasks.children.length,1);
  assert.match(s.dom.historyCount.textContent,/另列正在跟踪/);
  searchHistory(s,id);
  assert.equal(s.dom.tasks.children.length,1);
  assert.doesNotMatch(s.dom.historyCount.textContent,/另列正在跟踪/);
  assert.equal(s.store["studio.reply.personal"],id);
  assert.deepEqual(s.actions(),["snapshot","diagnostics"]);
});
test("refresh clamps a shortened list, and hidden duplicates cannot be approved or read",async()=>{
  const tasks=archiveRows(52);
  tasks[51]={...tasks[0]};
  const s=await page({snap:{projects:[],tasks,events:[]}}),d=s.dom;
  await historical(s).read();
  await d.tasks.children[0].children.find(x=>x.textContent==="保留成果").onclick();
  d.historyOlder.onclick();
  tasks.splice(8);
  await d.refresh.onclick();
  assert.equal(d.tasks.children.length,8);
  assert.equal(d.historyOlder.disabled,true);
  assert.equal(d.historyNewer.disabled,true);
  assert.equal(s.actions().some(a=>["decide","result","run","submit"].includes(a)),false);
});
test("changing history invalidates late reads and retained accept buttons",async()=>{
  const s=await page({snap:{projects:[],tasks:archiveRows(51),events:[]}});
  const old=historical(s),accept=s.dom.tasks.children[0].children.find(x=>x.textContent==="保留成果");
  s.waitReply=deferred();
  const read=old.read();await flush();
  s.dom.historyOlder.onclick();
  s.waitReply.release();await read;await accept.onclick();
  assert.equal(old.text(),"");
  assert.equal(historical(s).text(),"");
  assert.deepEqual(s.actions(),["snapshot","diagnostics","result"]);
  searchHistory(s,"first");s.events.pagehide();
  assert.equal(s.dom.historyQuery.value,"");
});
function historical(s){
  const card=s.dom.tasks.children[0];
  const output=card.children.find(x=>x.tag==="div");
  return {read:()=>card.children.find(x=>x.textContent==="查看成果").onclick(),
    text:()=>output.children.map(x=>x.textContent).join("\n")};
}
for(const mode of ["chat","lab","control"]){
  test(mode+" leaving clears displayed results even when return cannot read this account",async()=>{
    const s=await page({mode,snap:{projects:[{id:project,title:"synthetic"}],tasks:archiveRows(1),events:[]}});
    const d=s.dom,prior=historical(s);
    await prior.read();
    assert.match(prior.text(),/合成回答/);
    const count=s.calls.length;
    d.newProject.value="not retained";s.events.pagehide();
    assert.equal(d.tasks.children.length,0);
    assert.equal(d.historyTools.hidden,true);
    assert.equal(d.historyCount.textContent,"");
    assert.equal(d.project.children.length,0);
    assert.equal(d.model.children.length,0);
    assert.equal(d.resources.textContent,"");
    assert.equal(d.newProject.value,"");
    s.blockRead=true;s.events.pageshow({persisted:true});await flush();
    searchHistory(s,"first");await prior.read();
    assert.equal(d.tasks.children.length,0);
    assert.deepEqual(s.actions().slice(count),mode==="control"?["updateStatus"]:["snapshot"]);
    s.blockRead=false;await d.refresh.onclick();
    assert.equal(d.tasks.children.length,1);
    assert.equal(historical(s).text(),"");
    await historical(s).read();
    assert.match(historical(s).text(),/合成回答/);
    assert.ok(!s.actions().includes("run"));
  });
}
test("a cached control document drops generated download links on redraw and leave",async()=>{
  const tasks=archiveRows(1);
  tasks[0].spec=JSON.stringify({kind:"image",name:"fixture"});
  const s=await page({mode:"control",snap:{projects:[],tasks,events:[]}});
  const read=()=>s.dom.tasks.children[0].children.find(c=>c.textContent==="查看成果").onclick();
  s.suffix="png";await read();
  searchHistory(s,"fixture");assert.deepEqual(s.revoked,["blob:fixture"]);
  await read();s.events.pagehide();
  assert.deepEqual(s.revoked,["blob:fixture","blob:fixture"]);
  assert.equal(s.dom.tasks.children.length,0);
});
for(const stage of ["submit","run","lostRun","result"]){
  test("late "+stage+" never restores a departed page or requests its results",async()=>{
    const s=await page({available:[first]}),gate=deferred();
    if(stage==="submit")s.submitWait=gate;
    else if(stage==="result")s.waitReply=gate;
    else s.wait=gate;
    if(stage==="lostRun")s.runStatus=502;
    const expected=stage==="lostRun"?"run":stage;
    s.awaited={action:expected,gate:deferred()};
    const send=s.send("transient text");
    await Promise.race([s.awaited.gate.promise,send]);
    assert.equal(s.actions().at(-1),expected);
    s.events.pagehide();const count=s.calls.length;
    gate.release();await send;
    assert.equal(s.calls.length,count);
    assert.equal(s.dom.tasks.children.length,0);
    assert.equal(s.dom.replyPanel.hidden,true);
    assert.equal(s.shown(),"");
    assert.equal(s.dom.prompt.value,"");
    assert.equal(s.store["studio.reply.personal"],id);
    assert.ok(!JSON.stringify(s.store).includes("transient text"));
    s.events.pageshow({persisted:true});await flush();
    assert.deepEqual(s.actions().slice(count),["snapshot","diagnostics"]);
    assert.equal(s.dom.tasks.children.length,1);
    assert.equal(s.shown(),"");
    assert.equal(s.actions().filter(x=>x==="run").length,stage==="submit"?0:1);
  });
}
test("an older task refresh cannot clear a newer partial setup hold",async()=>{
  const reading={...device(22000),engine:{state:"stopped",can_start:true,available:0,approved:0}};
  const s=await page({mode:"control",reading}),d=s.dom;
  const gate=s.snapshotWait=deferred();
  const earlier=d.refresh.onclick();await flush();
  s.setup={stage:"idle",supported:true,install_hold:"state_unavailable"};
  await d.setupRefresh.onclick();
  delete s.setup.install_hold;
  gate.release();await earlier;
  assert.ok(d.setupStart.hidden&&d.engineStart.hidden);
  assert.match(d.engineState.textContent,/无法核实模型安装记录/);
  await d.refresh.onclick();
  assert.ok(!d.setupStart.hidden&&!d.engineStart.hidden);
});
test("return never lets a stale successful snapshot replace a newer denied read",async()=>{
  const s=await page({snap:{projects:[],tasks:archiveRows(1),events:[]}});
  const gate=s.snapshotWait=deferred();
  const stale=s.dom.refresh.onclick();await flush();
  s.events.pagehide();s.snapshotWait=null;s.blockRead=true;
  s.events.pageshow({persisted:true});await flush();
  gate.release();await stale;
  assert.equal(s.dom.tasks.children.length,0);
  assert.equal(s.dom.historyTools.hidden,true);
  assert.equal(s.main.children[0].children.length,0);
  assert.deepEqual(s.actions(),["snapshot","diagnostics","snapshot","snapshot"]);
});
test("return before a late run reply checks the current queue without waiting or running again",async()=>{
  const s=await page({available:[first]});
  s.awaited={action:"run",gate:deferred()};
  s.wait=deferred();const run=s.send();
  await Promise.race([s.awaited.gate.promise,run]);
  assert.equal(s.actions().at(-1),"run");
  s.events.pagehide();s.events.pageshow({persisted:true});await flush();
  const note=s.dom.replyStatus.textContent;
  const count=s.calls.length;
  s.wait.release();await run;
  assert.match(note,/排队/);
  assert.equal(s.dom.replyStatus.textContent,note);
  assert.equal(s.calls.length,count);
  await s.dom.checkReply.onclick();
  assert.match(s.dom.replyStatus.textContent,/查看成果/);
  assert.equal(s.actions().filter(a=>a==="run").length,1);
  assert.ok(!s.actions().includes("result"));
});
test("a memory-only unresolved receipt survives unavailable storage and browser return",async()=>{
  const s=await page({store:Object.freeze({}),available:[first]});
  s.submitLost=true;await s.send();
  s.events.pagehide();s.events.pageshow({persisted:true});await flush();
  assert.match(s.dom.replyStatus.textContent,/排队/);
  assert.equal(s.dom.text.disabled,true);
  assert.equal(s.main.children[0].children.length,1);
  assert.ok(!s.actions().includes("run"));
});
test("return respects dismissed notices and a newer role-scoped pending request",async()=>{
  const key="studio.pending.personal.",other="9".repeat(32);
  const s=await page({store:{"studio.reply.personal":id,[key+id]:"run"},available:[first]});
  s.events.pagehide();
  delete s.store["studio.reply.personal"];delete s.store[key+id];
  s.store[key+other]="submit";s.store["studio.pending.test."+id]="run";
  s.events.pageshow({persisted:true});await flush();
  assert.equal(s.dom.replyPanel.hidden,true);
  assert.equal(s.dom.text.disabled,false);
  const rows=s.main.children[0].children;
  assert.equal(rows.length,1);
  assert.ok(rows[0].textContent.includes(other.slice(0,12)));
  assert.deepEqual(s.actions(),["snapshot","diagnostics","snapshot","diagnostics"]);
});
for(const mode of ["chat","lab"]){
  test(mode+" restores the newer same-tab receipt, never the old page's selection",async()=>{
    const key=mode==="chat"?"studio.reply.personal":"studio.lab.personal";
    const format=value=>mode==="chat"?value:[value,project,"text"].join(".");
    const tasks=archiveRows(2);tasks[1].state="queued";
    const s=await page({mode,store:{[key]:format(id)},snap:{projects:[],tasks,events:[]}});
    s.events.pagehide();s.store[key]=format(tasks[1].id);
    s.events.pageshow({persisted:true});await flush();
    assert.ok(s.dom.replyStatus.textContent.includes(tasks[1].id));
    assert.equal(s.store[key],format(tasks[1].id));
    assert.equal(s.dom.text.disabled,true);
    const count=s.calls.length;
    s.store[key]=format(tasks[0].id);s.dom.leaveReply.onclick();
    assert.equal(s.store[key],format(tasks[0].id));
    assert.equal(s.calls.length,count);
  });
}
test("reading an old answer without the model never submits or adds context",async()=>{
  const s=await page();await s.send();
  const t=s.data.tasks[0];
  t.state="accepted";
  t.spec=JSON.stringify({...JSON.parse(t.spec),release_after_text:true});
  const old=await page({snap:s.data,available:[]}),card=historical(old);
  old.diagFailure=true;
  await card.read();await card.read();
  assert.match(card.text(),/已请求用完卸载/);
  assert.equal(card.text().split(old.answer).length,2);
  assert.equal(old.shown(),"");
  assert.deepEqual(old.actions(),["snapshot","diagnostics","result","result"]);
});
for(const issue of ["corrupt","invalid utf8","wrong type","wrong identity","duplicate","blank"]){
  test("manual history rejects "+issue+" without retry",async()=>{
    const s=await page();await s.send();
    const t=s.data.tasks[0];
    if(issue==="duplicate")s.data.tasks.push({...t});
    if(issue==="wrong identity")t.spec=JSON.stringify({...JSON.parse(t.spec),request:"c".repeat(32)});
    const bytes=issue==="invalid utf8"?Buffer.from([255]):issue==="blank"?"   ":null;
    if(bytes)t.hash=sha(bytes);
    const old=await page({snap:s.data}),target=historical(old);
    if(bytes)old.returned=bytes;
    if(issue==="corrupt")old.returned="wrong payload";
    if(issue==="wrong type")old.suffix="json";
    await target.read();
    assert.match(target.text(),/未通过核对/);
    assert.doesNotMatch(target.text(),/wrong payload|合成回答|�/);
    assert.equal(old.actions().some(a=>["submit","run","decide"].includes(a)),false);
    assert.equal(old.actions().filter(a=>a==="result").length,["duplicate","wrong identity"].includes(issue)?0:1);
  });
}
test("replaced history card never receives a late answer",async()=>{
  const s=await page();await s.send();
  const old=await page({snap:s.data}),card=historical(old);
  old.waitReply=deferred();
  const work=card.read();
  while(!old.actions().includes("result"))await flush();
  old.data.tasks[0].revoked=1;
  await old.dom.refresh.onclick();
  old.waitReply.release();await work;
  assert.equal(card.text(),"");
  assert.equal(old.dom.tasks.children[0].children.some(x=>x.textContent==="查看成果"),false);
});
test("original Studio rejects swapped answer bytes, changed task or revoked state",async()=>{
  const s=await page();await s.send();
  const row=s.data.tasks[0],t={...row,spec:JSON.parse(row.spec)};
  const state={tasks:[t]},src=file("studio.js");
  const ctx=vm.createContext({state,atob,crypto:webcrypto,TextDecoder});
  vm.runInContext(src.slice(src.indexOf("async function checkedReply"),src.indexOf("async function show(")),ctx);
  const r={suffix:"txt",data:Buffer.from(s.answer).toString("base64")};
  assert.equal(Buffer.from(await ctx.checkedReply(t,r)).toString(),s.answer);
  await assert.rejects(ctx.checkedReply(t,{...r,data:btoa("other")}));
  for(const tasks of [[],[t,t],[{...t,revoked:1}],[{...t,spec:{...t.spec,pin:"b"}}]]){
    state.tasks=tasks;
    await assert.rejects(ctx.checkedReply(t,r));
  }
});
test("Studio previews only the last selected answer and accepts its exact task, including short ID collisions",async()=>{
  const src=file("studio.js");
  const code=src.slice(src.indexOf("function receiptNumber("),src.indexOf("function receiptMatches("))+
    src.slice(src.indexOf("async function checkedReply"),src.indexOf("async function restoreReference("));
  for(const order of ["first","last","late-error","bad-latest","late-hash"]){
    const rows=["first","last"].map((answer,i)=>{
      const task="abcdef01"+String(i).repeat(24);
      return {id:task,state:"review",revoked:0,project,hash:sha(answer),
        spec:{request:task,project,kind:"text",input_hash:sha("q"),name:first.name,pin,model:{name:first.name,digest:pin}}};
    });
    const [a,b]=rows,reads=[deferred(),deferred()],hash=deferred();
    const opened=[],accepted=[],dom={preview:element("div"),decisions:element("div")};
    const ctx=vm.createContext({visit:1,locked:false,pid:project,receiptEpoch:0,state:{tasks:rows},remote:true,
      atob,TextDecoder,Blob,crypto:{subtle:{digest:async(algorithm,bytes)=>{
        if(order==="late-hash"&&new TextDecoder().decode(bytes)==="first")await hash.promise;
        return webcrypto.subtle.digest(algorithm,bytes);
      }}},labels:{text:"文本"},renderText:t=>t,el:element,$:k=>dom[k],
      details:()=>{},receipt:()=>{},watchReceipt:()=>{},registeredVersion:()=>pin,button:(title,click)=>({title,click}),
      modal:(title,body)=>{opened.push([title,body]);ctx.receiptEpoch++},
      decide:(t,action,digest)=>accepted.push([t.id,action,digest]),
      api:async(action,args)=>{
        assert.equal(action,"result");
        const i=args.ident===a.id?0:1;
        await reads[i].promise;
        if(!i&&order==="late-error")throw Error("outdated");
        return {suffix:"txt",data:btoa(i?(order==="bad-latest"?"other":"last"):"first")};
      }});
    vm.runInContext(code,ctx);
    const firstRead=ctx.show(a);
    if(order==="late-hash"){reads[0].release();await flush()}
    const lastRead=ctx.show(b);
    if(order==="first"){reads[0].release();await firstRead;assert.deepEqual(opened,[])}
    reads[1].release();
    if(order==="bad-latest")await assert.rejects(lastRead,/未通过核对/);
    else await lastRead;
    reads[0].release();hash.release();await firstRead;
    if(order==="bad-latest"){assert.deepEqual(opened,[]);continue}
    assert.deepEqual(opened,[["文本 · "+first.name+" · "+b.id.slice(0,12),"last"]]);
    dom.decisions.children.find(x=>x.title==="确认验收并保留").click();
    assert.deepEqual(accepted,[[b.id,"accept",b.hash]]);
  }
});
test("manual model changes never carry a different model's provenance",async()=>{
  const s=await page();
  s.select(first.name);
  assert.equal(s.dom.source.value,"fixture");
  s.select(other.name);
  assert.equal(s.dom.source.value,"");
  assert.equal(s.dom.license.value,"");
  assert.equal(s.dom.memory.value,"");
  await s.send();
  assert.equal(s.actions().includes("submit"),false);
});

test("a lost submit never auto-runs; refresh keeps only the scoped id",async()=>{
  const s=await page();
  s.submitLost=true;
  await s.send();
  assert.deepEqual(s.actions().slice(-2),["submit","snapshot"]);
  assert.match(s.dom.replyStatus.textContent,/排队/);
  assert.equal(s.store["studio.reply.personal"],id);
  assert.doesNotMatch(JSON.stringify(s.store),/合成问题|fixture/);
  assert.equal(s.dom.text.disabled,true);
  const t=await page({store:s.store,snap:s.data});
  assert.equal(t.dom.text.disabled,true);
  assert.equal(t.actions().includes("result"),false);
  t.data.tasks[0].state="review";
  await t.dom.checkReply.onclick();
  assert.match(t.dom.replyStatus.textContent,/查看成果/);
  assert.equal(t.actions().includes("result"),false);
  assert.equal(t.dom.model.value,"");
  assert.equal(t.dom.text.disabled,true);
  t.select(first.name);
  assert.equal(t.dom.text.disabled,false);
});
test("a run timeout can recover an already completed receipt without re-execution",async()=>{
  const s=await page();
  s.timeout=true;
  await s.send();
  assert.match(s.shown(),/合成回答/);
  assert.deepEqual(s.actions().slice(-4),["submit","run","snapshot","result"]);
  assert.equal(s.calls.find(c=>c.action==="run").timeout,90000);
  assert.equal(s.store["studio.reply.personal"],undefined);
});
test("read failure allows only rechecking the exact task",async()=>{
  const s=await page();
  s.blockRead=true;
  await s.send();
  assert.equal(s.dom.text.disabled,true);
  s.blockRead=false;
  s.data.tasks.unshift({...s.data.tasks[0],id:"0".repeat(32)});
  await s.dom.checkReply.onclick();
  assert.deepEqual(s.actions().slice(-2),["snapshot","result"]);
  assert.equal(s.calls.at(-1).args.ident,id);
  assert.match(s.shown(),/合成回答/);
  assert.equal(s.actions().filter(a=>a==="run").length,1);
});
for(const [hold,note,finished] of [["grant_changed",/原模型许可已变化/,true],
  ["original_role",/原提交角色.*请勿重发/,true],
  ["owner_only",/仅可在本机/,true],["unconfirmed",/无法核实/,false],["hidden-detail",/无法核实/,false]]){
  test("queued receipt and recovery agree without retry for "+hold,async()=>{
    const s=await page();
    s.state="queued";s.runStatus=403;s.change=row=>row.run_hold=hold;
    await s.send();
    const card=s.dom.tasks.children[0],recovery=s.main.children[0].children[0];
    for(const msg of [s.dom.replyStatus.textContent,recovery.textContent,card.children.at(-1).textContent]){
      assert.match(msg,note);
      assert.doesNotMatch(msg,/hidden-detail|从原任务执行|手动执行/);
    }
    assert.equal(card.children.some(child=>child.textContent==="执行"),false);
    assert.equal(s.dom.text.disabled,!finished);
    assert.equal(s.store["studio.reply.personal"],finished?undefined:id);
    assert.deepEqual(s.actions().filter(a=>["submit","run","result"].includes(a)),["submit","run"]);
  });
}
test("manual execution refreshes the original card on a permission change",async()=>{
  const s=await page({reading:device(18000)});
  s.submitLost=true;await s.send();
  s.state="queued";s.runStatus=403;s.change=row=>row.run_hold="grant_changed";
  s.awaited={action:"run",gate:deferred()};s.wait=deferred();
  const run=s.dom.tasks.children[0].children.find(child=>child.textContent==="执行").onclick();
  await Promise.race([s.awaited.gate.promise,run]);
  s.visible(false);s.visible(true);
  assert.equal(s.actions().at(-1),"run");
  s.wait.release();await run;await flush();
  assert.equal(s.actions().at(-1),"diagnostics");
  assert.match(s.dom.replyStatus.textContent,/原模型许可已变化/);
  assert.match(s.dom.status.textContent,/原模型许可已变化/);
  assert.equal(s.dom.tasks.children[0].children.some(child=>child.textContent==="执行"),false);
  assert.equal(s.actions().filter(a=>a==="run").length,1);
});
for(const state of ["running","unknown","queued"]){
  test("no duplicate submission when "+state,async()=>{
    const s=await page();
    s.state=state;s.runStatus=409;
    await s.send();
    await s.dom.checkReply.onclick();
    assert.equal(s.dom.text.disabled,true);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.equal(s.actions().includes("result"),false);
    const count=s.calls.length;s.dom.leaveReply.onclick();
    assert.equal(s.calls.length,count);
    assert.equal(s.dom.text.disabled,false);
  });
}
for(const note of ["生成已结束，未返回有效正文","生成已结束，达到长度限制，未收取截断文本（生成 4096 token）",
    "生成已结束，结束原因缺失或不支持，未收取文本","not safe"]){
  test("render only verified categories of final failures "+note,async()=>{
    const s=await page();
    s.runStatus=400;s.state="failed";
    s.data.events=[{task:id,action:"failed",note}];
    await s.send();
    assert.ok(s.dom.replyStatus.textContent.includes(note.startsWith("生成")?note:"执行失败"));
    assert.doesNotMatch(s.dom.replyStatus.textContent,/not safe/);
    assert.equal(s.actions().includes("result"),false);
  });
}
for(const field of ["input_hash","request","pin","name","project","kind"]){
  test("a mismatched "+field+" cannot attach an unrelated answer",async()=>{
    const s=await page();
    s.change=row=>{row.spec=JSON.stringify({...JSON.parse(row.spec),[field]:"mismatch"})};
    await s.send();
    assert.equal(s.actions().includes("result"),false);
    assert.doesNotMatch(s.shown(),/合成回答/);
    assert.equal(s.dom.text.disabled,true);
  });
}
test("a duplicate receipt, revoked task or corrupted reply never enters context",async()=>{
  for(const mode of ["duplicate","revoked","corrupt"]){
    const s=await page();
    if(mode==="duplicate")s.change=t=>s.data.tasks.push({...t});
    if(mode==="revoked")s.change=t=>{t.revoked=1};
    if(mode==="corrupt")s.returned="other";
    await s.send();
    assert.equal(s.shown(),"");
    assert.equal(s.dom.follow.disabled,true);
  }
});
test("changing a model and returning before a read finishes cannot resurrect a conversation",async()=>{
  const s=await page();s.waitReply=deferred();
  const work=s.send();
  while(!s.actions().includes("result"))await flush();
  s.select(other.name);s.select(first.name);s.waitReply.release();
  await work;
  assert.equal(s.shown(),"");
  assert.match(s.dom.replyStatus.textContent,/查看成果/);
});
test("refreshing a repinned name or duplicate clears the choice and registration",async()=>{
  const s=await page({available:[first]});
  s.dom.source.value="manual";
  await s.dom.refresh.onclick();
  assert.equal(s.dom.source.value,"manual");
  s.available=[{...first,digest:"3".repeat(64)}];
  await s.dom.refresh.onclick();
  assert.equal(s.dom.model.value,"");assert.equal(s.dom.source.value,"");
  s.available=[first,first];
  await s.dom.refresh.onclick();
  assert.equal(s.dom.model.disabled,true);
});
test("no run after a mismatched submit response",async()=>{
  const s=await page();
  s.submitId="9".repeat(32);await s.send();
  assert.equal(s.actions().includes("run"),false);
  assert.match(s.dom.replyStatus.textContent,/回执不符/);
  assert.equal(s.store["studio.pending.personal."+id],"submit");
  assert.equal(s.store["studio.reply.personal"],id);
});
test("a foreign success cannot replace or erase the original registration after reopening",async()=>{
  for(const kind of ["text","embedding","load","unload","report"]){
    const s=await page({mode:"control"});
    s.submitId="9".repeat(32);
    const args={request:id,project,kind,data:"",name:first.name,pin};
    await assert.rejects(s.transport.api("submit",args),/回执不符/);
    assert.equal(s.store["studio.pending.personal."+id],"submit");
    assert.equal(s.transport.hasPending(s.submitId),false);
    const reopened=await page({mode:"control",store:s.store,snap:s.data});
    assert.equal(reopened.transport.hasPending(id),true);
    await assert.rejects(reopened.transport.api("submit",args),/已有同编号回执/);
    assert.equal(reopened.actions().some(k=>["submit","run"].includes(k)),false);
  }
});
test("only an exact version refusal clears its own pending ID without retiring a permission",async()=>{
  for(const kind of ["text","embedding","load","unload"]){
    const args={kind,project,request:id,name:first.name,pin,approval_version:"1".repeat(64)};
    for(const patch of [{},{request:"b".repeat(32)},{project:"c".repeat(32)},
                        {registered:true},{extra:"unexpected"}]){
      const s=await page();
      s.refusal={body:{reason:"model_version_changed",...patch}};
      const precise=!Object.keys(patch).length;
      await assert.rejects(s.transport.api("submit",args),err=>Boolean(err.modelNotRegistered)===precise);
      assert.equal(s.transport.hasPending(id),!precise);
      assert.equal(s.transport.currentGrant(args),true);
    }
  }
});
test("changed model clears stale choice without losing a draft or another task",async()=>{
  for(const mode of ["chat","lab"])for(const role of ["personal","test"]){
    const m=role==="personal"?{...first,approval_version:"1".repeat(64)}:first;
    const previous="studio.pending."+role+"."+"c".repeat(32);
    const s=await page({mode,role,available:[m,other],store:{[previous]:"run"}});
    s.refusal={body:{reason:"model_version_changed"}};
    s.select(m.name);
    if(mode==="chat")await s.send("keep this draft");
    else await s.dom.embedding.onclick();
    assert.match(s.dom.replyStatus.textContent,/目录有变.*未登记、未执行/);
    assert.equal(s.dom.model.value,"");
    assert.equal(s.dom.license.value,"");
    assert.equal(s.transport.currentGrant(m),true);
    if(mode==="chat")assert.equal(s.dom.prompt.value,"keep this draft");
    assert.deepEqual(s.store,{[previous]:"run"});
    assert.equal(s.actions().includes("run"),false);
    assert.equal(s.dom.text.disabled,true);
  }
});
test("late model refusal cannot deselect a new model or clear its draft",async()=>{
  const s=await page();
  s.refusal={body:{reason:"model_version_changed"}};
  s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
  const old=s.send("before");
  await Promise.race([old,s.awaited.gate.promise]);
  s.select(other.name);s.dom.source.value="new";s.dom.prompt.value="after";
  s.submitWait.release();await old;
  assert.equal(s.dom.model.value,other.name);
  assert.equal(s.dom.source.value,"new");
  assert.equal(s.dom.prompt.value,"after");
  assert.deepEqual(s.store,{});
});
test("device failure after a valid answer keeps it visible and blocks new sends",async()=>{
  const s=await page();
  await s.send();
  s.diagFailure=true;await s.dom.refresh.onclick();
  assert.equal(s.dom.model.disabled,true);
  assert.match(s.shown(),/合成回答/);
});

const localSource=file("studio.js");
function vectorTask(patch={}){
  const result={kind:"embedding",model:first.name,reported_model:first.name,
    dimensions:3072,related_similarity:0.852,unrelated_similarity:-0.25,...patch};
  const spec={kind:"embedding",project,request:id,name:first.name,pin,model:{name:first.name,digest:pin},input_hash:sha("")};
  const output=JSON.stringify(result);
  const row={id,project,state:"accepted",spec,hash:sha(output),revoked:0};
  return {row,output,data:{data:Buffer.from(output).toString("base64"),suffix:"json"}};
}
function unloadTask(patch={}){
  const {row}=vectorTask();
  row.spec.kind="unload";
  const output=JSON.stringify({action:"unload",model:first.name,scope:"target",resident:{},...patch});
  row.hash=sha(output);
  return {row,output,data:{data:btoa(output),suffix:"json"}};
}
function localReader(row){
  const ctx=vm.createContext({state:{tasks:[row]},atob,crypto:webcrypto,TextDecoder});
  vm.runInContext(localSource.slice(localSource.indexOf("async function checkedReply"),localSource.indexOf("async function show(")),ctx);
  return ctx;
}
async function labHistory(row,output){
  const snap={projects:[{id:project,title:"synthetic"}],events:[],tasks:[{...row,spec:JSON.stringify(row.spec)}]};
  const s=await page({mode:["load","unload","import"].includes(row.spec.kind)?"control":"lab",snap,available:[]});
  s.suffix="json";s.answer=output;
  return s;
}
test("Studio and control distinguish original import receipts from verified weight bindings",async()=>{
  const name="studio-"+id+":latest",manifest=other.digest;
  const spec={request:id,project,kind:"import",name,pin};
  const installed={name,digest:"sha256:"+manifest,bytes:128};
  const legacy={source_sha256:pin,installed};
  const proof={kind:"gguf-sha256-v1",source:pin,manifest,bytes:100};
  for(const [receipt,expected] of [[legacy,/未独立核验安装权重/],[{...legacy,weight_check:proof},/导入时已核对清单和模型权重/]]){
    const output=JSON.stringify(receipt);
    const row={id,project,state:"accepted",revoked:0,hash:sha(output),spec};
    const reader=localReader(row);
    const data={suffix:"json",data:btoa(output)};
    assert.equal(Buffer.from(await reader.checkedReply(row,data)).toString(),output);
    assert.match(reader.importSummary(row,spec,output),expected);
    const control=await labHistory(row,output);
    const card=historical(control);
    await card.read();
    assert.match(card.text(),expected);assert.ok(card.text().includes(output));
    assert.equal(control.actions().some(x=>["submit","run","decide"].includes(x)),false);
    reader.state.tasks=[{...row,revoked:1}];
    await assert.rejects(reader.checkedReply(row,data));
  }
});
test("a stale or contradictory import proof cannot be presented as verified",async()=>{
  const name="studio-"+id+":latest",manifest=other.digest;
  const proof={kind:"gguf-sha256-v1",source:pin,manifest,bytes:100};
  const installed={name,digest:manifest,bytes:128};
  for(const issue of ["body","weight","manifest","size","name","version","source","request"]){
    const receipt={source_sha256:pin,installed:{...installed},weight_check:{...proof}};
    const spec={request:id,project,kind:"import",name,pin};
    if(issue==="request")spec.request="3".repeat(32);
    if(issue==="source")receipt.source_sha256=manifest;
    if(issue==="name")receipt.installed.name="other";
    if(issue==="weight")receipt.weight_check.source=manifest;
    if(issue==="manifest")receipt.weight_check.manifest=pin;
    if(issue==="size")receipt.weight_check.bytes=true;
    if(issue==="version")receipt.weight_check.kind="unknown";
    const output=JSON.stringify(receipt);
    const row={id,project,state:"review",revoked:0,hash:sha(issue==="body"?"different":output),spec};
    await assert.rejects(localReader(row).checkedReply(row,{suffix:"json",data:btoa(output)}));
    const control=await labHistory(row,output);
    const card=historical(control);
    await card.read();
    assert.match(card.text(),/导入回执未通过核对/);
    assert.ok(!card.text().includes(pin));
  }
});
for(const kind of ["load","unload"])
test("only an exact duplicate "+kind+" refusal clears this tab's pending request without retiring its grant",async()=>{
  const args={kind,project,request:id,approval_version:"1".repeat(64)};
  for(const patch of [{},{request:"b".repeat(32)},{project:"c".repeat(32)},
                      {registered:true},{extra:"unexpected"},{reason:"not-a-receipt"},
                      {reason:kind==="load"?"unload_pending":"load_pending"}]){
    const s=await page();
    s.refusal={body:{reason:kind+"_pending",...patch}};
    const precise=!Object.keys(patch).length;
    const start=s.calls.length;
    await assert.rejects(s.transport.api("submit",args),error=>Boolean(error[kind+"Pending"])===precise);
    assert.equal(s.transport.currentGrant(args),true);
    assert.equal(s.transport.hasPending(id),!precise);
    assert.deepEqual(s.actions().slice(start),precise?["submit"]:["submit","snapshot"]);
  }
});
function warmupTask(patch={}){
  const {row}=vectorTask();
  row.spec.kind="load";
  const resident={[first.name]:{digest:pin,bytes:0}};
  const output=JSON.stringify({action:"load",model:first.name,scope:"target",resident,...patch});
  row.hash=sha(output);
  return {row,output,data:{data:btoa(output),suffix:"json"}};
}
test("control and Studio verify scoped and historic warm-up receipts, omitting unrelated models",async()=>{
  for(const old of [true,false]){
    const {row,output,data}=warmupTask(old?{scope:undefined,resident:{
      [first.name]:{digest:pin,bytes:1572864},unrelated:{digest:"other"}}}:{});
    const ctx=localReader(row),s=await labHistory(row,output),card=historical(s);
    assert.equal(Buffer.from(await ctx.checkedReply(row,data)).toString(),output);
    await card.read();
    const summary=ctx.loadSummary(output,first.name,pin);
    assert.match(summary,old?/1\.5 MiB/:/0\.0 MiB/);
    assert.match(summary,/当时.*当前是否仍驻留/);
    assert.ok(card.text().includes(summary));
    assert.doesNotMatch(card.text(),/unrelated/);
    assert.equal(s.actions().includes("run"),false);
  }
});
test("warm-up receipt cannot substitute another digest, scope, operation, size or task output",async()=>{
  const target=(bytes,digest=pin)=>({[first.name]:{digest,bytes}});
  for(const patch of [{action:"unload"},{model:"other"},{scope:"all"},{resident:{}},
    {resident:target(10,other.digest)},{resident:{...target(10),unrelated:{}}},
    {resident:target(null)},{resident:target(-1)},{resident:target(1.2)},{resident:target(true)},{}]){
    const {row,output,data}=warmupTask(patch);
    if(!Object.keys(patch).length)row.hash=sha("wrong");
    await assert.rejects(localReader(row).checkedReply(row,data));
    const s=await labHistory(row,output),card=historical(s);
    await card.read();assert.match(card.text(),/预热回执未通过核对/);
  }
  const {row,data}=warmupTask(),ctx=localReader(row);
  const pending=ctx.checkedReply(row,data);
  ctx.state.tasks=[{...row,revoked:1}];
  await assert.rejects(pending);
});
test("release evidence is historical, original receipts remain readable without a current device",async()=>{
  for(const old of [true,false]){
    const {row,output,data}=unloadTask(old?{scope:undefined,resident:{unrelated:{digest:pin}}}:{});
    const ctx=localReader(row),s=await labHistory(row,output),card=historical(s);
    assert.equal(Buffer.from(await ctx.checkedReply(row,data)).toString(),output);
    await card.read();
    const message=ctx.unloadSummary(output,first.name);
    assert.match(message,old?/旧版.*名称/:/不能证明显存已回收/);
    assert.ok(card.text().includes(message));
    assert.doesNotMatch(card.text(),/unrelated/);
    assert.equal(s.actions().includes("run"),false);
  }
});
test("release receipt requires task digest, exact target, scope and live page",async()=>{
  for(const patch of [{action:"load"},{model:"other"},{scope:"other"},{resident:[]},
                      {resident:{another:{}}},{scope:undefined,resident:{[first.name]:{}}},{}]){
    const {row,output,data}=unloadTask(patch);
    if(!Object.keys(patch).length)row.hash=sha("swapped");
    await assert.rejects(localReader(row).checkedReply(row,data));
    const s=await labHistory(row,output),card=historical(s);
    await card.read();assert.match(card.text(),/卸载回执未通过核对/);
  }
  const {row,data}=unloadTask(),ctx=localReader(row);
  const pending=ctx.checkedReply(row,data);
  ctx.state.tasks=[{...row,revoked:1}];
  await assert.rejects(pending);
});
for(const reported_model of [first.name,null,undefined]){
  test("lab and Studio reopen vector evidence offline with engine report "+reported_model,async()=>{
    const {row,output,data}=vectorTask({reported_model});
    const ctx=localReader(row);
    assert.equal(Buffer.from(await ctx.checkedReply(row,data)).toString(),output);
    const s=await labHistory(row,output),card=historical(s);
    await card.read();await card.read();
    const summary=ctx.vectorSummary(output,first.name);
    assert.match(summary,reported_model?/引擎回报型号 first/:/型号未核实/);
    assert.match(summary,/3072 维.*0\.8520.*-0\.2500/);
    assert.ok(card.text().includes(summary));
    assert.equal(card.text().split(output).length,2);
    assert.equal(s.shown(),"");
    assert.deepEqual(s.actions(),["snapshot","diagnostics","result","result"]);
  });
}
for(const patch of [{kind:"text"},{model:"other"},{reported_model:"different"},{dimensions:0},
  {related_similarity:2},{unrelated_similarity:null},{dimensions:2.5}]){
  test("vector reports reject inconsistent payloads even with matching bytes "+JSON.stringify(patch),async()=>{
    const {row,output,data}=vectorTask(patch);
    await assert.rejects(localReader(row).checkedReply(row,data));
    const s=await labHistory(row,output),card=historical(s);
    await card.read();
    assert.match(card.text(),/向量样本未通过核对/);
    assert.ok(!card.text().includes(output));
  });
}
test("both entries withhold substituted, invalid and mismatched vector content",async()=>{
  for(const issue of ["changed","type","project","pin","invalid"]){
    const {row,data}=vectorTask();
    if(issue==="type")data.suffix="txt";
    if(issue==="changed")data.data=vectorTask({dimensions:4}).data.data;
    if(issue==="project")row.spec.project="e".repeat(32);
    if(issue==="pin")row.spec.model.digest="6".repeat(64);
    if(issue==="invalid"){row.hash=sha("not json");data.data=btoa("not json")}
    await assert.rejects(localReader(row).checkedReply(row,data));
    const s=await labHistory(row,Buffer.from(data.data,"base64").toString()),card=historical(s);
    s.suffix=data.suffix;
    await card.read();assert.match(card.text(),/未通过核对/);
    assert.equal(s.actions().some(a=>["submit","run","decide"].includes(a)),false);
  }
});
test("a revoked or reidentified result invalidates both a late read and an open preview",async()=>{
  const {row,output,data}=vectorTask();
  const ctx=localReader(row);
  assert.equal(ctx.currentReply(row),true);
  const pending=ctx.checkedReply(row,data);
  ctx.state.tasks=[{...row,revoked:1}];
  await assert.rejects(pending);
  for(const tasks of [[],[row,row],[{...row,revoked:1}],[{...row,state:"failed"}],
    [{...row,spec:{...row.spec,request:"e".repeat(32)}}],[{...row,hash:sha("other")}]]) {
    ctx.state.tasks=tasks;
    assert.equal(ctx.currentReply(row),false);
  }
  const s=await labHistory(row,output),card=historical(s);
  s.waitReply=deferred();
  const read=card.read();while(!s.actions().includes("result"))await flush();
  s.data.tasks[0].revoked=1;await s.dom.refresh.onclick();
  s.waitReply.release();await read;
  assert.equal(card.text(),"");
  assert.equal(s.dom.tasks.children[0].children.some(x=>x.textContent==="查看成果"),false);
});
for(const mode of ["chat","lab"]){
  test(mode+" does not cancel a revoking refresh by submitting stale choices",async()=>{
    const s=await page({mode,available:[first]});
    s.diagnosticWait=deferred();
    const loading=s.dom.refresh.onclick();await flush();
    assert.equal(s.dom.text.disabled,true);
    await s.send();
    s.available=[];s.diagnosticWait.release();await loading;
    assert.equal(s.actions().includes("submit"),false);
    assert.equal(s.dom.model.value,"");
  });
  test(mode+" does not execute a registration acknowledged during a new lookup",async()=>{
    const s=await page({mode,available:[first]});
    s.submitWait=deferred();
    const work=s.send();
    while(!s.actions().includes("submit"))await flush();
    s.diagnosticWait=deferred();
    const loading=s.dom.refresh.onclick();await flush();
    s.submitWait.release();await work;
    assert.match(s.dom.replyStatus.textContent,/未请求执行/);
    s.diagnosticWait.release();await loading;
    assert.equal(s.dom.text.disabled,true);
    assert.equal(s.actions().includes("run"),false);
    await s.dom.checkReply.onclick();
    assert.match(s.dom.replyStatus.textContent,/排队/);
  });
}
for(const change of ["revoked","duplicate","replaced"]){
  test("a newer "+change+" snapshot blocks a late chat answer and follow-up",async()=>{
    const s=await page({available:[first]});s.waitReply=deferred();
    const work=s.send();while(!s.actions().includes("result"))await flush();
    const t=s.data.tasks[0];
    if(change==="revoked")t.revoked=1;
    if(change==="duplicate")s.data.tasks.push({...t});
    if(change==="replaced")t.hash=sha("new bytes");
    await s.dom.refresh.onclick();
    s.waitReply.release();await work;
    assert.equal(s.shown(),"");assert.equal(s.dom.follow.disabled,true);
    assert.match(s.dom.replyStatus.textContent,/未采用/);
    assert.equal(s.dom.prompt.value,"合成问题");
    await s.dom.checkReply.onclick();
    assert.equal(s.shown(),"");
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.equal(s.dom.text.disabled,change!=="revoked");
  });
}
for(const kind of ["text","embedding"]){
  test("lab "+kind+" lost registration survives same-tab reload without cross-kind replay",async()=>{
    const s=await page({mode:"lab",available:[first]});
    s.submitLost=true;
    await s.dom[kind].onclick();
    assert.deepEqual(s.actions().slice(-2),["submit","snapshot"]);
    assert.deepEqual(s.calls.find(c=>c.action==="submit").timeout,30000);
    assert.equal(s.dom.text.disabled,true);assert.equal(s.dom.embedding.disabled,true);
    assert.deepEqual(Object.keys(s.store).sort(),["studio.lab.personal","studio.pending.personal."+id]);
    assert.equal(s.store["studio.lab.personal"],[id,project,kind].join("."));
    assert.doesNotMatch(JSON.stringify(s.store),/fixture|知识库/);
    const otherTab=await page({mode:"chat",store:s.store,snap:s.data,available:[first]});
    assert.equal(otherTab.dom.text.disabled,false);
    const back=await page({mode:"lab",store:s.store,snap:s.data,available:[first]});
    assert.equal(back.dom.text.disabled,true);assert.equal(back.dom.embedding.disabled,true);
    assert.match(back.dom.replyStatus.textContent,/排队/);
    await back.dom.text.onclick();await back.dom.embedding.onclick();
    assert.equal(back.actions().some(a=>["submit","run","result"].includes(a)),false);
    s.data.tasks[0].state="review";
    await back.dom.checkReply.onclick();
    assert.equal(back.dom.text.disabled,false);assert.equal(back.dom.embedding.disabled,false);
    assert.equal(s.store["studio.lab.personal"],undefined);
    assert.match(back.dom.replyStatus.textContent,/查看成果/);
    assert.equal(back.actions().includes("result"),false);
  });
  test("lab "+kind+" execution timeout reconciles without automatic replay or answer adoption",async()=>{
    const s=await page({mode:"lab",available:[first]});
    s.timeout=true;
    await s.dom[kind].onclick();
    assert.deepEqual(s.actions().slice(-3),["submit","run","snapshot"]);
    assert.equal(s.calls.find(c=>c.action==="run").timeout,90000);
    assert.match(s.dom.replyStatus.textContent,/查看成果/);
    assert.equal(s.store["studio.lab.personal"],undefined);
    assert.equal(s.shown(),"");
  });
}
test("lab refuses wrong, ambiguous, incomplete or cross-version recovery evidence",async()=>{
  for(const reason of ["kind","project","duplicate","missing","revoked","pin","input"]){
    const s=await page({mode:"lab",available:[first]});
    s.submitId="8".repeat(32);
    await s.dom.embedding.onclick();
    assert.match(s.dom.replyStatus.textContent,/回执不符/);
    const t=s.data.tasks[0],spec=JSON.parse(t.spec);
    t.state="review";
    if(reason==="kind")spec.kind="text";
    if(reason==="project")t.project=spec.project="9".repeat(32);
    if(reason==="duplicate")s.data.tasks.push({...t});
    if(reason==="missing")s.data.tasks=[];
    if(reason==="revoked")delete t.revoked;
    if(reason==="pin")spec.model.digest=spec.pin="8".repeat(64);
    if(reason==="input")spec.input_hash=sha("wrong");
    t.spec=JSON.stringify(spec);
    await s.dom.checkReply.onclick();
    assert.match(s.dom.replyStatus.textContent,/无法核对/);
    assert.equal(s.dom.text.disabled,true);
    assert.equal(s.actions().includes("run"),false);
    if(["kind","project"].includes(reason)){
      const back=await page({mode:"lab",store:s.store,snap:s.data});
      assert.match(back.dom.replyStatus.textContent,/无法核对/);
      assert.equal(back.dom.embedding.disabled,true);
    }
  }
});
test("lab unknown task or unreadable state holds both samples until explicitly released",async()=>{
  const s=await page({mode:"lab",available:[first]});
  s.state="unknown";s.blockRead=true;
  await s.dom.text.onclick();
  assert.equal(s.dom.embedding.disabled,true);
  s.blockRead=false;await s.dom.checkReply.onclick();
  assert.match(s.dom.replyStatus.textContent,/结果未知/);
  const before=s.calls.length;
  s.dom.leaveReply.onclick();assert.equal(s.calls.length,before);
  assert.equal(s.dom.embedding.disabled,false);
  assert.equal(s.data.tasks[0].state,"unknown");
  assert.equal(s.actions().filter(a=>a==="run").length,1);
});
for(const mode of ["chat","lab"]){
  test(mode+" manual run reconciles both notices when the completion response is lost",async()=>{
    const s=await page({mode,available:[first],reading:device(18000)});
    s.submitLost=true;await s.send();
    assert.match(s.dom.replyStatus.textContent,/排队/);
    s.runStatus=502;
    await s.dom.tasks.children[0].children.find(c=>c.textContent==="执行").onclick();
    assert.match(s.dom.replyStatus.textContent,/已完成/);
    assert.equal(s.dom.status.textContent,s.dom.replyStatus.textContent);
    assert.equal(s.dom.text.disabled,mode==="chat");
    assert.deepEqual(s.actions().filter(a=>["submit","run","result"].includes(a)),["submit","run"]);
  });
}
function device(free,loaded={}){
  return {gpu:{status:"ok",devices:[{memory_free_mib:free}]},loaded};
}

// The words in a follow-up are never a substitute for current receipts.
async function chatWithAnswer(){
  const s=await page({available:[first],reading:device(18000)});
  s.data.projects[0].closed=0;
  await s.send("original");
  assert.match(s.shown(),/合成回答/);
  s.uuid="d".repeat(32);s.dom.prompt.value="my next question";s.dom.follow.checked=true;
  return s;
}
const chatRefused={reason:"chat_source_withdrawn"};
for(const role of ["personal","test"]){
  test(role+" exact chat withdrawal keeps the draft and model, clears just one receipt and never retries",async()=>{
    const m=role==="personal"?{...first,approval_version:"2".repeat(64)}:first;
    const old="studio.pending."+role+"."+"8".repeat(32);
    const s=await page({role,available:[m],reading:device(18000),store:{[old]:"run"}});
    await s.send("first");
    const d=s.dom;s.uuid="2".repeat(32);d.follow.checked=true;
    d.license.value="fixture terms";d.memory.value="2345";
    s.refusal={body:chatRefused};s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
    const work=s.send("second");await s.awaited.gate.promise;
    s.data.tasks[0].state="cancelled";s.data.tasks[0].revoked=1;
    d.prompt.value="edited";
    s.submitWait.release();await work;
    assert.deepEqual(s.store,{[old]:"run"});
    assert.match(d.replyStatus.textContent,/追问未登记、未执行/);
    assert.ok(d.checkReply.hidden&&d.follow.disabled&&!d.follow.checked);
    assert.equal(s.shown(),"");assert.equal(d.prompt.value,"edited");
    assert.equal(d.model.value,first.name);assert.equal(d.memory.value,"2345");
    assert.ok(!d.text.disabled&&s.transport.currentGrant(m));
    assert.deepEqual(s.actions().slice(-3),["snapshot","submit","snapshot"]);
    assert.equal(s.actions().filter(x=>x==="run").length,1);
    await d.reloadModels.onclick();
    assert.equal(d.model.value,first.name);assert.equal(d.license.value,"fixture terms");
    s.refusal=null;s.uuid="3".repeat(32);await d.text.onclick();
    const args=s.calls.filter(c=>c.action==="submit").at(-1).args;
    assert.equal(Buffer.from(args.data,"base64").toString(),"edited");
    assert.equal(args.chat_receipts,undefined);
    assert.equal(s.actions().filter(x=>x==="run").length,2);
  });
}
test("a late chat withdrawal cannot alter a new project's model and draft",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.data.projects.push({id:"3".repeat(32),title:"different",closed:0});
  s.refusal={body:chatRefused};s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
  const work=d.text.onclick();await s.awaited.gate.promise;
  s.project("3".repeat(32));s.select(first.name);
  d.prompt.value="unrelated";d.license.value="unrelated terms";
  s.submitWait.release();await work;
  assert.equal(d.prompt.value,"unrelated");assert.equal(d.license.value,"unrelated terms");
  assert.equal(d.model.value,first.name);assert.equal(d.contextNotice.hidden,true);
  assert.deepEqual(s.store,{});assert.equal(s.actions().at(-1),"submit");
});
test("confirmed withdrawal survives a failed task-list refresh without stale result cards",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.refusal={body:chatRefused};s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
  const work=d.text.onclick();await s.awaited.gate.promise;
  s.blockRead=true;s.submitWait.release();await work;
  assert.deepEqual(s.store,{});assert.match(d.status.textContent,/暂未更新/);
  assert.match(d.replyStatus.textContent,/追问未登记/);
  d.historyQuery.oninput();assert.equal(d.tasks.children.length,0);
  assert.equal(s.shown(),"");assert.equal(d.prompt.value,"my next question");
  assert.ok(d.follow.disabled&&!d.text.disabled);
});
test("unbound withdrawal and generic failure do not turn into an unregistered chat receipt",async()=>{
  for(const refusal of [{status:400},{status:403},{status:409},{body:{registered:true}},
      {body:{project:"7".repeat(32)}},{body:{request:id}},{body:{other:"extra"}},
      {body:{reason:"something_else"}},{single:true}]){
    const s=await chatWithAnswer(),d=s.dom;
    s.refusal={...refusal,body:{...chatRefused,...refusal.body}};
    if(refusal.single)d.follow.checked=false;
    await d.text.onclick();
    assert.equal(s.store["studio.reply.personal"],s.uuid);
    assert.equal(s.store["studio.pending.personal."+s.uuid],"submit");
    assert.ok(d.text.disabled&&!d.checkReply.hidden);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.doesNotMatch(d.replyStatus.textContent,/未登记/);
  }
});
test("a lost follow-up registration keeps its real task and never sends it again",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.submitLost=true;await d.text.onclick();
  assert.equal(s.data.tasks[0].state,"queued");
  assert.equal(s.store["studio.reply.personal"],s.uuid);
  assert.equal(s.store["studio.pending.personal."+s.uuid],"submit");
  assert.ok(!d.checkReply.hidden&&d.text.disabled);
  await d.checkReply.onclick();
  assert.equal(s.actions().filter(a=>a==="submit").length,2);
  assert.equal(s.actions().filter(a=>a==="run").length,1);
});

test("a first answer accepted and closed elsewhere stays out of this tab's context",async()=>{
  const s=await page({available:[first]});
  s.change=t=>{t.state="accepted";s.data.projects[0].closed=1};
  await s.send();
  assert.equal(s.shown(),"");assert.ok(s.dom.follow.disabled);
  assert.match(s.dom.replyStatus.textContent,/查看成果/);
  assert.ok(!s.actions().includes("result"));
});
test("chat refresh removes withdrawn answer and preserves only the unsent question",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.data.tasks[0].state="cancelled";s.data.tasks[0].revoked=1;
  d.historyQuery.value="unrelated";
  await d.refresh.onclick();
  assert.equal(s.shown(),"");assert.ok(d.follow.disabled&&!d.follow.checked);
  assert.equal(d.prompt.value,"my next question");assert.deepEqual(s.store,{});
});
test("withdrawal on a different page blocks the next explicit follow-up even without refresh",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.data.tasks[0].revoked=1;
  await d.text.onclick();
  assert.equal(s.actions().filter(a=>a==="submit").length,1);
  assert.equal(s.shown(),"");assert.equal(d.prompt.value,"my next question");
  assert.match(d.status.textContent,/未提交/);
  assert.deepEqual(s.store,{});
});
test("follow-up retains four verified sources after acceptance and never sends receipt metadata as text",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  for(let n=1;n<6;n++){
    s.data.tasks[0].state="accepted";s.uuid=String(n).repeat(32);
    d.follow.checked=true;await s.send("question "+n);
    const req=s.calls.filter(a=>a.action==="submit").at(-1).args;
    const prompt=Buffer.from(req.data,"base64").toString();
    assert.equal(req.chat_receipts.length,Math.min(n,4));
    assert.deepEqual(req.chat_receipts.map(r=>r.task),s.data.tasks.slice(1,5).reverse().map(t=>t.id));
    assert.ok(!prompt.includes("input_hash")&&!prompt.includes("chat_receipts"));
    assert.equal(prompt.includes("original"),n<=4);
    assert.deepEqual(s.store,{});
  }
  s.data.tasks.at(-1).revoked=1;
  await d.refresh.onclick();assert.ok(!d.follow.disabled);
  s.data.tasks[2].hash="a".repeat(64);
  await d.refresh.onclick();assert.ok(d.follow.disabled);assert.equal(s.shown(),"");
});
test("unavailable catalog keeps the verified answer read-only and still tracks withdrawal",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  s.diagFailure=true;await d.refresh.onclick();
  assert.match(s.shown(),/合成回答/);assert.match(d.contextNotice.textContent,/仅供查看/);
  s.diagFailure=false;await d.reloadModels.onclick();
  assert.ok(d.follow.disabled&&!d.follow.checked);
  s.data.tasks[0].revoked=1;await d.refresh.onclick();
  assert.equal(s.shown(),"");assert.equal(d.prompt.value,"my next question");
});
for(const change of ["missing","duplicate","different model","project closed"]){
  test("chat clears the displayed context after "+change+" and keeps the draft",async()=>{
    const s=await chatWithAnswer(),d=s.dom;
    if(change==="missing")s.data.tasks.length=0;
    if(change==="duplicate")s.data.tasks.push({...s.data.tasks[0]});
    if(change==="different model"){
      const row=s.data.tasks[0];
      row.spec=JSON.stringify({...JSON.parse(row.spec),name:other.name});
    }
    if(change==="project closed")s.data.projects[0].closed=1;
    await d.refresh.onclick();
    assert.equal(s.shown(),"");assert.ok(d.follow.disabled&&!d.follow.checked);
    if(change!=="project closed")assert.equal(d.prompt.value,"my next question");
    assert.equal(s.actions().filter(a=>a==="submit").length,1);
  });
}
test("chat keeps an edited question local while preparing a standalone request",async()=>{
  for(const field of ["prompt","follow","source","license","memory"]){
    const s=await chatWithAnswer(),d=s.dom;
    d.follow.checked=false;
    const work=d.text.onclick();
    if(field==="follow")d.follow.checked=true;
    else d[field].value=field==="memory"?"24000":"revised";
    await work;
    assert.equal(s.actions().filter(a=>a==="submit").length,1,field);
    assert.match(d.status.textContent,/未提交/);
    assert.equal(d.prompt.value,field==="prompt"?"revised":"my next question");
    assert.deepEqual(s.store,{});
  }
});
test("a fresh send retires its own refusal, never an unrelated status or a task receipt",async()=>{
  for(const next of ["send","warning","switch"]){
    const s=await chatWithAnswer(),d=s.dom;
    const receipt=d.replyStatus.textContent;
    s.snapshotWait=deferred();s.awaited={action:"snapshot",gate:deferred()};
    const work=d.text.onclick();await s.awaited.gate.promise;
    d.license.value="updated terms";
    s.snapshotWait.release();await work;
    assert.match(d.status.textContent,/未提交/);
    assert.equal(d.replyStatus.textContent,receipt);
    if(next==="switch"){
      s.select("");assert.doesNotMatch(d.status.textContent,/未提交/);
      assert.equal(s.actions().filter(a=>a==="submit").length,1);
      continue;
    }
    if(next==="warning")d.status.textContent="separate warning";
    await d.text.onclick();
    assert.equal(d.status.textContent,next==="warning"?"separate warning":"");
    assert.match(d.replyStatus.textContent,/已核对回答/);
    assert.equal(s.actions().filter(a=>a==="submit").length,2);
  }
});
test("a draft edited back to the same words before registration needs another explicit send",async()=>{
  const s=await page({available:[first]}),d=s.dom;
  d.prompt.value="again";const work=d.text.onclick();
  d.prompt.value="";d.prompt.oninput();d.prompt.value="again";d.prompt.oninput();
  await work;
  assert.equal(s.actions().includes("submit"),false);assert.deepEqual(s.store,{});
  await d.text.onclick();assert.equal(s.actions().filter(x=>x==="run").length,1);
  assert.equal(d.prompt.value,"");assert.match(s.shown(),/合成回答/);
});
test("the original registration is held when the user changes its terms before acknowledgement",async()=>{
  for(const [mode,kind] of [["chat","text"],["lab","text"],["lab","embedding"]]){
    const s=await page({mode,available:[first]}),d=s.dom;
    s.submitWait=deferred();s.awaited={action:"submit",gate:deferred()};
    d.prompt.value="preserve";
    const work=d[kind].onclick();await s.awaited.gate.promise;
    d.memory.value="24000";d.license.value="new terms";
    s.submitWait.release();await work;
    assert.equal(s.data.tasks.length,1);
    assert.equal(s.data.tasks[0].state,"queued");
    assert.match(d.replyStatus.textContent,/已登记.*未请求执行/);
    assert.equal(d.checkReply.hidden,false);
    await d.checkReply.onclick();
    assert.equal(s.actions().includes("run"),false);
    assert.equal(s.actions().filter(a=>a==="submit").length,1);
    assert.equal(d.memory.value,"24000");assert.equal(d.license.value,"new terms");
    assert.ok(!JSON.stringify(s.store).includes("preserve"));
  }
});
test("a retyped identical draft survives a late answer and cannot inherit a changed thread",async()=>{
  for(const follow of [false,true]){
    const s=await chatWithAnswer(),d=s.dom;
    d.follow.checked=follow;
    s.waitReply=deferred();s.awaited={action:"result",gate:deferred()};
    const work=d.text.onclick();await s.awaited.gate.promise;
    d.prompt.value="";d.prompt.oninput?.();
    d.prompt.value="my next question";d.prompt.oninput?.();
    d.follow.checked=true;
    s.waitReply.release();await work;
    assert.equal(d.prompt.value,"my next question");
    assert.match(s.shown(),/合成回答/);
    assert.ok(!d.follow.checked&&!d.follow.disabled);
    assert.match(d.replyStatus.textContent,/草稿/);
    assert.deepEqual(s.store,{});
    s.uuid="4".repeat(32);await d.text.onclick();
    const sent=s.calls.filter(c=>c.action==="submit").at(-1).args;
    assert.equal(sent.chat_receipts,undefined);
    assert.equal(Buffer.from(sent.data,"base64").toString(),"my next question");
    assert.equal(d.prompt.value,"");
  }
});
test("late answer hint belongs only to the active conversation and unsubmitted draft",async()=>{
  for(const action of ["switch","renew","revoke","forget","outage","choose","clear"]){
    const s=await page({available:[first,other]}),d=s.dom;
    s.waitReply=deferred();s.awaited={action:"result",gate:deferred()};
    const work=s.send();await s.awaited.gate.promise;
    d.prompt.value="next draft";d.prompt.oninput();
    s.waitReply.release();await work;
    assert.match(d.contextNotice.textContent,/重新勾选追问/);
    assert.equal(d.contextNotice.hidden,false);
    assert.doesNotMatch(d.replyStatus.textContent,/勾选追问/);
    if(action==="switch")s.select(other.name);
    if(action==="renew"){s.available=[{...first,approval_version:"2".repeat(64)}];await d.reloadModels.onclick()}
    if(action==="revoke"){s.data.tasks[0].revoked=1;await d.refresh.onclick()}
    if(action==="forget")d.forget.onclick();
    if(action==="outage"){s.diagFailure=true;await d.reloadModels.onclick()}
    if(action==="choose"){d.follow.checked=true;d.follow.onchange()}
    if(action==="clear"){d.prompt.value="";d.prompt.oninput()}
    assert.doesNotMatch(d.contextNotice.textContent,/勾选追问/,action);
    if(action==="outage")assert.match(d.contextNotice.textContent,/目录未核实/);
    assert.ok(d.replyStatus.textContent.includes(id),action);
    assert.equal(d.prompt.value,action==="clear"?"":"next draft",action);
    assert.deepEqual(s.actions().filter(a=>a==="submit"||a==="run"),["submit","run"]);
  }
});
test("an unchanged follow-up retains continuity while a cleared draft stays empty",async()=>{
  const s=await chatWithAnswer(),d=s.dom;
  await d.text.onclick();
  assert.equal(d.prompt.value,"");assert.ok(d.follow.checked&&!d.follow.disabled);
  s.uuid="6".repeat(32);s.waitReply=deferred();s.awaited={action:"result",gate:deferred()};
  const work=s.send("clear me");await s.awaited.gate.promise;
  d.prompt.value="";d.prompt.oninput();s.waitReply.release();await work;
  assert.equal(d.prompt.value,"");assert.equal(d.follow.checked,false);
  assert.doesNotMatch(d.replyStatus.textContent,/已保留新草稿/);
});
test("a held follow-up clears its own context only, even after a round trip to another selection",async()=>{
  for(const change of ["same","project","model","return","forget"]){
    const s=await chatWithAnswer(),d=s.dom;
    s.available=[first,other];
    const next="3".repeat(32);
    s.data.projects.push({id:next,title:"different",closed:0});
    s.device=device(512);await d.refresh.onclick();
    await d.text.onclick();
    const row=s.data.tasks[0];
    assert.equal(row.state,"queued");row.run_hold="context_changed";
    s.snapshotWait=deferred();s.awaited={action:"snapshot",gate:deferred()};
    const work=d.checkReply.onclick();await s.awaited.gate.promise;
    if(change==="project"){s.project(next);s.select(first.name)}
    if(change==="model"||change==="return")s.select(other.name);
    if(change==="return")s.select(first.name);
    if(change==="forget")d.forget.onclick();
    d.prompt.value="current draft";d.license.value="current terms";
    s.snapshotWait.release();await work;
    assert.equal(d.contextNotice.hidden,change!=="same",change);
    assert.equal(s.shown(),"");assert.equal(d.prompt.value,"current draft");
    assert.equal(d.license.value,"current terms");assert.match(d.replyStatus.textContent,/原回答/);
    assert.ok(d.follow.disabled&&!d.follow.checked);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.deepEqual(s.store,{});
  }
});
for(const change of ["model","question","forget","unavailable","source","license","memory","follow"]){
  test("fresh receipt check stops the follow-up after "+change,async()=>{
    const s=await chatWithAnswer(),d=s.dom;
    s.awaited={action:"snapshot",gate:deferred()};s.snapshotWait=deferred();
    if(change==="unavailable")s.blockRead=true;
    const attempt=d.text.onclick();await s.awaited.gate.promise;
    if(change==="model"){s.select("");s.select(first.name)}
    if(change==="question")d.prompt.value="changed";
    if(change==="source"||change==="license")d[change].value="edited";
    if(change==="memory")d.memory.value="24000";
    if(change==="follow")d.follow.checked=false;
    if(change==="forget")d.forget.onclick();
    s.snapshotWait.release();await attempt;
    assert.equal(s.actions().filter(a=>a==="submit").length,1);
    assert.match(d.status.textContent,/未提交/);assert.deepEqual(s.store,{});
  });
}
for(const change of ["role","version","missing","correct"]){
  test("managed personal import compares its receipt before adopting the answer: "+change,async()=>{
    const ver="4".repeat(64);
    const s=await page({available:[{...first,import_checked:true,approval_version:ver}]});
    s.change=t=>{
      const spec=JSON.parse(t.spec);
      spec.model.import_receipt={synthetic:true};
      if(change!=="missing")spec.model.import_grant={role:change==="role"?"test":"personal",version:change==="version"?"7".repeat(64):ver};
      t.spec=JSON.stringify(spec);
    };
    await s.send();
    assert.equal(s.actions().includes("result"),change==="correct");
    assert.equal(s.dom.follow.disabled,change!=="correct");
    if(change==="correct"){
      s.available=[{...first,import_checked:true,approval_version:"9".repeat(64)}];
      await s.dom.reloadModels.onclick();
      assert.equal(s.shown(),"");assert.equal(s.dom.model.value,"");
    }else assert.equal(s.shown(),"");
  });
}
const queuedApproval={...first,approval_version:"4".repeat(64)};
function staleGrantRow(imported=false){
  const task="e".repeat(32),model={name:first.name,digest:pin};
  const version=queuedApproval.approval_version;
  const spec={request:task,project,kind:"text",model,name:first.name,pin,input_hash:sha("old")};
  if(imported)Object.assign(model,{import_receipt:{synthetic:true},import_grant:{role:"personal",version}});
  else spec.model_grant="5".repeat(32);
  return {id:task,project,state:"queued",revoked:0,run_hold:"grant_changed",approval_version:version,spec:JSON.stringify(spec)};
}
test("an untracked grant change in a hidden queue stops the follow-up before submit",async()=>{
  const s=await page({available:[queuedApproval]}),d=s.dom;
  await s.send("previous answer");
  s.data.tasks.push(staleGrantRow());
  d.historyQuery.value="unrelated";
  s.uuid="7".repeat(32);d.follow.checked=true;
  const count=s.calls.length;
  await s.send("draft kept");
  assert.deepEqual(s.actions().slice(count),["snapshot"]);
  assert.equal(d.prompt.value,"draft kept");
  assert.ok(d.text.disabled&&d.follow.disabled&&!d.follow.checked);
  assert.equal(d.model.value,"");assert.equal(s.shown(),"");
  assert.match(d.modelNote.textContent,/许可/);
  s.available=[{...queuedApproval,approval_version:"7".repeat(64)}];
  await d.refresh.onclick();
  assert.equal(d.model.value,"");
  s.select(first.name);
  await d.refresh.onclick();
  assert.equal(d.model.value,first.name);assert.equal(d.prompt.value,"draft kept");
  assert.ok(!d.text.disabled);assert.deepEqual(s.store,{});
});
for(const mode of ["chat","lab"]){
  test(mode+" versioned personal models need a valid view before selecting or sending",async()=>{
    for(const metadata of [{import_checked:true},{studio_origin:"verified"}]){
      const s=await page({mode,available:[{...queuedApproval,...metadata}]}),d=s.dom;
      const draft=d.prompt.value="unchanged";
      for(const stamp of [undefined,null,"bad",["1".repeat(64)]]){
        s.available=[{...first,...metadata,approval_version:stamp}];
        await d.reloadModels.onclick();
        assert.equal(d.model.value,"");assert.ok(d.text.disabled);
        assert.match(d.modelNote.textContent,/许可/);
        assert.ok(!s.actions().includes("submit"));
      }
      s.available=[{...queuedApproval,...metadata}];await d.reloadModels.onclick();
      assert.equal(d.prompt.value,draft);assert.equal(d.model.value,"");
      s.select(first.name);assert.ok(!d.text.disabled);
    }
  });
  test(mode+" old imported queue cannot retire mismatched or ambiguous model choices",async()=>{
    const original={...queuedApproval,import_checked:true};
    const s=await page({mode,available:[original]}),d=s.dom;
    for(const change of [
      (r,v)=>v.pin=other.digest,(r,v)=>v.request=id,(r,v)=>v.project=id,
      (r,v)=>v.model.import_grant.role="test",(r,v)=>v.model.import_grant.version="8".repeat(64),
      (r,v)=>v.model.name="other",(r,v)=>v.kind="image",r=>r.run_hold="unconfirmed",
      r=>r.revoked=1,r=>r.state="failed",r=>r.approval_version="3".repeat(64),
      r=>s.data.tasks.push({...r})
    ]){
      const row=staleGrantRow(true),spec=JSON.parse(row.spec);
      s.data.tasks=[row];change(row,spec);row.spec=JSON.stringify(spec);
      await d.refresh.onclick();
      assert.equal(d.model.value,first.name);assert.ok(!d.text.disabled);
    }
    s.data.tasks=[staleGrantRow(true)];
    await d.refresh.onclick();
    assert.ok(d.text.disabled);assert.equal(d.model.value,"");
    assert.ok(!s.actions().includes("submit"));
  });
}
test("version checks leave old unversioned pins and test imports available",async()=>{
  for(const [role,model] of [["personal",first],["test",{...first,import_checked:true}]]){
    const s=await page({role,available:[model]});
    s.data.tasks.push(staleGrantRow(true));await s.dom.refresh.onclick();
    assert.equal(s.dom.model.value,first.name);assert.ok(!s.dom.text.disabled);
  }
});
async function expiredQuestion({mode="chat",role="personal",before,follow=false,refresh=false}={}){
  const s=await page({mode,role,available:[queuedApproval],reading:device(follow?18000:512)});
  const d=s.dom;
  s.data.projects[0].closed=0;
  if(follow){
    await s.send("此前的问题");
    d.follow.checked=true;
    s.uuid="8".repeat(32);
    s.device=device(512);await d.refresh.onclick();
  }
  if(mode==="chat")d.prompt.value="要找回的这一问";
  await d.text.onclick();
  const t=s.data.tasks[0];
  assert.equal(t.state,"queued");
  t.run_hold="grant_changed";
  t.approval_version=queuedApproval.approval_version;
  d.prompt.value="另一份草稿";
  before?.(s,t);
  await (refresh?d.refresh:d.checkReply).onclick();
  return s;
}
test("confirmed grant loss clears the old conversation even if the catalog read fails",async()=>{
  const s=await expiredQuestion({follow:true,refresh:true,before:s=>{s.diagFailure=true}});
  const d=s.dom;
  assert.equal(s.shown(),"");
  assert.ok(d.follow.disabled&&!d.follow.checked&&d.text.disabled);
  assert.equal(d.questionRecovery.hidden,false);
  d.recoverQuestion.onclick();
  assert.equal(d.questionPreview.textContent,"要找回的这一问");
  assert.equal(d.prompt.value,"另一份草稿");
  assert.equal(s.actions().filter(a=>a==="submit").length,2);
});
test("expired private question stays local, protects edits and requires a new explicit model choice",async()=>{
  const s=await expiredQuestion({follow:true}),d=s.dom;
  assert.match(Buffer.from(s.calls.filter(c=>c.action==="submit").at(-1).args.data,"base64").toString(),/此前的问题/);
  assert.equal(d.questionRecovery.hidden,false);
  assert.equal(d.model.value,"");
  assert.ok(d.text.disabled);
  assert.equal(s.shown(),"");
  assert.equal(d.questionPreview.textContent,"");
  assert.deepEqual(s.store,{});
  const initial=s.actions();
  d.recoverQuestion.onclick();
  assert.equal(d.prompt.value,"另一份草稿");
  assert.equal(d.questionPreview.textContent,"要找回的这一问");
  assert.equal(d.questionConflict.hidden,false);
  d.prompt.value="";
  d.recoverQuestion.onclick();
  assert.equal(d.prompt.value,"要找回的这一问");
  assert.ok(d.questionRecovery.hidden&&d.follow.disabled&&!d.follow.checked);
  assert.equal(d.questionPreview.textContent,"");
  assert.deepEqual(registration(s),["","",""]);
  assert.deepEqual(s.actions(),initial);
  assert.deepEqual(s.store,{});
  d.prompt.value="修改后的草稿";d.recoverQuestion.onclick();
  assert.equal(d.prompt.value,"修改后的草稿");
  await d.reloadModels.onclick();
  assert.equal(d.model.children.length,1);
  s.available=[{...queuedApproval,approval_version:"5".repeat(64)}];
  await d.reloadModels.onclick();
  assert.equal(d.model.value,"");
  assert.ok(d.text.disabled);
  s.select(first.name);
  assert.ok(!d.text.disabled);
  assert.equal(s.actions().filter(a=>a==="submit").length,2);
});
test("question recovery rejects incomplete, mismatched, out-of-scope and ID-only receipts",async()=>{
  for(const before of [
    (s,t)=>{delete t.approval_version},
    (s,t)=>{t.approval_version="9".repeat(64)},
    (s,t)=>{t.revoked=1},
    (s,t)=>{t.run_hold="original_role"},
    (s,t)=>{t.run_hold="unconfirmed"},
    (s,t)=>{s.data.tasks.push({...t})},
    (s,t)=>{t.spec=JSON.stringify({...JSON.parse(t.spec),input_hash:"e".repeat(64)})},
    s=>{s.data.projects[0].closed=1},
    s=>{s.project("d".repeat(32));s.project(project)},
    s=>{s.dom.forget.onclick()}
  ]){
    const s=await expiredQuestion({before});
    assert.ok(s.dom.questionRecovery.hidden);
    s.dom.recoverQuestion.onclick();
    assert.equal(s.dom.questionPreview.textContent,"");
  }
  for(const opts of [{role:"test"},{role:"other"},{mode:"lab"}]){
    const s=await expiredQuestion(opts);
    assert.ok(s.dom.questionRecovery.hidden);
  }
  const s=await expiredQuestion();
  const reopened=await page({snap:s.data,store:{"studio.reply.personal":id},available:[queuedApproval]});
  assert.ok(reopened.dom.questionRecovery.hidden);
  assert.equal(reopened.dom.prompt.value,"");
  assert.deepEqual(reopened.actions(),["snapshot","diagnostics"]);
});
test("losing the original scope destroys both the offer and any read-only preview",async()=>{
  for(const leave of [
    s=>s.dom.dismissQuestion.onclick(),
    s=>s.project("d".repeat(32)),
    s=>s.events.pagehide({}),
    s=>{s.blockRead=true;return s.dom.refresh.onclick()},
    s=>{s.data.tasks[0].revoked=1;return s.dom.refresh.onclick()},
    s=>{s.data.tasks=[];return s.dom.refresh.onclick()},
    s=>{s.data.projects[0].closed=1;return s.dom.refresh.onclick()}
  ]){
    const s=await expiredQuestion(),d=s.dom;
    d.recoverQuestion.onclick();
    assert.equal(d.questionPreview.textContent,"要找回的这一问");
    await leave(s);
    assert.ok(d.questionRecovery.hidden);
    assert.equal(d.questionPreview.textContent,"");
    d.prompt.value="";
    d.recoverQuestion.onclick();
    assert.equal(d.prompt.value,"");
    assert.ok(!s.actions().some(a=>["run","draft","result"].includes(a)));
    assert.deepEqual(s.store,{});
  }
});
test("a new submission or an in-flight refresh cannot revive an old question",async()=>{
  const s=await expiredQuestion(),d=s.dom;
  s.available=[{...queuedApproval,approval_version:"7".repeat(64)}];
  s.snapshotWait=deferred();
  const refreshing=d.refresh.onclick();
  d.recoverQuestion.onclick();
  assert.equal(d.questionPreview.textContent,"");
  s.snapshotWait.release();await refreshing;
  assert.equal(d.questionRecovery.hidden,false);
  s.select(first.name);s.uuid="7".repeat(32);
  await d.text.onclick();
  assert.equal(s.data.tasks.length,2);
  assert.ok(d.questionRecovery.hidden);
  assert.equal(d.prompt.value,"另一份草稿");
  assert.equal(s.actions().filter(a=>a==="run").length,0);
});
test("personal task list checks queued unload without applying generation gates",async()=>{
  const {row}=unloadTask(), stamp="d".repeat(64);
  const task={...row,state:"queued",spec:JSON.stringify(row.spec),approval_version:stamp};
  const snap={projects:[{id:project,title:"synthetic"}],events:[],tasks:[task]};
  const held={...first,file_hold:true,studio_origin:"unverified",release_version:stamp};
  const s=await page({mode:"control",snap,available:[held]});
  const live={[first.name]:{digest:pin,bytes:0},other:{digest:other.digest,bytes:2}};
  for(const [available,loaded] of [[[held],null],[[held],{}],[[held],{alias:{digest:pin}}],
    [[held],{[first.name]:{digest:other.digest}}],[[held,held],live],
    [[{...held,release_version:"e".repeat(64)}],live],[[{...held,digest:other.digest}],live]]){
    s.available=available;s.device=device(0,loaded);
    await s.dom.refresh.onclick();
    const card=queuedCard(s);
    assert.ok(card.run.hidden);
    await card.run.onclick();
    assert.equal(s.actions().includes("run"),false);
  }
  s.available=[held];s.device=device(null,live);
  await s.dom.refresh.onclick();
  assert.ok(!queuedCard(s).run.hidden);
  await queuedCard(s).run.onclick();
  assert.deepEqual(s.calls.filter(a=>a.action==="run").map(a=>a.args),[{ident:id}]);
});
function queuedCard(s){
  const children=s.dom.tasks.children[0].children;
  return {run:children.find(c=>c.textContent==="执行"),hint:children.find(c=>c.tag==="small")?.textContent};
}
function inventory(count,extra={}){
  return {...device(18000),engine:{state:"ready",available:count,approved:count,...extra}};
}
for(const [mode,kind] of [["chat","text"],["lab","embedding"],["control","load"]]){
  test(mode+" reads the original queue threshold and refuses an unverified run",async()=>{
    const spec={project,request:id,kind,pin,name:first.name,model:first,minimum:4096};
    const task={id,project,state:"queued",revoked:0,spec:JSON.stringify(spec)};
    const snap={projects:[{id:project,title:"synthetic",closed:0}],events:[],tasks:[task]};
    const s=await page({mode,snap,available:[first],reading:device(6144)});
    const card=()=>s.dom.tasks.children[0].children.map(n=>n.textContent).join("");
    s.dom.memory.value="8000";
    await s.dom.refresh.onclick();
    assert.match(card(),/原单最低空闲显存 4096 MiB/);
    assert.doesNotMatch(card(),/8000|fixture terms/);
    assert.equal(queuedCard(s).run.hidden,false);
    s.device=device(null);
    await s.dom.refresh.onclick();
    assert.ok(queuedCard(s).run.hidden);
    await queuedCard(s).run.onclick();
    s.device=device(6144);
    for(const minimum of [0,null,"4096",false,undefined,2**53]){
      task.spec=JSON.stringify({...spec,minimum});
      await s.dom.refresh.onclick();
      assert.match(card(),/原单最低空闲显存未核实/);
      assert.ok(queuedCard(s).run.hidden);
      await queuedCard(s).run.onclick();
    }
    assert.ok(!s.actions().some(a=>["submit","run"].includes(a)));
  });
}
for(const mode of ["chat","lab"]){
  test(mode+" shows the owner path only for a confirmed sparse directory, without sending or selecting",async()=>{
    const s=await page({mode,available:[],reading:inventory(0)}),d=s.dom;
    assert.equal(d.choiceGuide.hidden,false);
    assert.match(d.choiceGuide.textContent,/Ollama 是运行引擎.*本机工作台.*模型管理 → 安装与管理许可/);
    assert.doesNotMatch(d.engineState.textContent,/导入/);
    assert.equal(d.choiceGuide.childElementCount,0);
    if(mode==="chat")d.prompt.value="合成草稿";
    const draft=d.prompt.value;
    s.available=[first];s.device=inventory(1);
    s.events.blur();s.events.focus();await flush();
    assert.equal(d.choiceGuide.hidden,false);
    if(mode==="chat")assert.equal(d.model.value,"");
    s.select(first.name);
    s.available=[first,other];s.device=inventory(2);
    await d.reloadModels.onclick();
    assert.equal(d.choiceGuide.hidden,true);
    assert.equal(d.choiceGuide.textContent,"");
    assert.equal(d.model.value,first.name);
    assert.equal(d.prompt.value,draft);
    assert.deepEqual(s.actions(),["snapshot","diagnostics","diagnostics","diagnostics"]);
    assert.deepEqual(s.store,{});
  });
  test(mode+" no install advice on uncertain, filtered, stale or busy reads, or after leaving",async()=>{
    for(const opts of [{role:"test"},{role:"unrecognized"},{reading:inventory(1,{approved:0})},
      {reading:inventory(0,{unconfirmed:1})},{reading:inventory(0,{catalog_incomplete:true})},
      {reading:inventory(0,{state:"port_busy"})},{reading:inventory(0,{available:null})},
      {reading:device(8192)},{available:[{...first,file_hold:true}],reading:inventory(1)},
      {available:[{...first,studio_origin:"unverified"}],reading:inventory(1)},
      {available:[first,first],reading:inventory(1)},
      {snap:{projects:[],tasks:[],events:[],install_hold:"model_install_pending"}}]){
      const s=await page({mode,available:[],reading:inventory(0),...opts});
      assert.equal(s.dom.choiceGuide.hidden,true);
      assert.equal(s.dom.choiceGuide.textContent,"");
      if(opts.reading?.engine?.available===1&&opts.reading.engine.approved===0)
        assert.match(s.dom.modelNote.textContent,/私人模型许可.*勿重复下载/);
    }
    const s=await page({mode,available:[first],reading:inventory(1)}),d=s.dom;
    const gate=s.diagnosticWait=deferred();
    const refresh=d.reloadModels.onclick();
    assert.equal(d.choiceGuide.hidden,true);
    s.diagFailure=true;gate.release();await refresh;
    assert.equal(d.choiceGuide.hidden,true);
    s.diagFailure=false;await d.reloadModels.onclick();
    assert.equal(d.choiceGuide.hidden,false);
    s.events.pagehide();
    assert.equal(d.choiceGuide.hidden,true);
    assert.equal(d.choiceGuide.textContent,"");
  });
}
function checkMemoryReview(box,visible){
  assert.equal(box.hidden,!visible);
  assert.equal(box.childElementCount,visible?2:0);
  if(!visible)return;
  const [link,hint]=box.children;
  assert.deepEqual([link.tag,link.href,link.target,link.rel,link.onclick],
    ["a","/","_blank","noopener noreferrer",undefined]);
  assert.match(link.textContent,/新标签页/);
  assert.match(hint.textContent,/模型管理.*不会自动卸载或发送/);
}
for(const mode of ["chat","lab"]){
  test(mode+" verified pressure offers a separate private desk without transferring the draft",async()=>{
    for(const reading of [device(1024),device(8192,{second:{digest:other.digest}})]){
      const s=await page({mode,available:[first],reading}),d=s.dom;
      d.prompt.value="合成草稿";
      checkMemoryReview(d.memoryReview,true);
      for(const [next,visible] of [[device(512,null),false],[device(8192),false],[device(1024),true]]){
        s.events.blur();s.device=next;s.events.focus();await flush();
        checkMemoryReview(d.memoryReview,visible);
        assert.equal(d.prompt.value,"合成草稿");
      }
      assert.ok(s.actions().every(a=>["snapshot","diagnostics"].includes(a)));
      assert.deepEqual(s.store,{});
    }
  });
  test(mode+" desk review withheld for test accounts, missing readings, installs and busy devices",async()=>{
    const reading=device(512);
    for(const opts of [{role:"test"},{role:"unknown"},{reading:device(512,null)},
      {snap:{projects:[{id:project,title:"synthetic",closed:0}],tasks:[],events:[],install_hold:"model_install_pending"}},
      {snap:{projects:[{id:project,title:"synthetic",closed:0}],
        tasks:[{id,project,revoked:0,spec:JSON.stringify({kind:"text",request:id,project}),state:"running"}],events:[]}}]){
      const s=await page({mode,available:[first],reading,...opts});
      checkMemoryReview(s.dom.memoryReview,false);
    }
  });
}
for(const [mode,kind] of [["chat","text"],["lab","embedding"],["lab","text"]]){
  test(mode+" "+kind+" queued work keeps its own memory review until verified independently",async()=>{
    const s=await page({mode,available:[first],reading:device(512)}),d=s.dom;
    const review=()=>d.tasks.children[0].children.find(e=>e.className==="row memoryReview");
    if(mode==="chat")d.prompt.value="合成问题";
    await d[kind].onclick();
    checkMemoryReview(review(),true);
    d.memory.value="500";d.memory.oninput();
    checkMemoryReview(d.memoryReview,false);
    checkMemoryReview(review(),true);
    s.events.blur();s.device=device(8192);s.events.focus();await flush();
    checkMemoryReview(review(),false);
    assert.equal(queuedCard(s).run.hidden,false);
    assert.deepEqual(s.actions().filter(a=>a==="submit"||a==="run"),["submit"]);
  });
  test(mode+" "+kind+" window return with missing readings cannot turn a low-memory hold into a run",async()=>{
    for(const incomplete of [device(8192,null),device(null),device("8192"),device(8192,{unknown:{}}),{}]){
      const s=await page({mode,available:[first],reading:device(512)}),d=s.dom;
      assert.match(d[kind].textContent,/仅排队/);
      s.events.blur();s.device=incomplete;s.events.focus();await flush();
      assert.match(d[kind].textContent,/仅排队/);
      if(mode==="chat")d.prompt.value="synthetic unsent question";
      await d[kind].onclick();
      assert.ok(queuedCard(s).run.hidden);
      assert.deepEqual(s.actions().slice(-2),["submit","snapshot"]);
      s.device=device(8192);await d.refresh.onclick();
      assert.ok(!queuedCard(s).run.hidden);
      assert.equal(s.actions().includes("run"),false);
      await queuedCard(s).run.onclick();
      assert.deepEqual(s.actions().filter(a=>a==="run"||a==="submit"),["submit","run"]);
      assert.deepEqual(s.calls.find(c=>c.action==="run").args,{ident:id});
    }
  });
  test(mode+" "+kind+" low memory queues only, retains original limit and resumes by id",async()=>{
    const s=await page({mode,available:[first]});
    const d=s.dom;
    s.device=device(1024);
    await d.refresh.onclick();
    assert.match(d.resourceNote.textContent,/1024 MiB.*低于 4096/);
    assert.match(d[kind].textContent,/仅排队/);
    if(mode==="chat")d.prompt.value="合成问题";
    await d[kind].onclick();
    assert.match(d.replyStatus.textContent,/排队.*未请求执行/);
    assert.deepEqual(s.actions().slice(-2),["submit","snapshot"]);
    assert.ok(queuedCard(s).run.hidden);
    d.memory.value="500";d.memory.oninput();
    assert.doesNotMatch(d.resourceNote.textContent,/低于/);
    assert.match(queuedCard(s).hint,/低于 4096/);
    await queuedCard(s).run.onclick();
    assert.ok(!s.actions().includes("run"));
    s.device=device(4096);
    await d.refresh.onclick();
    assert.ok(!queuedCard(s).run.hidden);
    assert.ok(!s.actions().includes("run"));
    await queuedCard(s).run.onclick();
    assert.deepEqual(s.actions().filter(a=>a==="submit"||a==="run"),["submit","run"]);
    assert.deepEqual(s.calls.find(a=>a.action==="run").args,{ident:id});
    assert.equal(s.calls.find(a=>a.action==="submit").args.minimum,4096);
    if(mode==="chat"){
      await d.checkReply.onclick();
      assert.match(s.shown(),/合成回答/);
    }else assert.match(d.replyStatus.textContent,/查看成果/);
  });
}
for(const [mode,kind] of [["chat","text"],["lab","embedding"]]){
  test(mode+" keeps a filtered GPU hold across search and waits for fresh device evidence",async()=>{
    const tasks=archiveRows(55);
    const block={id:"1".repeat(32),project:"c".repeat(32),state:"unknown",revoked:1,
      spec:JSON.stringify({kind:"unload",lane:"gpu",name:"elsewhere"})};
    tasks.push(block);
    const snap={projects:[{id:project,title:"synthetic"}],events:[],tasks};
    const s=await page({mode,available:[first],reading:device(18000),snap});
    const d=s.dom;
    searchHistory(s,id);
    assert.match(d[kind].textContent,/仅排队/);
    assert.match(d.resourceNote.textContent,/尚未确认停止/);
    assert.doesNotMatch(d.resourceNote.textContent,/elsewhere|111111/);
    if(mode==="chat")d.prompt.value="合成问题";
    await d[kind].onclick();
    assert.ok(queuedCard(s).run.hidden);
    await queuedCard(s).run.onclick();
    assert.ok(!s.actions().includes("run"));
    block.state="abandoned";
    await d.checkReply.onclick();
    assert.match(d.resourceNote.textContent,/重新核对设备/);
    assert.ok(queuedCard(s).run.hidden);
    await d.refresh.onclick();
    assert.ok(!queuedCard(s).run.hidden);
    assert.ok(!s.actions().includes("run"));
    await queuedCard(s).run.onclick();
    assert.deepEqual(s.actions().filter(a=>a==="submit"||a==="run"),["submit","run"]);
    assert.deepEqual(s.calls.find(a=>a.action==="run").args,{ident:id});
  });
}
for(const mode of ["chat","lab","control"]){
  test(mode+" a partial read can reveal an install but cannot clear it",async()=>{
    const reading={...device(22000),engine:{state:"stopped",can_start:true,available:0,approved:0}};
    const s=await page({mode,available:[first],reading}),d=s.dom;
    const control=mode==="control",reload=control?d.setupRefresh:d.reloadModels;
    const source=control?(s.setup={stage:"idle",supported:true}):s.device;
    if(!control)d.prompt.value="unsent";
    source.install_hold="model_install_pending";
    await reload.onclick();
    assert.ok(d.engineStart.hidden&&d.setupStart.hidden);
    assert.match(d.engineState.textContent,/私人模型许可/);
    if(!control){
      assert.match(d.resourceNote.textContent,/下载中或结果待核实/);
      assert.match(d.text.textContent,/仅排队/);
      assert.equal(d.prompt.value,"unsent");
    }else assert.match(d.setupStatus.textContent,/勿重复安装/);
    delete source.install_hold;
    await reload.onclick();
    assert.ok(d.engineStart.hidden&&d.setupStart.hidden);
    await d.setupStart.onclick();await d.engineStart.onclick();
    await d.refresh.onclick();
    assert.equal(d.engineStart.hidden,false);
    assert.ok(!s.actions().some(a=>["submit","run","engineSetupStart","engineStart"].includes(a)));
  });
  test(mode+" shows an interrupted install even with an idle device and never starts an engine",async()=>{
    const snap={projects:[{id:project,title:"synthetic"}],tasks:[],events:[],install_hold:"model_install_pending"};
    const reading={...device(22000),engine:{state:"stopped",can_start:true,available:0,approved:0}};
    const s=await page({mode,available:[first],snap,reading}),d=s.dom;
    assert.ok(d.engineStart.hidden&&d.setupStart.hidden);
    assert.match(d.engineState.textContent,/私人模型许可/);
    await d.engineStart.onclick();
    await d.setupStart.onclick();
    if(mode!=="control"){
      assert.match(d.resourceNote.textContent,/下载中或结果待核实/);
      const kind=mode==="lab"?"embedding":"text";
      assert.match(d[kind].textContent,/仅排队/);
      if(mode==="chat")d.prompt.value="synthetic";
      await d[kind].onclick();
      assert.ok(queuedCard(s).run.hidden);
      snap.install_hold="state_unavailable";
      await d.refresh.onclick();
      assert.match(queuedCard(s).hint,/无法核实模型安装记录/);
      assert.ok(queuedCard(s).run.hidden);
    }
    delete snap.install_hold;
    await d.refresh.onclick();
    assert.equal(d.engineStart.hidden,false);
    if(mode!=="control")assert.ok(!queuedCard(s).run.hidden);
    assert.deepEqual(s.actions().filter(a=>["run","engineStart","engineSetupStart"].includes(a)),[]);
  });
}
test("warm text queue still needs a memory readout after the model disappears",async()=>{
  const s=await page({available:[first]});
  s.device=device(512,{[first.name]:{digest:first.digest,bytes:1024}});
  await s.dom.refresh.onclick();
  await s.send();
  assert.match(queuedCard(s).hint,/仍占用显存/);
  for(const reading of [device(null),device(8192,null),device(4095),device(4096,{bad:{}})]){
    s.device=reading;
    await s.dom.refresh.onclick();
    const {run}=queuedCard(s);
    assert.ok(run.hidden);
    run.hidden=false;
    await run.onclick();
    assert.ok(!s.actions().includes("run"));
  }
  s.device=device(4096);
  await s.dom.refresh.onclick();
  assert.ok(!queuedCard(s).run.hidden);
  assert.deepEqual(s.actions().filter(a=>["submit","run"].includes(a)),["submit"]);
});
test("other residency holds only the conflicting version, without printing the other name",async()=>{
  const s=await page({available:[first,other]});
  const d=s.dom;
  s.device=device(12000,{[other.name]:{digest:other.digest}});
  await d.refresh.onclick();s.select(first.name);
  assert.match(d.resourceNote.textContent,/不同版本驻留/);
  assert.ok(!d.resourceNote.textContent.includes(other.name));
  assert.equal(d.resources.textContent,"");
  await s.send();
  s.select(other.name);
  assert.doesNotMatch(d.text.textContent,/仅排队/);
  assert.ok(queuedCard(s).run.hidden);
  s.device=device(12000,{[first.name]:{digest:"e".repeat(64)}});
  await d.refresh.onclick();
  assert.ok(queuedCard(s).run.hidden);
  s.device=device(12000,{[first.name]:{digest:first.digest}});
  await d.refresh.onclick();
  assert.ok(!queuedCard(s).run.hidden);
  assert.match(d.text.textContent,/仅排队/);
  assert.ok(!s.actions().includes("run"));
});
test("failed or malformed diagnostics remove earlier memory evidence without authorizing a new run",async()=>{
  const s=await page({available:[first]}),d=s.dom;
  s.device=device(8192);
  await d.refresh.onclick();
  assert.match(d.resourceNote.textContent,/8192 MiB.*可见范围未见驻留/);
  s.device=device("8192",{unknown:{digest:"bad"}});
  await d.refresh.onclick();
  assert.match(d.resourceNote.textContent,/显存未核实.*驻留状态未知/);
  s.diagFailure=true;await d.refresh.onclick();
  assert.equal(d.resourceNote.textContent,"");
  assert.equal(d.text.disabled,true);
  assert.ok(!s.actions().some(x=>["submit","run"].includes(x)));
});
for(const mode of ["chat","lab","control"]){
  test(mode+" scoped conflict cannot reuse a previous reading, even after dismissal or list redraw",async()=>{
    const seed=await page({available:[first]});
    seed.device=device(1024);await seed.dom.refresh.onclick();await seed.send();
    const s=await page({mode,available:[first],snap:seed.data});
    s.device=device(18000);await s.dom.refresh.onclick();
    s.state="queued";s.runStatus=409;
    await queuedCard(s).run.onclick();
    assert.ok(queuedCard(s).run.hidden);
    assert.match(queuedCard(s).hint,/资源冲突/);
    assert.doesNotMatch(queuedCard(s).hint,/18000/);
    assert.equal(s.store["studio.pending.personal."+id],"conflict");
    const reopened=await page({mode,available:[first],store:{...s.store},snap:s.data,reading:{}});
    assert.ok(queuedCard(reopened).run.hidden);
    assert.match(queuedCard(reopened).hint,/资源冲突/);
    const notice=s.main.children[0].children[0];
    notice.remove=()=>{};
    notice.children[0].onclick();
    const quiet=await page({mode,available:[first],store:{...s.store},snap:s.data,reading:{}});
    assert.equal(quiet.main.children[0].children.length,0);
    assert.ok(queuedCard(quiet).run.hidden);
    assert.match(queuedCard(quiet).hint,/资源冲突/);
    await queuedCard(quiet).run.onclick();
    assert.equal(quiet.actions().includes("run"),false);
    quiet.device=device(8192);await quiet.dom.refresh.onclick();
    assert.equal(queuedCard(quiet).run.hidden,false);
    s.dom.historyQuery.oninput();
    await queuedCard(s).run.onclick();
    for(const info of [device(8192,null),device(null),device(8192,{bad:{}}),device(1000),device(8192,{other})]){
      s.device=info;await s.dom.refresh.onclick();
      assert.ok(queuedCard(s).run.hidden);
      await queuedCard(s).run.onclick();
    }
    const recheck=s.dom.tasks.children[0].children.find(c=>c.textContent==="核对原单与设备");
    assert.equal(recheck.hidden,false);
    s.device=device(8192);await recheck.onclick();
    assert.equal(queuedCard(s).run.hidden,false);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    s.state="review";s.runStatus=200;
    await queuedCard(s).run.onclick();
    assert.deepEqual(s.calls.filter(x=>x.action==="run").map(x=>x.args.ident),[id,id]);
    assert.equal(s.actions().includes("submit"),false);
    assert.equal(s.data.tasks.length,1);
    assert.equal(s.data.tasks[0].state,"review");
    await quiet.dom.refresh.onclick();
    assert.equal(quiet.store["studio.pending.personal."+id],undefined);
  });
}
test("a diagnostic started before the 409 cannot unlock a card even if delivered after reconciliation",async()=>{
  const s=await page({available:[first]});
  s.device=device(18000);await s.dom.refresh.onclick();
  s.state="queued";s.runStatus=409;
  const run=s.wait=deferred();
  s.awaited={action:"run",gate:deferred()};
  const request=s.send();await s.awaited.gate.promise;
  const scan=s.diagnosticWait=deferred();
  const refresh=s.dom.refresh.onclick();
  await flush();assert.equal(s.actions().at(-1),"diagnostics");
  run.release();await request;
  scan.release();await refresh;
  await s.dom.checkReply.onclick();
  assert.match(queuedCard(s).hint,/资源冲突/);
  assert.ok(queuedCard(s).run.hidden);
  await queuedCard(s).run.onclick();
  await s.dom.refresh.onclick();
  assert.equal(queuedCard(s).run.hidden,false);
  assert.deepEqual(s.actions().filter(a=>["run","submit"].includes(a)),["submit","run"]);
});
test("finishing an older reconciliation cannot drop the new run guard",async()=>{
  const s=await page({available:[first],reading:device(18000)});
  s.submitLost=true;await s.send();
  s.device=device(18000);s.state="queued";s.runStatus=409;
  const wait=s.snapshotWait=deferred();
  const a=queuedCard(s).run.onclick();await flush();
  assert.equal(s.actions().at(-1),"snapshot");
  s.snapshotWait=null;
  await s.dom.refresh.onclick();
  assert.equal(queuedCard(s).run.hidden,false);
  s.state="review";s.runStatus=200;
  const gate=s.wait=deferred();
  const b=queuedCard(s).run.onclick();await flush();
  assert.equal(s.actions().at(-1),"run");
  wait.release();await a;
  s.dom.historyQuery.oninput();
  assert.ok(queuedCard(s).run.hidden);
  await queuedCard(s).run.onclick();
  gate.release();await b;
  assert.deepEqual(s.actions().filter(a=>a==="run"),["run","run"]);
  assert.equal(s.actions().includes("result"),false);
  await s.dom.checkReply.onclick();
  assert.match(s.shown(),/合成回答/);
});
test("a queued 409 retains the resource warning but a later permission hold takes precedence",async()=>{
  const s=await page({available:[first]});
  s.state="queued";s.runStatus=409;
  await s.send();
  assert.match(s.dom.replyStatus.textContent,/仍在排队.*资源冲突.*原因未确认/);
  await s.dom.checkReply.onclick();
  assert.match(s.dom.replyStatus.textContent,/资源冲突/);
  assert.ok(queuedCard(s).run.hidden);
  s.data.tasks[0].run_hold="grant_changed";
  await s.dom.refresh.onclick();
  assert.match(s.dom.replyStatus.textContent,/原模型许可已变化/);
  assert.doesNotMatch(s.dom.replyStatus.textContent,/资源冲突/);
  assert.equal(queuedCard(s).run,undefined);
  assert.equal(s.actions().filter(a=>a==="run").length,1);
});
for(const failure of ["blockRead","diagFailure"]){
  test("refresh failure "+failure+" does not release a prior queue constraint",async()=>{
    const s=await page({available:[first]});
    s.device=device(512);await s.dom.refresh.onclick();await s.send();
    s[failure]=true;
    await s.dom.refresh.onclick();
    assert.ok(queuedCard(s).run.hidden);
    assert.doesNotMatch(queuedCard(s).hint,/512 MiB/);
    await queuedCard(s).run.onclick();
    s[failure]=false;
    s.device=device(8192);await s.dom.refresh.onclick();
    assert.equal(queuedCard(s).run.hidden,false);
    assert.ok(!s.actions().includes("run"));
  });
}
test("old queued rows retain a known threshold even if their identity is incomplete",async()=>{
  const s=await page({mode:"lab",available:[first]});
  s.device=device(512);await s.dom.refresh.onclick();await s.dom.embedding.onclick();
  const t=s.data.tasks[0],spec=JSON.parse(t.spec);
  delete spec.request;t.spec=JSON.stringify(spec);
  await s.dom.refresh.onclick();
  assert.match(queuedCard(s).hint,/低于 4096.*版本未核实/);
  assert.ok(queuedCard(s).run.hidden);
});
test("a malformed extra row does not erase evidence of another resident model",async()=>{
  const s=await page({available:[first]});
  s.device=device(20000,{bad:{},other:{digest:other.digest}});
  await s.dom.refresh.onclick();
  assert.match(s.dom.text.textContent,/仅排队/);
  await s.send();
  assert.ok(queuedCard(s).run.hidden);
  assert.ok(!s.actions().includes("run"));
});
test("queue-only ambiguous submit and reload do not dispatch an implicit run",async()=>{
  const s=await page({available:[first]});
  s.device=device(512);await s.dom.refresh.onclick();
  s.submitLost=true;await s.send();
  assert.match(s.dom.replyStatus.textContent,/未请求执行/);
  assert.doesNotMatch(s.main.children[0].children[0].textContent,/可从原任务执行/);
  const reopened=await page({store:s.store,snap:s.data,available:[first]});
  assert.match(reopened.dom.replyStatus.textContent,/排队/);
  assert.equal(s.actions().filter(a=>a==="submit").length,1);
  assert.ok(![...s.actions(),...reopened.actions()].includes("run"));
});
for(const late of [false,true]){
  test("lost run and snapshot never revive a stale execution button, overlapping read "+late,async()=>{
    const s=await page({available:[first],reading:device(18000)});
    s.submitLost=true;await s.send();
    const run=queuedCard(s).run;
    s.runStatus=502;
    s.wait=deferred();
    const attempt=run.onclick();await flush();
    let overlap;
    if(late){
      s.snapshotWait=deferred();
      overlap=s.dom.refresh.onclick();await flush();
    }
    const waiting=s.snapshotWait;s.snapshotWait=null;
    s.blockRead=true;s.wait.release();await attempt;
    if(late){waiting.release();await overlap}
    assert.ok(queuedCard(s).run.hidden);
    assert.match(queuedCard(s).hint,/尚未核对/);
    await run.onclick();await queuedCard(s).run.onclick();
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    s.blockRead=false;await s.dom.refresh.onclick();
    assert.equal(queuedCard(s).run,undefined);
    await s.dom.checkReply.onclick();
    assert.match(s.shown(),/合成回答/);
    assert.equal(s.actions().filter(a=>a==="run").length,1);
  });
}
for(const [mode,kind] of [["chat","text"],["lab","text"],["lab","embedding"]]){
  test(mode+" "+kind+" retains the queued version through replacement and loss of the submit reply",async()=>{
    const s=await page({mode,available:[first]});
    s.submitLost=true;
    if(kind==="embedding")await s.dom.embedding.onclick();else await s.send();
    const old=queuedCard(s).run;
    s.device=device(16000);
    const swap={...first,digest:other.digest};
    for(const catalog of [[swap],[],[first,swap],[{...first,studio_origin:"unverified"}]]){
      s.available=catalog;
      await s.dom.refresh.onclick();
      const {run,hint}=queuedCard(s);
      assert.equal(run.hidden,true);
      assert.match(hint,/同名版本/);
      run.hidden=false; // The handler must independently guard a retained control.
      await run.onclick();
      await old.onclick();
    }
    assert.equal(s.actions().includes("run"),false);
    s.available=[first,other];await s.dom.refresh.onclick();s.select(other.name);
    assert.equal(queuedCard(s).run.hidden,false);
    await queuedCard(s).run.onclick();
    assert.equal(s.actions().filter(a=>a==="run").length,1);
    assert.equal(s.actions().filter(a=>a==="submit").length,1);
    assert.equal(s.shown(),"");
  });
}
test("the answer and its history label the original version after a same-name replacement",async()=>{
  const s=await page({available:[first]});await s.send();
  assert.match(s.shown(),/登记版本 b{12}/);
  const old=await page({snap:s.data,available:[{...first,digest:other.digest}]});
  const card=historical(old);await card.read();
  assert.match(card.text(),/登记版本 b{12}/);
  assert.doesNotMatch(card.text(),/登记版本 c{12}/);
  assert.equal(old.shown(),"");
  assert.deepEqual(old.actions(),["snapshot","diagnostics","result"]);
});
test("disconnect notices cannot report completion for ambiguous or unrelated receipts",async()=>{
  for(const problem of ["duplicate","request","project","malformed"]){
    const s=await page({available:[first]});s.submitLost=true;await s.send();
    const t=s.data.tasks[0];
    t.state="review";
    if(problem==="duplicate")s.data.tasks.push({...t});
    else if(problem==="malformed")t.spec="{";
    else t.spec=JSON.stringify({...JSON.parse(t.spec),[problem]:"e".repeat(32)});
    await s.dom.refresh.onclick();
    for(const label of [s.main.children[0].children[0].textContent,s.dom.replyStatus.textContent]){
      assert.match(label,/无法核对/);
      assert.doesNotMatch(label,/已完成/);
    }
    assert.equal(s.actions().some(a=>["run","result","decide"].includes(a)),false);
  }
});
test("ambiguous queued lab identity cannot be run manually from a mismatched card",async()=>{
  const s=await page({mode:"lab",available:[first]});
  s.submitLost=true;await s.dom.embedding.onclick();
  s.data.tasks.push({...s.data.tasks[0]});await s.dom.refresh.onclick();
  await s.dom.tasks.children[0].children.find(c=>c.textContent==="执行").onclick();
  assert.match(s.dom.status.textContent,/无法核对/);
  assert.equal(s.actions().includes("run"),false);
});
const second="d".repeat(32);
async function twoProjects(mode="chat"){
  const s=await page({mode,available:[other]});
  s.data.projects.push({id:second,title:"other project",closed:0});
  await s.dom.refresh.onclick();
  return s;
}
function fill(s,title){
  s.dom.source.value="origin "+title;
  s.dom.license.value="terms "+title;
  s.dom.memory.value=title==="A"?"5800":"7200";
  if(!s.dom.prompt.readOnly)s.dom.prompt.value="question "+title;
}
function registration(s){
  return ["source","license","memory"].map(k=>s.dom[k].value);
}
for(const mode of ["chat","lab"]){
  test(mode+" scopes drafts and the submitted registration to the displayed project",async()=>{
    const s=await twoProjects(mode),d=s.dom;
    fill(s,"A");s.project(second);
    assert.deepEqual(registration(s),["","",""]);
    if(mode==="chat")assert.equal(d.prompt.value,"");
    else assert.equal(d.prompt.readOnly,true);
    fill(s,"B");
    s.project(project);assert.deepEqual(registration(s),["origin A","terms A","5800"]);
    if(mode==="chat")assert.equal(d.prompt.value,"question A");
    s.project(second);
    const input=d.prompt.value;
    await d.text.onclick();
    const args=s.calls.find(c=>c.action==="submit").args;
    assert.equal(args.project,second);
    assert.equal(Buffer.from(args.data,"base64").toString(),input);
    assert.deepEqual([args.source,args.license_note,args.minimum],["origin B","terms B",7200]);
    s.project(project);s.project(second);
    if(mode==="chat")assert.equal(d.prompt.value,"");
    assert.deepEqual(s.store,{});
  });
  test(mode+" isolates changes during diagnostics and recovers only the matching registration",async()=>{
    const s=await twoProjects(mode),d=s.dom;
    fill(s,"A");
    s.diagnosticWait=deferred();
    const work=d.refresh.onclick();await flush();
    s.project(second);fill(s,"B");
    s.diagFailure=true;s.diagnosticWait.release();await work;
    assert.equal(d.model.disabled,true);
    await d.text.onclick();assert.equal(s.actions().includes("submit"),false);
    s.diagFailure=false;await d.refresh.onclick();
    assert.deepEqual(registration(s),["origin B","terms B","7200"]);
    s.project(project);assert.deepEqual(registration(s),["origin A","terms A","5800"]);
    s.blockRead=true;await d.refresh.onclick();
    assert.equal(d.model.disabled,true);
    s.blockRead=false;await d.refresh.onclick();
    assert.deepEqual(registration(s),["origin A","terms A","5800"]);
    if(mode==="chat")assert.equal(d.prompt.value,"question A");
  });
  test(mode+" new project, closure, disappearance and leaving never reuse old drafts",async()=>{
    const s=await twoProjects(mode),d=s.dom;
    fill(s,"A");
    await d.create.onclick();
    assert.equal(d.project.value,"7".repeat(32));
    assert.deepEqual(registration(s),["","",""]);
    if(mode==="chat")assert.equal(d.prompt.value,"");
    s.project(project);assert.equal(d.source.value,"origin A");
    fill(s,"A");s.project(second);fill(s,"B");
    s.data.projects.find(p=>p.id===project).closed=true;
    const row=s.data.projects.pop();assert.equal(row.id,second);
    await d.refresh.onclick();
    assert.deepEqual(registration(s),["","",""]);
    s.data.projects.push(row);s.data.projects.find(p=>p.id===project).closed=false;
    await d.refresh.onclick();
    for(const pid of [project,second]){
      s.project(pid);assert.deepEqual(registration(s),["","",""]);
      if(mode==="chat")assert.equal(d.prompt.value,"");
    }
    fill(s,"B");s.events.pagehide();
    assert.deepEqual(registration(s),["","",""]);
    s.events.pageshow({persisted:true});await flush();
    assert.deepEqual(registration(s),["","",""]);
    assert.deepEqual(s.store,{});
  });
}
test("unconfirmed or ambiguous versions drop both projects' old entries, unlike device outages",async()=>{
  for(const rows of [[],[other,other],[{...other,studio_origin:"unverified"}],
    [{...other,digest:"e".repeat(64)}],[{...other,official_license:"changed"}]]){
    const s=await twoProjects(),d=s.dom;
    fill(s,"A");s.project(second);fill(s,"B");
    s.available=rows;await d.refresh.onclick();
    s.available=[other];await d.refresh.onclick();
    for(const pid of [project,second]){
      s.project(pid);assert.equal(d.model.value,"");
      s.select(other.name);assert.deepEqual(registration(s),["","",""]);
      assert.equal(d.prompt.value,pid===project?"question A":"question B");
    }
  }
});
test("same project keeps the question and separates hand-entered terms on manual model changes",async()=>{
  const s=await page();
  s.select(other.name);fill(s,"A");s.select(first.name);
  assert.equal(s.dom.source.value,"fixture");
  s.select(other.name);assert.deepEqual(registration(s),["origin A","terms A","5800"]);
  assert.equal(s.dom.prompt.value,"question A");
});
test("a late chat answer after leaving and returning cannot erase the new draft",async()=>{
  const s=await twoProjects();fill(s,"A");s.waitReply=deferred();
  const work=s.dom.text.onclick();
  while(!s.actions().includes("result"))await flush();
  s.project(second);s.project(project);
  s.dom.prompt.value="next";
  s.waitReply.release();await work;
  assert.equal(s.dom.prompt.value,"next");assert.equal(s.shown(),"");
  assert.equal(s.dom.follow.disabled,true);
  assert.match(s.dom.replyStatus.textContent,/查看成果/);
});
for(const kind of ["text","embedding"]){
  test("lab "+kind+" never runs a late registration after leaving and returning",async()=>{
    const s=await twoProjects("lab");fill(s,"A");s.submitWait=deferred();
    const work=s.dom[kind].onclick();
    while(!s.actions().includes("submit"))await flush();
    assert.equal(s.actions().at(-1),"submit");
    s.project(second);s.project(project);
    s.submitWait.release();await work;
    assert.equal(s.actions().includes("run"),false);
    assert.match(s.dom.replyStatus.textContent,/未请求执行/);
  });
}
const makeLocal=localSource.slice(localSource.indexOf("function localTaskReceipts()"),
                                  localSource.indexOf("const localPending="));
function ownerReceipts(store={}){
  const box=element("section");
  const app=vm.createContext({sessionStorage:{
    getItem:k=>store[k],setItem:(k,v)=>{store[k]=v},removeItem:k=>{delete store[k]}},
    pid:project,syncSeq:3,names:{queued:"已排队",review:"待验收"},$:()=>box,
    queueNotice:t=>t.revoked?"已撤权":"",el:(tag,textContent)=>({...element(tag),textContent}),
    button:(label,click)=>({label,click}),locatorButton:t=>({label:"定位原任务",task:t}),draw:()=>app.ledger.render(),confirm:()=>true});
  app.ledger=vm.runInContext(makeLocal+";localTaskReceipts()",app);
  return {box,app,ledger:app.ledger,text:()=>{app.ledger.render();return box.children[0]?.textContent}};
}
const row={id,project,state:"queued",spec:{project,request:id}};
test("a local resource refusal keeps an ID, not an interrupted write or a project lock",()=>{
  const store={}, {ledger,text,app}=ownerReceipts(store);
  vm.runInContext("probeSeq=5",app);
  ledger.begin(project,id,"run")(true,true);
  assert.equal(ledger.held(project),false);
  assert.equal(text(),undefined);
  assert.deepEqual(JSON.parse(Object.values(store)[0]),[[project,id,"conflict"]]);
  vm.runInContext("appliedProbe=5",app);
  assert.equal(ledger.deviceCheck(id),"stale");
  assert.equal(ledger.deviceCheck("8".repeat(32)),"");
  vm.runInContext("appliedProbe=++probeSeq",app);
  assert.equal(ledger.deviceCheck(id),"updated");
  const resumed=ownerReceipts(store);
  assert.equal(resumed.ledger.deviceCheck(id),"stale");
  resumed.ledger.observe(1,[row]);
  assert.equal(resumed.ledger.deviceCheck(id),"stale");
  resumed.ledger.observe(2,[{...row,state:"review"}]);
  assert.equal(resumed.ledger.deviceCheck(id),"");
  assert.deepEqual(store,{});
});
test("a departed registration cannot erase a newer same-tab receipt",()=>{
  const store={},old=ownerReceipts(store),next="8".repeat(32);
  const late=old.ledger.begin(project,id,"submit");
  old.ledger.leave();
  const fresh=ownerReceipts(store);
  fresh.ledger.begin(project,next,"run");
  const before=JSON.stringify(store);
  old.ledger.restore();late(true);
  assert.equal(JSON.stringify(store),before);
  assert.ok(old.ledger.held(project,next)&&old.ledger.held(project,id));
  delete store["studio.local.receipts.v1"];
  old.ledger.restore();assert.equal(old.ledger.held(project),false);
});
test("departure retains a local pending ID when storage writes fail",()=>{
  const {ledger}=ownerReceipts(Object.freeze({}));
  const late=ledger.begin(project,id,"run");
  ledger.leave();ledger.restore();late(true);
  assert.ok(ledger.held(project,id));
});
test("local interrupted registration holds only its project until acknowledged, no writes on refresh",()=>{
  const store={}, {ledger,text,app,box}=ownerReceipts(store);
  const finish=ledger.begin(project,id,"submit");
  assert.equal(text(),undefined);
  assert.deepEqual(JSON.parse(Object.values(store)[0]),[[project,id,"submit"]]);
  finish(false);
  assert.throws(()=>ledger.begin(project,"b".repeat(32),"submit"),/勿重复/);
  assert.throws(()=>ledger.begin(project,id,"run"),/勿重复/);
  assert.equal(ledger.held("b".repeat(32)),false);
  ledger.observe(3,[row]);
  assert.match(text(),/等待核对/);
  ledger.observe(4,[row]);
  assert.match(text(),/已排队/);
  ledger.observe(5,[{...row,revoked:true}]);
  ledger.observe(4,[row]);
  assert.match(text(),/已撤权/);
  const dismiss=box.children[0].children.find(b=>b.label==="已核对，清除提示").click;
  app.pid="c".repeat(32);
  dismiss();
  assert.equal(text(),undefined);
  assert.equal(ledger.held(project),true);
  app.pid=project;
  dismiss();
  assert.equal(ledger.held(project),false);
  assert.deepEqual(store,{});
});
test("local reload requires a unique original task, project, known state and request",()=>{
  const store={};
  ownerReceipts(store).ledger.begin(project,id,"run");
  const {ledger,text}=ownerReceipts(store);
  let seq=0;
  for(const tasks of [[],[row,row],[{...row,id:project}],[{...row,project:id}],
    [{...row,spec:null}],[{...row,spec:{project,request:project}}],
    [{...row,spec:{project:id,request:id}}],[{...row,state:"other"}]]){
    ledger.observe(++seq,tasks);
    assert.match(text(),/未找到唯一匹配/);
  }
  ledger.observe(++seq,[row]);
  assert.match(text(),/是否到达尚未确认/);
  ledger.observe(++seq,[{...row,state:"review"}]);
  assert.match(text(),/待验收/);
  assert.deepEqual(JSON.parse(Object.values(store)[0]),[[project,id,"run"]]);
});
test("the local receipt locator appears only for a unique, reconciled row and leaves the notice held",()=>{
  const {ledger,text,box}=ownerReceipts();
  const lookup=()=>{text();return box.children[0]?.children.find(c=>c.label==="定位原任务")};
  ledger.begin(project,id,"run")(false);
  assert.equal(lookup(),undefined);
  ledger.observe(4,[row,row]);assert.equal(lookup(),undefined);
  ledger.observe(5,[row]);assert.equal(lookup().task,row);
  assert.equal(ledger.held(project,id),true);
  ledger.observe(6,[{...row,project:id}]);assert.equal(lookup(),undefined);
  ledger.observe(7,[row]);ledger.leave();assert.equal(lookup(),undefined);
});
const locateSource=localSource.slice(localSource.indexOf("function locatorButton("),
                                    localSource.indexOf("if(remote)remoteTasks.setLocator"));
function linkedAnswers(){
  const ctx=vm.createContext({remote:false,names:{accepted:"已保留",queued:"已排队",failed:"失败"}});
  vm.runInContext(localSource.slice(localSource.indexOf("function registeredVersion("),
    localSource.indexOf("function taskRow(")),ctx);
  const answer=(i,parent)=>{
    const request=i.toString(16).padStart(32,"0"),model={name:"fixture",digest:pin,version:"1",options:["a","b"]};
    if(parent)model.answer_reference={task:parent.id,hash:parent.hash,version:1};
    const spec={project,request,kind:"text",name:model.name,pin,model,model_grant:"owner",owner:"r"};
    return {id:request,project,revoked:0,hash:sha("same answer"),state:"accepted",spec};
  };
  const original=answer(1),other=answer(2),child=answer(3,original),nested=answer(4,child);
  const queued={...answer(5,original),state:"queued",hash:null};
  return {ctx,answer,original,other,child,nested,queued};
}
test("links include direct follow-ups outside the visible page and separate identical outputs",()=>{
  const {ctx,answer,original,other,child,nested,queued}=linkedAnswers();
  const tasks=[queued,nested,child,...Array.from({length:150},(_,i)=>answer(i+20)),other,original];
  const {parents,children}=ctx.answerLinks(tasks,project);
  assert.deepEqual([...children.get(original)],[queued,child]);
  assert.deepEqual([...children.get(child)],[nested]);
  assert.equal(children.has(other),false);
  assert.equal(parents.get(nested),child);
  assert.equal(parents.get(queued),original);
  assert.equal(ctx.answerLinks(tasks,other.id).parents.size,0);
  ctx.remote="personal";assert.equal(ctx.answerLinks(tasks,project).parents.size,0);
});
test("local follow-ups keep old links but never accept a different submitting role",()=>{
  const {ctx,original,queued}=linkedAnswers();
  const count=()=>ctx.answerLinks([original,queued],project).parents.size;
  delete original.spec.model_grant;
  delete queued.spec.model_grant;
  queued.spec.local_model_owner=true;
  assert.equal(count(),1);
  original.spec.local_model_owner=true;
  assert.equal(count(),1);
  for(const grant of ["owner","existing:personal","existing:test"]){
    original.spec.model_grant=grant;
    assert.equal(count(),0);
  }
});
test("answer locators fail closed for ambiguous, stale or differently scoped records",()=>{
  const {ctx,original,queued}=linkedAnswers();
  const count=tasks=>ctx.answerLinks(tasks,project).parents.size;
  assert.equal(count([original,queued]),1);
  for(const extra of [original,queued,{...original,project:"outside"}])assert.equal(count([original,queued,extra]),0);
  for(const edit of [
    p=>p.state="queued", p=>p.revoked=1, p=>p.hash=sha("other"),p=>p.spec.kind="embedding",
    p=>p.spec.owner="other",p=>p.spec.model_grant="test",p=>p.spec.request=queued.id,
    p=>p.spec.model.version="2",p=>p.spec.model.options.reverse(),p=>p.spec.model.options={0:"a",1:"b"},
    (p,c)=>c.local_receipt=true,(p,c)=>c.project="outside",(p,c)=>c.spec.model_grant=null,
    (p,c)=>c.spec.pin=c.spec.model.digest=sha("switched"),
    (p,c)=>c.spec.model.answer_reference.version=2,(p,c)=>c.spec.model.answer_reference.more=true,
    (p,c)=>c.spec.model.answer_reference.task=c.id
  ]){
    const [p,c]=structuredClone([original,queued]);
    edit(p,c);assert.equal(count([p,c]),0,String(edit));
  }
});
test("a replaced follow-up, changed licence or state retires an older answer preview",()=>{
  const {child}=linkedAnswers(),ctx=localReader(child);
  ctx.state.tasks=[structuredClone(child)];assert.equal(ctx.currentReply(child),true);
  for(const edit of [r=>r.spec.model.answer_reference.task="4".repeat(32),r=>r.spec.model_grant="test",
    r=>r.spec.owner="other",r=>r.spec.license_note="new",r=>r.state="review"]){
    const row=structuredClone(child);edit(row);
    ctx.state.tasks=[row];assert.equal(ctx.currentReply(child),false,String(edit));
  }
});
function locateContext(){
  const calls=[],card={focus:()=>calls.push("focus"),scrollIntoView:()=>calls.push("scroll")};
  const ctx=vm.createContext({state:{tasks:[row]},locked:false,pid:project,names:{queued:"已排队"},
    project:()=>({id:project}),localChoice:null,button:(_,fn)=>fn,navigate:(...args)=>calls.push(args),
    $:name=>name==="panel"?{open:false}:{querySelector:sel=>{calls.push(sel);return card}}});
  vm.runInContext(locateSource,ctx);
  return {ctx,card,calls,click:ctx.locatorButton(row,()=>true)};
}
test("a locator cannot navigate out of a review, another project or a superseded snapshot",()=>{
  const {ctx,calls,click}=locateContext();
  ctx.localChoice={handle:"fixture"};
  assert.throws(click,/复核/);
  ctx.localChoice=null;
  ctx.pid=id;assert.throws(click,/原任务所属项目/);
  ctx.pid=project;
  for(const tasks of [[],[{...row}],[row,row]]){
    ctx.state.tasks=tasks;
    assert.throws(click,/唯一核对/);
  }
  ctx.state.tasks=[row];ctx.locked=true;click();
  ctx.locked=false;ctx.locatorButton(row,()=>false)();
  assert.deepEqual(calls,[]);
});
test("locating focuses the exact article and no action within it",()=>{
  const {card,calls,click}=locateContext();
  click();
  assert.deepEqual(calls,[["tasks",undefined,false,id],'article[data-task="'+id+'"]',"focus","scroll"]);
  assert.equal(card.tabIndex,-1);
});
test("confirmed local writes do not leave a retry marker and invalid storage does not create tasks",()=>{
  const store={"studio.local.receipts.v1":JSON.stringify([[project,id,"other"],[id,1,"run"],null])};
  const {ledger,text}=ownerReceipts(store);
  assert.equal(text(),undefined);
  const finish=ledger.begin(project,id,"submit");
  finish(true);finish(false);
  assert.deepEqual(store,{});
  assert.equal(ledger.held(project),false);
});
