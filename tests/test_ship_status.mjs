import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("../cognitive_os/remote_tools.js",import.meta.url),"utf8");
const html=readFileSync(new URL("../cognitive_os/remote_tools.html",import.meta.url),"utf8");
const commit="1".repeat(40);
function fixture(api){
  const elements={releaseStatus:{},checkRelease:{}};
  const context={api,$:id=>elements[id],bind:(button,fn)=>button.click=fn};
  vm.runInNewContext(source.slice(source.indexOf("let releaseRead="),source.indexOf("async function refresh(")),context);
  return {click:elements.checkRelease.click,output:elements.releaseStatus};
}
const receipt={active:commit,previous:null,pending:null,trial:null,trusted:true,automatic:true,
  last_supervised_start:{commit,state:"ready"},restart_hold:null};

test("one status read without task, file or diagnostic requests",async()=>{
  assert.match(html,/id="checkRelease"/);
  const calls=[];
  const {click,output}=fixture(async(...args)=>{calls.push(args);return receipt});
  await click();
  assert.deepEqual(calls,[["updateStatus"]]);
  assert.match(output.textContent,/不证明持续在线/);
  assert.match(output.textContent,/不代表已授权开发/);
});

test("permission, launch subscription and pinned reuse are distinct",async()=>{
  const selected={...receipt,responding_slot:"selected"};
  for(const [change,mode,hint] of [
    [{},"未核实",/仅凭自动更新许可无法判断/],
    [{feed_at_launch:"not_requested"},"未选择",/不从签名订阅取版/],
    [{feed_at_launch:"requested"},"已选择",/尚未核实实际轮询/],
    [{feed_at_launch:"requested",automatic:false},"已选择",/不会新发起/],
    [{feed_at_launch:"pinned",pending:"2".repeat(40)},"未选择",/不自动切换后来暂存/]
  ]){
    const calls=[];
    const {click,output}=fixture(async action=>{calls.push(action);return {...selected,...change}});
    await click();
    assert.deepEqual(calls,["updateStatus"]);
    assert.ok(output.textContent.includes("本次启动的签名订阅  "+mode));
    assert.ok(output.textContent.includes("本机自动更新  "+(change.automatic===false?"未允许":"已允许")));
    assert.match(output.textContent,hint);
    if(change.feed_at_launch==="pinned"||change.automatic===false)assert.equal(output.className,"held");
  }
});

test("conflicting, unexpected or stale launch claims cannot confirm subscription",async()=>{
  const selected={...receipt,responding_slot:"selected",feed_at_launch:"requested"};
  for(const change of [{responding_slot:"different"},{responding_slot:"unconfirmed"},
    {feed_at_launch:"pinned",trial:commit},{feed_at_launch:null},{feed_at_launch:"hidden"}]){
    const values=[selected,{...selected,...change}];
    const {click,output}=fixture(async()=>values.shift());
    await click();
    assert.match(output.textContent,/已选择/);
    await assert.rejects(click(),/未核实/);
    assert.doesNotMatch(output.textContent,/已选择|hidden/);
  }
});

test("entry protection is a launch declaration only and clears on old or conflicting replies",async()=>{
  const base={...receipt,responding_slot:"selected",feed_at_launch:"pinned"};
  const match={...base,entry_checks_at_launch:"matching_v1"};
  const values=[match,base,match,{...match,entry_checks_at_launch:"private"},match,
    {...match,feed_at_launch:"unconfirmed"},match,{...match,last_supervised_start:{commit,state:"stopped"}}];
  const {click,output}=fixture(async()=>values.shift());
  for(let i=0;i<4;i++){
    await click();
    assert.match(output.textContent,/声明使用相同的入口保护清单/);
    assert.match(output.textContent,/管理程序版本未核实/);
    assert.equal(output.className,"held");
    if(i)await assert.rejects(click());else await click();
    assert.doesNotMatch(output.textContent,/声明使用相同|private/);
  }
});

test("old response cannot replace a failed newer read",async()=>{
  let finish;
  const slow=new Promise(resolve=>{finish=resolve});
  const responses=[receipt,slow,null];
  const {click,output}=fixture(async()=>responses.shift());
  await click();
  const old=click();
  assert.doesNotMatch(output.textContent,/ready/);
  await assert.rejects(click(),/未核实/);
  finish(receipt);
  await old;
  assert.doesNotMatch(output.textContent,/ready/);
  assert.match(output.textContent,/未能核实/);
});

test("pending trial, hold and launcher mismatch remain visible",async()=>{
  const {click,output}=fixture(async()=>({...receipt,trial:commit,restart_hold:"unresolved_tasks",
    last_supervised_start:{commit:null,state:"stopped"}}));
  await click();
  for(const label of ["暂缓","等待启动确认","不一致"])assert.ok(output.textContent.includes(label));
});

test("invalid flags and incomplete responses never keep a previous ready result",async()=>{
  const other="2".repeat(40);
  for(const bad of [{trusted:"false"},{active:"bad"},{last_supervised_start:{}},{restart_hold:undefined},
    {previous:commit},{trial:other},{pending:commit},{active:null,previous:other},
    {pending:other,previous:other},{restart_hold:"unexpected"},{restart_hold:"constructor"}]){
    const {click,output}=fixture(async()=>({...receipt,...bad}));
    await assert.rejects(click(),/未核实/);
    assert.doesNotMatch(output.textContent,/ready/);
  }
});

test("only fixed hold reasons are shown and an old ready record cannot clear a hold",async()=>{
  for(const [reason,detail] of [["origin_resume_disabled","远程入口"],["connector_resume_disabled","连接器"],
    ["vault_verifying","资料库"],["unresolved_tasks","原任务"],["model_install_pending","勿重复安装"],
    ["state_unavailable","本机状态"]]){
    const {click,output}=fixture(async()=>({...receipt,restart_hold:reason}));
    await click();
    assert.match(output.textContent,/^自动切换暂缓/);
    assert.equal(output.className,"held");
    assert.ok(output.textContent.includes(detail));
  }
  for(const changes of [{trusted:false},{automatic:false},{trial:commit,pending:"2".repeat(40)},
      {last_supervised_start:{commit,state:"stopped"}}]){
    const {click,output}=fixture(async()=>({...receipt,...changes}));
    await click();
    assert.match(output.textContent,/^自动切换暂缓/);
  }
  const {click,output}=fixture(async()=>({...receipt,pending:"2".repeat(40)}));
  await click();
  assert.match(output.textContent,/^候选版本待本机管理程序核验/);
  assert.equal(output.className,"");
});

test("status-only landing and refresh omit diagnostics, task snapshots and writes",async()=>{
  const elements=new Map([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],{value:""}]));
  const main={prepend(){},replaceChildren(...children){this.children=children}};
  const calls=[];
  const document={createElement:()=>({setAttribute(){},replaceChildren(){}}),getElementById:id=>elements.get(id),
    querySelector:selector=>selector==="main"?main:{content:"personal"}};
  const recovery=readFileSync(new URL("../cognitive_os/remote_recovery.js",import.meta.url),"utf8");
  let reads=0;
  const context=vm.createContext({document,location:{pathname:"/remote-control",hash:"#ship-status"},
    sessionStorage:new Proxy({},{ownKeys(){reads++;return []},get(){reads++;throw Error("no storage")}}),
    fetch:async(url,options)=>{
      assert.equal(url,"/api");
      const {action,args}=JSON.parse(options.body);
      assert.deepEqual(args,{});
      calls.push(action);
      return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>receipt};
    }});
  vm.runInContext(recovery,context);
  vm.runInContext(source,context);
  assert.equal(reads,0);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(elements.get("releaseStatus").textContent,/ready/);
  assert.deepEqual(main.children,["heading","releaseLookup","checkRelease","releaseStatus","status"].map(id=>elements.get(id)));
  elements.get("releaseTarget").value=commit;
  await elements.get("checkRelease").onclick();
  assert.equal(reads,0);
  assert.match(elements.get("releaseStatus").textContent,/目标版本/);
  assert.deepEqual(calls,["updateStatus","updateStatus"]);
});

const target="2".repeat(40), pending={...receipt,pending:target};
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const recovery=readFileSync(new URL("../cognitive_os/remote_recovery.js",import.meta.url),"utf8");
async function control({reads=[receipt],stageCode=200,storage=new Map(),hash="",role="personal"}={}){
  const calls=[],events={};
  const element=()=>({setAttribute(){},replaceChildren(){},prepend(){},textContent:"",value:""});
  const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],element()]));
  const document={createElement:element,getElementById:id=>elements[id],
    querySelector:s=>s==="main"?element():{content:role}};
  const sessionStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
  const context=vm.createContext({document,location:{pathname:"/remote-control",hash},btoa,sessionStorage,
    addEventListener:(name,fn)=>events[name]=fn,setTimeout:fn=>fn(),fetch:async(url,options)=>{
      assert.equal(url,"/api");
      const {action,args}=JSON.parse(options.body);
      if(action==="updateStatus")assert.deepEqual(args,{});
      calls.push(action);
      // No launcher, transport, file upload or personal data. Simulate a failed independent panel.
      const status=action==="updateStatus"?200:action==="updateStage"?stageCode:403;
      return {ok:status===200,status,headers:{get:()=>"application/json"},
        json:async()=>action==="updateStatus"?reads.shift():{}};
    }});
  vm.runInContext(recovery,context);
  vm.runInContext(source,context);
  await flush();
  elements.manifest.files=[{size:100,text:async()=>JSON.stringify({commit:target})}];
  elements.signature.files=[{size:64,arrayBuffer:async()=>new ArrayBuffer(64)}];
  elements.archive.files=[{size:3,arrayBuffer:async()=>new ArrayBuffer(3)}];
  return {calls,events,storage,...elements};
}

test("exact previous registration survives history eviction without claiming recovery checks",async()=>{
  const previous=commit.slice(0,-1)+"2";
  const data={...receipt,previous,releases:[{commit,state:"qualified"}]};
  const view=fixture(async()=>data);
  await view.click();
  assert.match(view.output.textContent,/已选登记  有合格记录/);
  assert.match(view.output.textContent,/上一版登记  最近记录未列出，尚未核实/);
  data.selection_records={active:{commit,state:"qualified"},previous:{commit:previous,state:"qualified"}};
  await view.click();
  assert.match(view.output.textContent,/上一版登记  有合格记录/);
  assert.match(view.output.textContent,/未核验签名、备份是否可用或能否安全回退/);
  for(const bad of [null,{}, {...data.selection_records,previous:{commit,state:"qualified"}},
    {...data.selection_records,active:{commit,state:"missing"}},
    {...data.selection_records,active:{commit,state:"hidden"}}]){
    const {output,click}=fixture(async()=>({...data,selection_records:bad}));
    await assert.rejects(click());
    assert.match(output.textContent,/本次未能核实/);
    assert.doesNotMatch(output.textContent,/hidden|有合格记录/);
  }
});

test("a missing or unqualified slot blocks a stale ready receipt and cannot repeat a submission",async()=>{
  const prior=target.slice(0,-1)+"3";
  for(const state of ["missing","not_qualified"]){
    const first=await control({stageCode:503});
    await first.stage.onclick();
    const data={...receipt,active:target,previous:prior,responding_slot:"selected",
      last_supervised_start:{commit:target,state:"ready"},releases:[],
      selection_records:{active:{commit:target,state:"qualified"},previous:{commit:prior,state}}};
    const page=await control({reads:[data],storage:first.storage});
    assert.match(page.releaseStatus.textContent,state==="missing"?/上一版登记  缺少登记/:/上一版登记  未登记为合格/);
    assert.equal(page.releaseStatus.className,"held");
    assert.match(page.stageNote.textContent,/结果未确认/);
    assert.equal(page.stage.disabled,true);
    await page.stage.onclick();
    assert.ok(!page.calls.includes("updateStage"));
    assert.deepEqual([...page.storage.values()],[target]);
    assert.ok(!page.storage.has("studio.release.personal.follow"));
  }
});

test("lost write reply is reconciled on same-tab reload despite failed diagnostics",async()=>{
  const first=await control({stageCode:503});
  await first.stage.onclick();
  assert.equal(first.stage.disabled,true);
  assert.deepEqual([...first.storage.values()],[target]);
  await first.stage.onclick();
  assert.equal(first.calls.filter(v=>v==="updateStage").length,1);
  const reopened=await control({storage:first.storage,reads:[pending]});
  assert.deepEqual(reopened.calls,["updateStatus","diagnostics"]);
  assert.match(reopened.stageNote.textContent,/已列入待切换/);
  assert.deepEqual([...first.storage],[["studio.release.personal.follow",target]]);
  await reopened.stage.onclick();
  assert.ok(!reopened.calls.includes("updateStage"));
});

test("a later failed check cannot be overwritten by the post-write read",async()=>{
  let complete;
  const slow=new Promise(resolve=>{complete=resolve});
  const page=await control({reads:[receipt,slow,null,pending]});
  const upload=page.stage.onclick();
  await flush();
  await page.checkRelease.onclick();
  complete(pending);
  await upload;
  assert.match(page.releaseStatus.textContent,/未能核实/);
  assert.match(page.stageNote.textContent,/结果未确认/);
  assert.doesNotMatch(page.status.textContent,/已核对签名/);
  assert.equal(page.stage.disabled,true);
  assert.deepEqual([...page.storage.values()],[target]);
  await page.checkRelease.onclick();
  assert.deepEqual([...page.storage],[["studio.release.personal.follow",target]]);
  assert.match(page.stageNote.textContent,/已列入待切换/);
});

test("mismatched receipt with same prefix stays unresolved until separately acknowledged",async()=>{
  const page=await control({reads:[receipt,{...pending,pending:"2".repeat(39)+"3"}]});
  await page.stage.onclick();
  assert.equal(page.stage.disabled,true);
  assert.equal(page.dismissStage.hidden,false);
  assert.match(page.stageNote.textContent,/结果未确认/);
  assert.equal(page.storage.size,1);
  page.dismissStage.onclick();
  assert.equal(page.storage.size,0);
  assert.equal(page.stage.disabled,false);
  assert.deepEqual(page.calls,["updateStatus","diagnostics","updateStage","updateStatus"]);
});

test("an old rejected slot is visible and cannot be silently restaged",async()=>{
  const page=await control({reads:[receipt,{...receipt,releases:[{commit:target,state:"rejected"}]}]});
  await page.stage.onclick();
  assert.match(page.stageNote.textContent,/检查未通过/);
  await page.stage.onclick();
  assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
});

test("a deferred version is still staged but switching is held for local checks",async()=>{
  const data={...pending,releases:[{commit:target,state:"deferred"}]};
  const page=await control({reads:[receipt,data]});
  await page.stage.onclick();
  assert.match(page.releaseStatus.textContent,/自动切换暂缓.*回退条件/);
  assert.equal(page.releaseStatus.className,"held");
  await page.stage.onclick();
  assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
});

test("only a matching runtime hold explains the deferred installation",async()=>{
  const hold={commit:target,state:"deferred",reason:"windows_python_313_required"};
  const page=await control({reads:[receipt,{...pending,releases:[hold]}]});
  await page.stage.onclick();
  assert.match(page.releaseStatus.textContent,/自动切换暂缓.*Python.*3\.13/);
  assert.doesNotMatch(page.releaseStatus.textContent,/回退条件/);
  assert.match(page.stageNote.textContent,/3\.13.*尚未切换/);
  await page.stage.onclick();
  assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
  for(const row of [{...hold,reason:"hidden"},{...hold,state:"staged"},{...hold,commit:"d".repeat(40)}]){
    const {click,output}=fixture(async()=>({...pending,releases:[row]}));
    await click();
    assert.doesNotMatch(output.textContent,/3\.13|hidden/);
  }
});

test("conflicting release history does not clear a same-tab receipt",async()=>{
  for(const rows of [[{commit:target,state:"interrupted"}],[{commit,state:"rejected"}],
    [{commit:target,state:"qualified"},{commit:target,state:"staged"}]]){
    const unrelated={commit:target.slice(0,-1)+"7",state:"rejected"};
    const page=await control({reads:[receipt,{...pending,releases:rows},{...pending,releases:[unrelated]}]});
    await page.stage.onclick();
    assert.match(page.releaseStatus.textContent,/未能核实/);
    assert.equal(page.stage.disabled,true);
    assert.deepEqual([...page.storage.values()],[target]);
    await page.checkRelease.onclick();
    assert.deepEqual([...page.storage],[["studio.release.personal.follow",target]]);
    assert.match(page.stageNote.textContent,/已列入待切换/);
    assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
  }
});

test("back/forward cache invalidates the old ready report and only requests status",async()=>{
  for(const hash of ["","#ship-status"]){
    const page=await control({hash,reads:[receipt,{...receipt,restart_hold:"state_unavailable"}]});
    const count=page.calls.length;
    page.events.pagehide({});
    assert.doesNotMatch(page.releaseStatus.textContent,/ready/);
    page.events.pageshow({persisted:true});
    await flush();
    assert.deepEqual(page.calls.slice(count),["updateStatus"]);
    assert.match(page.releaseStatus.textContent,/^自动切换暂缓/);
  }
});

test("leaving while local files load cancels the unsent operation",async()=>{
  const page=await control({reads:[receipt,receipt]});
  const upload=page.stage.onclick();
  page.events.pagehide({});
  page.events.pageshow({persisted:true});
  await upload;
  assert.ok(!page.calls.includes("updateStage"));
  assert.equal(page.storage.size,0);
});

test("back navigation honors a newer unresolved stage from the same tab",async()=>{
  const storage=new Map();
  const a=await control({storage,reads:[receipt,receipt]});
  a.events.pagehide({});
  const b=await control({storage,stageCode:503});
  await b.stage.onclick();
  b.events.pagehide({});
  a.events.pageshow({persisted:true});
  await flush();
  assert.equal(a.stage.disabled,true);
  assert.match(a.stageNote.textContent,/结果未确认/);
  await a.stage.onclick();
  assert.ok(!a.calls.includes("updateStage"));
  assert.deepEqual([...storage.values()],[target]);
});

test("a newer marker during file reads or dismissal is never overwritten",async()=>{
  const page=await control();
  const upload=page.stage.onclick();
  const key="studio.release.personal";
  page.storage.set(key,target);
  await upload;
  assert.ok(!page.calls.includes("updateStage"));
  const other="4".repeat(40);
  page.storage.set(key,other);
  page.dismissStage.onclick();
  assert.equal(page.storage.get(key),other);
  assert.ok(page.stageNote.textContent.includes(other));
  assert.equal(page.stage.disabled,true);
});

test("blocked tab storage retains in-memory protection and explains its limit",async()=>{
  const denied=()=>{throw Error("storage unavailable")};
  const page=await control({storage:{set:denied,get:denied},stageCode:503,reads:[receipt,receipt]});
  await page.stage.onclick();
  await page.checkRelease.onclick();
  assert.match(page.stageNote.textContent,/当前标签无法保存提示/);
  await page.stage.onclick();
  assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
});

test("the responding release and historical startup are independent",async()=>{
  const legacy=await control({hash:"#ship-status"});
  assert.match(legacy.releaseStatus.textContent,/本次响应的工作台版本未核实/);
  const selected={...receipt,responding_slot:"selected"};
  const page=await control({hash:"#ship-status",reads:[selected,{...selected,responding_slot:"different"}]});
  assert.match(page.releaseStatus.textContent,/本次响应来自已选版本目录/);
  assert.match(page.releaseStatus.textContent,/管理程序版本未核实/);
  await page.checkRelease.onclick();
  assert.match(page.releaseStatus.textContent,/本次响应.*不一致/);
  assert.equal(page.releaseStatus.className,"held");
  assert.deepEqual(page.calls,["updateStatus","updateStatus"]);
  for(const changes of [{responding_slot:"selected",active:null},{responding_slot:"hidden"},
                        {responding_slot:null},{responding_slot:true}]){
    const bad=await control({hash:"#ship-status",reads:[{...receipt,...changes}]});
    assert.match(bad.releaseStatus.textContent,/未能核实/);
    assert.doesNotMatch(bad.releaseStatus.textContent,/ready|hidden/);
  }
});

test("a different live version cannot resolve a lost receipt or enable uploads",async()=>{
  const storage=new Map([["studio.release.personal",target]]);
  const page=await control({storage,reads:[{...pending,responding_slot:"different"},
    {...pending,responding_slot:"selected"}]});
  assert.equal(page.stage.disabled,true);
  assert.equal(page.dismissStage.hidden,true);
  assert.deepEqual([...storage.values()],[target]);
  await page.stage.onclick();
  await page.checkRelease.onclick();
  assert.match(page.stageNote.textContent,/已列入待切换/);
  assert.deepEqual([...storage],[["studio.release.personal.follow",target]]);
  assert.equal(page.calls.includes("updateStage"),false);
});

const history=state=>({...receipt,releases:[{commit:target,state}]});
const watchKey="studio.release.personal.follow";

test("acknowledged stage is tracked after reload, not repeated after rejection or history rollover",async()=>{
  const first=await control({reads:[receipt,pending]});
  await first.stage.onclick();
  assert.deepEqual([...first.storage],[[watchKey,target]]);
  const other=target.slice(0,-1)+"7";
  const page=await control({storage:first.storage,reads:[
    {...pending,releases:history("deferred").releases},history("rejected"),
    {...receipt,releases:[{commit:other,state:"qualified"}]},null,pending]});
  assert.match(page.stageNote.textContent,/切换暂缓/);
  await page.checkRelease.onclick();
  assert.match(page.stageNote.textContent,/未通过或版本已回退/);
  await page.checkRelease.onclick();
  assert.match(page.stageNote.textContent,/查不到该版本/);
  await page.stage.onclick();
  assert.ok(!page.calls.includes("updateStage"));
  await page.checkRelease.onclick();
  assert.equal(page.stage.disabled,true);
  assert.match(page.stageNote.textContent,/本次结果未核实/);
  assert.doesNotMatch(page.stageNote.textContent,/已回退/);
  page.events.pagehide({});
  page.events.pageshow({persisted:true});
  await flush();
  assert.match(page.stageNote.textContent,/待切换/);
  assert.deepEqual([...page.storage],[[watchKey,target]]);
});

test("one tab can submit a distinct candidate and follows only that new receipt",async()=>{
  const storage=new Map([[watchKey,commit]]);
  const page=await control({storage,reads:[receipt,pending]});
  await page.stage.onclick();
  assert.equal(page.calls.filter(x=>x==="updateStage").length,1);
  assert.deepEqual([...storage],[[watchKey,target]]);
  const other=await control({storage,role:"test"});
  assert.equal(other.stageNote.hidden,true);
  assert.deepEqual([...storage],[[watchKey,target]]);
});

test("duplicate, unknown and unselected transient rows cannot resolve a lost upload",async()=>{
  for(const releases of [[...history("rejected").releases,...history("qualified").releases],
      history("secret").releases,history("probing").releases,history("staged").releases,
      history("deferred").releases,Array(21).fill({commit:target,state:"qualified"}),null]){
    const page=await control({reads:[receipt,{...receipt,releases}]});
    await page.stage.onclick();
    assert.equal(page.stage.disabled,true);
    assert.deepEqual([...page.storage],[["studio.release.personal",target]]);
    assert.match(page.stageNote.textContent,/结果未确认/);
    assert.doesNotMatch(page.stageNote.textContent,/secret/);
    assert.equal(page.dismissStage.hidden,true);
  }
});

test("historical candidate states cannot be restaged and never imply deployment",async()=>{
  for(const [state,display] of [["qualified","当前未选中"],["superseded","撤下或被替代"],
      ["timed_out","超时"],["interrupted","中断"],["rejected","已回退"]]){
    const page=await control({reads:[history(state)]});
    await page.stage.onclick();
    assert.ok(page.stageNote.textContent.includes(display));
    assert.ok(!page.calls.includes("updateStage"));
    assert.equal(page.storage.size,0);
  }
});

test("target checks distinguish trial, selected, responding and past readiness",async()=>{
  const chosen={...receipt,active:target,previous:commit,responding_slot:"selected"};
  const ready={...chosen,last_supervised_start:{commit:target,state:"ready"}};
  const page=await control({hash:"#ship-status",reads:[receipt,{...chosen,trial:target},chosen,
        {...ready,responding_slot:"unconfirmed"},ready,{...ready,responding_slot:"different"}]});
  page.releaseTarget.value=target;
  page.releaseTarget.oninput();
  assert.doesNotMatch(page.releaseStatus.textContent,/ready/);
  for(const label of ["等待启动确认","未核实该版本的启动","本次响应版本未核实","本次响应来自该版本","结果未确认"]){
    await page.checkRelease.onclick();
    assert.ok(page.releaseStatus.textContent.includes(label),page.releaseStatus.textContent);
  }
  assert.deepEqual(page.calls,Array(6).fill("updateStatus"));
  assert.equal(page.storage.size,0);
});

test("editing an exact target invalidates the pending lookup and bad inputs send nothing",async()=>{
  let done;
  const slow=new Promise(resolve=>{done=resolve});
  const page=await control({hash:"#ship-status",reads:[receipt,slow,history("rejected")]});
  for(const text of ["bad input",target.slice(0,39),target+"a","A".repeat(40)]){
    page.releaseTarget.value=text;
    await page.checkRelease.onclick();
    assert.match(page.releaseStatus.textContent,/未发送查询/);
  }
  page.releaseTarget.value=target;
  const lookup=page.checkRelease.onclick();
  page.releaseTarget.value=target.slice(0,-1)+"f";
  page.releaseTarget.oninput();
  done(history("timed_out"));
  await lookup;
  assert.match(page.releaseStatus.textContent,/目标已更改/);
  await page.checkRelease.onclick();
  assert.match(page.releaseStatus.textContent,/查不到该版本/);
  assert.doesNotMatch(page.releaseStatus.textContent,/已回退|超时/);
  assert.deepEqual(page.calls,Array(3).fill("updateStatus"));
});

test("a read started before a newer submission cannot clear that submission",async()=>{
  let done;
  const slow=new Promise(resolve=>{done=resolve});
  const page=await control({reads:[receipt,slow,history("rejected")]});
  const lookup=page.checkRelease.onclick();
  page.storage.set("studio.release.personal",target);
  done(pending);
  await lookup;
  assert.deepEqual([...page.storage],[["studio.release.personal",target]]);
  assert.equal(page.stage.disabled,true);
  assert.equal(page.dismissStage.hidden,true);
  await page.checkRelease.onclick();
  assert.deepEqual([...page.storage],[[watchKey,target]]);
  assert.match(page.stageNote.textContent,/已回退/);
});

test("failed tracking storage never resurrects the previous watched version in this page",async()=>{
  const storage=new Map([[watchKey,commit]]);
  const set=storage.set.bind(storage);
  storage.set=(k,v)=>{
    if(k===watchKey)throw Error("quota");
    set(k,v);
  };
  const page=await control({storage,reads:[receipt,pending,history("rejected")]});
  await page.stage.onclick();
  await page.checkRelease.onclick();
  assert.ok(page.stageNote.textContent.includes(target));
  assert.match(page.stageNote.textContent,/已回退.*无法保存提示/);
  assert.ok(!page.stageNote.textContent.includes(commit));
  await page.stage.onclick();
  assert.equal(page.calls.filter(v=>v==="updateStage").length,1);
});

test("a failed follow write keeps the new exact ID across reload until storage recovers",async()=>{
  const slot="studio.release.personal";
  const storage=new Map([[watchKey,commit]]);
  const write=storage.set.bind(storage);
  storage.set=(k,v)=>{
    if(k===watchKey)throw Error("quota");
    return write(k,v);
  };
  const first=await control({storage,reads:[receipt,pending]});
  await first.stage.onclick();
  assert.equal(first.calls.filter(x=>x==="updateStage").length,1);
  assert.equal(storage.get(slot),target);
  assert.equal(first.stage.disabled,true);
  const again=await control({storage,reads:[history("rejected"),history("rejected")]});
  assert.match(again.stageNote.textContent,/已回退/);
  assert.ok(again.stageNote.textContent.includes(target));
  assert.ok(!again.stageNote.textContent.includes(commit));
  assert.equal(again.dismissStage.hidden,true);
  assert.equal(again.stage.disabled,true);
  storage.set=write;
  await again.checkRelease.onclick();
  assert.deepEqual([...storage],[[watchKey,target]]);
  assert.equal(again.stage.disabled,false);
  const final=await control({storage,reads:[receipt]});
  assert.ok(final.stageNote.textContent.includes(target));
  assert.ok(!final.stageNote.textContent.includes(commit));
  await final.stage.onclick();
  assert.ok(!again.calls.includes("updateStage")&&!final.calls.includes("updateStage"));
});

test("read back the exact tracking ID before clearing a same-prefix submission",async()=>{
  const slot="studio.release.personal";
  const prior=target.slice(0,-1)+"3";
  const storage=new Map([[watchKey,prior]]);
  const write=storage.set.bind(storage);
  storage.set=(k,v)=>k===watchKey?storage:write(k,v);
  const page=await control({storage,reads:[receipt,pending]});
  await page.stage.onclick();
  assert.equal(storage.get(slot),target);
  assert.equal(storage.get(watchKey),prior);
  assert.match(page.stageNote.textContent,/已保留原编号/);
  storage.set=write;
  const reload=await control({storage,reads:[receipt,pending]});
  assert.ok(reload.stageNote.textContent.includes(target));
  assert.ok(!reload.stageNote.textContent.includes(prior));
  await reload.stage.onclick();
  assert.equal(reload.stage.disabled,true);
  assert.ok(!reload.calls.includes("updateStage"));
  await reload.checkRelease.onclick();
  assert.deepEqual([...storage],[[watchKey,target]]);
  assert.equal(reload.stage.disabled,false);
});
