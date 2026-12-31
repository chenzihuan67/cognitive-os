import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("../cognitive_os/studio.js",import.meta.url),"utf8");
const selection=source.slice(source.indexOf("function residency("),source.indexOf("function populate("));
const scans=source.slice(source.indexOf("function deviceInfo("),source.indexOf('bind($("scan")'));
const pin="a".repeat(64), model={name:"demo",digest:pin};
const live={digest:pin,bytes:0};

test("detail reads stay with the requested view, selection and approval",async()=>{
  const code=source.slice(source.indexOf('bind($("inspect"),'),source.indexOf('// The local terminal owns'));
  for(const scenario of ["normal","answer","closed","reselected","stale","locked","project","failure","late failure"]){
    const selected={...model,approval_version:"1".repeat(64)}, panel={open:false}, inspect={};
    const reports=new WeakMap(),dialogs=[],requests=[];
    const context=vm.createContext({selected,revision:0,inspection:0,receiptEpoch:0,change:0,kind:"text",
      remote:"personal",locked:false,catalogBusy:false,device:{},reported:reports,queueUpdates:[],
      $:id=>({panel,inspect})[id],bind:(el,fn)=>el.action=fn,controls(){},engineChoice:()=>true,
      capabilities:()=>["completion"],capabilityLabel:()=>"",modal:title=>dialogs.push(title),el(){},details(){},
      async api(action,args){
        requests.push([action,JSON.parse(JSON.stringify(args))]);
        if(scenario.includes("failure"))throw Error("synthetic read failure");
        return selected;
      }});
    vm.runInContext(code,context);
    const done=inspect.action();
    if(["answer","late failure","closed"].includes(scenario)){
      ++context.receiptEpoch;panel.open=scenario!=="closed";
    }
    if(scenario==="reselected")context.inspection+=2;
    if(scenario==="project")++context.revision;
    if(scenario==="locked")context.locked=true;
    if(scenario==="stale")context.device.catalogStale=true;
    if(scenario==="failure")await assert.rejects(done,/synthetic read failure/);else await done;
    assert.deepEqual(dialogs,scenario==="normal"?[model.name]:[],scenario);
    if(scenario.includes("failure"))assert.equal(reports.get(selected),"failed");
    else assert.deepEqual(reports.get(selected),["completion"]);
    assert.deepEqual(requests,[["describe",{kind:"text",name:model.name,pin,approval_version:selected.approval_version}]]);
  }
});

function page(loaded,remote){
  const nodes=new Map(), $=key=>{
    if(!nodes.has(key))nodes.set(key,{classList:{toggle(){}}});
    return nodes.get(key);
  };
  const ctx=vm.createContext({$,remote,kind:"unload",needsModel:()=>true,populate(){},
    chatEnabled:false,resetChat(){},enableChat(){},renderChat(){},
    probeSeq:0,appliedProbe:0,visit:0,localPending:{deviceCheck:()=>""},drafts:new Map(),edits:new Map(),
    device:{models:[model],loaded,gpu:{devices:[{memory_free_mib:9000}]}},
    memory:n=>String(n??"未知"),api:async()=>{throw Error("offline")}});
  vm.runInContext('let lastScan="", scanning;\n'+selection+scans,ctx);
  return ctx;
}
function projectSession(){
  const a="a".repeat(32),b="b".repeat(32),c="c".repeat(32);
  const data=(closed=0)=>({projects:[{id:a,closed,title:"one"},{id:b,closed:0,title:"two"}],tasks:[],events:[]});
  const ctx=page({},false),nodes=ctx.$;
  Object.assign(ctx,{state:data(),pid:a,selected:model,kind:"text",revision:1,change:1,
    syncSeq:0,displayedSeq:1,creating:false,creatingRequest:false,installSeenAt:-1,receiptWatch:null,localPending:null,
    sessionStorage:{},memoryReturn:null,reselect:false,inspection:0,view:"studio",locked:false,
    confirm:()=>true,modelAccess(){},modelSections(){},stopReceipt(){},leaveReview(){},draw(){},laneBlock:()=>false,
    bind:(node,fn)=>{node.onclick=fn},tell:v=>ctx.message=v,problem:e=>{throw e},
    navigate:next=>{ctx.view=next;ctx.navigated=ctx.pid},updateCounter(){},el:()=>({}),
    fill(){for(const id of ["source","license","minimum"])nodes(id).value=""},
    remember:()=>{},document:{querySelectorAll:()=>[]}});
  for(const id of ["input","pin","source","license","minimum","file","xlNegative","xlStrength","model"]){
    nodes(id).value="private draft";
  }
  nodes("file").files=[{}];
  nodes("connection").replaceChildren=()=>{};
  nodes("managedName").dataset={asset:"file-id"};
  nodes("xlLora").replaceChildren=()=>{};
  nodes("title").value="new";nodes("title").reportValidity=()=>true;nodes("input").focus=()=>{};
  nodes("welcome").hidden=false;
  ctx.drafts.set(a+"text",{text:"draft",kind:"text",selected:model});
  ctx.drafts.set(b+"text",{text:"keep",kind:"text",selected:model});
  ctx.edits.set(JSON.stringify([a,"text","one"]),{source:"draft"});
  ctx.edits.set(JSON.stringify([b,"text","two"]),{source:"keep"});
  ctx.project=()=>ctx.state.projects.find(p=>p.id===ctx.pid);
  vm.runInContext(source.slice(source.indexOf("function switchTo("),source.indexOf("function projectList("))+
    source.slice(source.indexOf('$("newProject").onclick='),source.indexOf('bind($("refresh"),')),ctx);
  const submit=()=>nodes("projectForm").onsubmit({preventDefault(){}});
  return {ctx,a,b,c,data,nodes,submit};
}

test("failed project preference storage never separates the editor from its project",()=>{
  const {ctx,b}=projectSession();
  Object.defineProperty(ctx.sessionStorage,"project",{set(){throw Error("quota")}});
  ctx.switchTo(b);
  assert.equal(ctx.navigated,b);
  assert.equal(ctx.pid,b);
});

test("confirmed closure retires only that project before a failed refresh",async()=>{
  for(const switched of [false,true]){
    const {ctx,a,b,nodes}=projectSession();
    const calls=[];
    ctx.api=async act=>{
      calls.push(act);
      if(act==="close"){
        if(switched)ctx.switchTo(b);
        return null;
      }
      throw Error("offline");
    };
    await nodes("close").onclick();
    assert.equal(ctx.state.projects[0].closed,1);
    assert.equal(ctx.drafts.size,1);
    assert.equal(ctx.drafts.get(b+"text").text,"keep");
    assert.deepEqual([...ctx.edits.values()],[{source:"keep"}]);
    for(const id of ["input","pin","file","source","license","minimum","xlNegative"])
      assert.equal(nodes(id).value,switched?"private draft":"",id);
    assert.equal(ctx.selected,switched?model:null);
    assert.equal(ctx.pid,switched?b:a);
    assert.deepEqual(calls,["close","snapshot"]);
    assert.match(ctx.message,/已结项/);
  }
});

test("a fresh snapshot retires externally closed drafts, but a refusal never discards one",async()=>{
  const {ctx,a,b,nodes,data}=projectSession();
  ctx.api=async action=>{
    if(action==="close")throw Object.assign(Error("refused"),{refused:true});
    return data();
  };
  await assert.rejects(nodes("close").onclick(),/refused/);
  assert.equal(ctx.drafts.size,2);
  assert.equal(nodes("input").value,"private draft");
  ctx.api=async()=>data(1);
  await ctx.refresh();
  assert(!ctx.drafts.has(a+"text"));
  assert(ctx.drafts.has(b+"text"));
  assert.equal(ctx.edits.size,1);
  assert.equal(nodes("input").value,"");
});

test("late creation snapshots cannot undo closure, take over another draft or clear a new title",async()=>{
  for(const mode of ["fresh","older","switch","edit","title","cancel"]){
    const {ctx,a,b,c,nodes,data,submit}=projectSession();
    let release;
    const created=data();
    created.projects.push({id:c,title:"new",closed:0});
    ctx.api=async act=>act==="project"?c:new Promise(resolve=>{release=resolve});
    const creating=submit();
    await new Promise(resolve=>setImmediate(resolve));
    if(mode==="older"){ctx.api=async()=>data(1);await ctx.refresh()}
    if(mode==="switch")ctx.switchTo(b);
    if(mode==="edit")ctx.change++;
    if(mode==="title")nodes("title").value="later";
    if(mode==="cancel")nodes("cancelCreate").onclick();
    release(created);await creating;
    assert.equal(ctx.pid,mode==="fresh"?c:mode==="switch"?b:a,mode);
    assert.equal(ctx.state.projects[0].closed,Number(mode==="older"));
    if(mode==="title")assert.equal(nodes("title").value,"later");
    if(mode==="fresh")assert.equal(nodes("title").value,"");
  }
});

test("changing project or closing it stops a file read before registration and holds a late registration",async()=>{
  for(const role of [false,"personal"])for(const kind of ["video","report","image","comfy","import"]){
    for(const edit of ["none","switch","close","late"]){
      if(["image","comfy","import"].includes(kind)&&edit==="switch")continue;
      const {app,calls}=registeringComposer(kind,role);
      app.needsModel=k=>["image","comfy"].includes(k);
      app.$("grant").hidden=["report","video"].includes(kind);
      app.$("pin").value="a".repeat(64);
      app.$("managedName").dataset={};
      app.$("minimum").value="4096";
      const file=["video","report"].includes(kind);
      if(file)app.$("file").files=[{size:1,arrayBuffer:async()=>new ArrayBuffer(1)}];
      if(edit==="late"){
        const original=app.api;
        app.api=async(...args)=>{const id=await original(...args);app.pid="other";return id};
      }
      const done=app.submit(true);
      if(edit==="switch")app.pid="other";
      if(edit==="close")app.project=()=>({closed:1});
      if(file&&["switch","close"].includes(edit))await assert.rejects(done,/未登记/);
      else await done;
      assert.equal(calls.some(([name])=>name==="run"),edit==="none",kind+" "+edit);
      assert.equal(calls.filter(([name])=>name==="submit").length,Number(!file||["none","late"].includes(edit)));
    }
  }
});

function registeringComposer(kind,remote){
  const app=page({},remote),calls=[],notices=[];
  Object.assign(app,{kind,TextEncoder,Uint8Array,btoa,crypto:{randomUUID:()=>"0".repeat(32)},confirm:()=>true,
    pid:"p",selected:model,labels:{[kind]:kind},change:1,project:()=>({closed:0}),state:{tasks:[]},sending:false,
    controls(){},laneBlock:()=>false,choices:()=>[model],catalogBusy:false,catalogDue:false,
    uniqueModels:()=>[model],supports:()=>true,fields:()=>({source:app.$("source").value,license_note:app.$("license").value}),
    ready:()=>true,queueResources:()=>"",pendingLoads:()=>[],pendingUnloads:()=>[],queueNotice:()=>"",
    requireVisit(){},localPending:remote?null:{begin:()=>done=>calls.push(["ack",done]),match:()=>true},
    api:async(action,args)=>{
      calls.push([action,args.name,args.minimum]);
      app.state.tasks.push({id:args.request,project:args.project,state:"queued"});
      return args.request;
    },refresh:async()=>calls.push(["read"]),tell:v=>notices.push(v),
    run:async id=>calls.push(["run",id])});
  app.$("file").files=[];app.$("input").value="question";app.$("grant").hidden=kind==="unload";
  app.$("editor").hidden=kind!=="text";
  for(const [k,v] of Object.entries({source:"fixture",license:"terms",minimum:"4096"}))app.$(k).value=v;
  vm.runInContext(source.slice(source.indexOf("async function submit(now)"),source.indexOf('bind($("queue"),')),app);
  return {app,calls,notices};
}
for(const kind of ["text","load","unload"]){
  test(kind+" registration cannot authorize a changed composer in the owner or private workbench",async()=>{
    for(const role of [false,"personal"]){
      const edits=["none","draft","project","model","return","route","same",
        ...(kind==="unload"?[]:["minimum","license","source"])];
      for(const edit of edits){
        const {app,calls,notices}=registeringComposer(kind,role);
        const done=app.submit(true);
        assert.equal(calls[0]?.[0],"submit");
        if(edit==="project")app.pid="elsewhere";
        if(edit==="model")app.selected={...model,digest:"c".repeat(64)};
        if(edit==="same")app.selected={...model};
        if(edit==="draft"||edit==="return")app.change++;
        if(edit==="route")app.kind="report";
        if(["minimum","source","license"].includes(edit))app.$(edit).value="8192";
        await done;
        const run=["none","same"].includes(edit);
        assert.equal(calls.some(([k])=>k==="run"),run,edit);
        assert.equal(calls.filter(([k])=>k==="submit").length,1);
        if(!role)assert.deepEqual(calls.filter(([k])=>k==="ack"),[["ack",true]]);
        if(!run){
          assert.ok(calls.some(([k])=>k==="read"));
          assert.match(notices.at(-1),/已登记 .*未请求执行/);
        }
        assert.equal(app.sending,false);
      }
    }
  });
}
function followUpPanel({catalog=[model],draft="",bytes=12,remote=false,terms={}}={}){
  const app=page({},remote),task={id:"t",project:"p",state:"accepted",spec:{kind:"text",name:"demo",pin,model,minimum:4096}};
  Object.assign(task.spec,terms);
  function el(tag,textContent=""){
    return {tag,textContent,isConnected:true,children:[],append(...kids){this.children.push(...kids)},
      setAttribute(){},scrollIntoView(){},focus(){},querySelector(){return null}};
  }
  const buttons={},panel=app.$("panel");
  panel.open=true;
  Object.assign(app.$("preview"),el("div"));
  Object.assign(app.$("decisions"),el("div"));
  Object.assign(app,{el,button:(title,click)=>buttons[title]={click},details:()=>el("details"),
    project:()=>({closed:0}),pid:"p",showingReply:task,locked:false,sending:false,
    state:{tasks:[task]},currentReply:t=>t===task,localPending:{held:()=>false,deviceCheck:()=>""},
    TextEncoder,TextDecoder,crypto:{randomUUID:()=>"a".repeat(32)},localChoice:null,
    own:()=>app.state.tasks.filter(r=>r.project===app.pid),syncSeq:0,displayedSeq:0,
    updateFollowUp:null});
  app.device.gpu.status="ok";
  app.device.models=catalog;
  vm.runInContext(source.slice(source.indexOf("function checkedResident("),source.indexOf("async function returnQuestion(")),app);
  vm.runInContext(source.slice(source.indexOf("function laneBlock("),source.indexOf("function queueActionNotice(")),app);
  vm.runInContext(source.slice(source.indexOf("function offerFollowUp("),source.indexOf("async function show(")),app);
  app.offerFollowUp(task,draft,bytes);
  return {app,buttons,question:app.$("preview").children[0]?.children[2],
    warning:app.$("decisions").children.at(-1)};
}
test("an old answer without a verified threshold stays readable but cannot start another operation",async()=>{
  for(const minimum of [undefined,null,"4096",0,-1,1.2,true,2**53]){
    const {app,buttons,question,warning}=followUpPanel({terms:{minimum},draft:"保留草稿"});
    assert.equal(question.value,"保留草稿");
    assert.match(warning.textContent,/原单最低空闲显存未核实.*原回答仍可查看和下载/);
    const info=app.$("preview").children[0].children[3].textContent;
    assert.match(info,/显存门槛未核实/);
    assert.doesNotMatch(info,/MiB|undefined|null/);
    assert.equal(buttons["刷新原模型状态"].hidden,true);
    assert.equal(buttons["核对并卸载驻留模型"].hidden,true);
    for(const key of ["仅排队","授权并追问"]){
      assert.equal(buttons[key].disabled,true);
      await assert.rejects(buttons[key].click(),/原单最低空闲显存未核实/);
    }
  }
});
test("accepted answers in the local viewer never offer a different model for follow-up",async()=>{
  for(const catalog of [[],[model,model],[{...model,digest:"b".repeat(64)}],[{...model,studio_origin:"unverified"}],
      [{...model,file_hold:true}],[{...model,import_hold:true}]]){
    const {buttons,warning,question}=followUpPanel({catalog});
    assert.match(warning.textContent,/暂不能追问/);
    assert.equal(question.readOnly,true);
    for(const label of ["引用回答追问","仅排队","授权并追问"])assert.equal(buttons[label].disabled,true);
    await assert.rejects(buttons["仅排队"].click(),/未核实|原任务的模型版本/);
  }
  for(const remote of ["test","personal"])assert.deepEqual(followUpPanel({remote}).buttons,{});
  const big=followUpPanel({bytes:65537});
  assert.match(big.warning.textContent,/64 KiB/);
  assert.equal(big.buttons["刷新原模型状态"].hidden,true);
  assert.equal(followUpPanel({bytes:65536}).buttons["引用回答追问"].disabled,false);
});
test("a recovered question stays readable through a failed check and is never automatically sent",async()=>{
  const {app,buttons,question,warning}=followUpPanel({catalog:[],draft:"未发"});
  assert.equal(question.value,"未发");
  const refresh=buttons["刷新原模型状态"];
  const calls=[];
  app.api=async action=>{calls.push(action);throw Error("offline")};
  await refresh.click();
  assert.match(warning.textContent,/设备状态未核实/);
  let finish;
  app.api=action=>{calls.push(action);return new Promise(r=>{finish=r})};
  const pending=refresh.click();
  assert.equal(refresh.disabled,true);
  await refresh.click();
  assert.equal(buttons["仅排队"].disabled,true);
  finish({models:[model],loaded:{},gpu:{status:"ok",devices:[{memory_free_mib:8192}]}});
  await pending;
  assert.equal(refresh.hidden,true);
  assert.equal(warning.hidden,true);
  assert.equal(buttons["授权并追问"].disabled,false);
  assert.equal(question.readOnly,false);
  assert.equal(question.value,"未发");
  assert.deepEqual(calls,["diagnostics","diagnostics"]);
  for(const capabilities of [["embedding"],"failed","reading"]){
    app.cap=capabilities;
    vm.runInContext("reported.set(device.models[0],cap)",app);
    app.updateFollowUp();
    assert.equal(buttons["仅排队"].disabled,true);
    assert.equal(question.readOnly,true);
    assert.match(warning.textContent,/模型详情/);
  }
  assert.equal(question.value,"未发");
});
test("a follow-up with resource contention can be edited and explicitly queued but never auto-sent",async()=>{
  for(const issue of ["low","unknown","other","busy"]){
    const {app,buttons,question,warning}=followUpPanel({draft:"只在本机"});
    const calls=[];
    if(issue==="low")app.device.gpu.devices[0].memory_free_mib=1;
    if(issue==="unknown")app.device.gpu.status="unknown";
    if(issue==="other")app.device.loaded={other:live};
    if(issue==="busy")app.state.install_hold="model_install_pending";
    app.refresh=async()=>{calls.push("refresh");app.state.install_hold=null};
    app.api=async action=>{calls.push(action);return {models:[model],loaded:{},
      gpu:{status:"ok",devices:[{memory_free_mib:8192}]}}};
    app.sendPrepared=async now=>calls.push(now?"run":"queue");
    app.updateFollowUp();
    assert.equal(question.readOnly,false);
    assert.equal(buttons["引用回答追问"].disabled,false);
    assert.equal(buttons["授权并追问"].disabled,true);
    assert.equal(buttons["仅排队"].disabled,false);
    assert.match(warning.textContent,/仅排队/);
    assert.doesNotMatch(warning.textContent,/只在本机/);
    await assert.rejects(buttons["授权并追问"].click(),/未登记/);
    assert.equal(buttons["刷新原模型状态"].hidden,false);
    await buttons["刷新原模型状态"].click();
    assert.equal(buttons["授权并追问"].disabled,false);
    assert.equal(question.value,"只在本机");
    assert.deepEqual(calls,issue==="busy"?["refresh","diagnostics"]:["diagnostics"]);
    app.device.loaded=null;
    await buttons["仅排队"].click();
    assert.equal(calls.at(-1),"queue");
  }
});
test("a changed grant during a follow-up probe blocks even queue-only without losing text",async()=>{
  const {app,buttons,question}=followUpPanel({draft:"保留"});
  app.showingReply.approval_version="first";
  app.api=async()=>({models:[{...model,approval_version:"second"}],loaded:{}});
  await buttons["刷新原模型状态"].click();
  assert.equal(question.value,"保留");
  assert.equal(question.readOnly,true);
  assert.equal(buttons["仅排队"].disabled,true);
  await assert.rejects(buttons["仅排队"].click(),/许可已变化/);
});
function competingModel(){
  const target={...model,studio_origin:"verified"};
  const resident={name:"other",digest:"b".repeat(64),studio_origin:"existing"};
  const panel=followUpPanel({draft:"未发追问",catalog:[target,resident]});
  const {app,buttons}=panel,calls=[];
  const release=buttons["核对并卸载驻留模型"];
  app.device.loaded={other:{digest:resident.digest,bytes:400}};
  app.refresh=async()=>{app.displayedSeq=++app.syncSeq};
  app.confirm=s=>{calls.push(["confirm",s]);return true};
  app.scan=async()=>{app.device.models=app.device.models.map(m=>({...m}))};
  app.localPending.match=(tasks,project,id)=>tasks.find(t=>t.project===project&&t.id===id);
  app.sendPrepared=async(now,args,start,data,m,ref)=>{
    assert.equal(now,false);
    assert.equal(data.length,0);
    assert.equal(ref,undefined);
    assert.equal(args.answer_reference,undefined);
    assert.equal(args.kind,"unload");
    assert.equal(args.pin,resident.digest);
    assert.equal(args.name,resident.name);
    assert.doesNotMatch(JSON.stringify(args),/未发追问/);
    calls.push(["submit",args.request]);
    app.state.tasks.push({id:args.request,project:"p",state:"queued",spec:{...args,model:{...m}}});
  };
  app.executeQueued=async row=>{calls.push(["run",row.id]);row.state="review";app.device.loaded={}};
  app.api=async(action,args)=>{calls.push([action,args.ident]);return "receipt"};
  app.checkedReply=async(row,data)=>{assert.equal(data,"receipt");return new TextEncoder().encode("ok")};
  app.unloadSummary=(text,name)=>{assert.equal(name,resident.name);return text};
  app.updateFollowUp();
  return {...panel,release,calls,target,resident};
}
test("owner confirms a separate empty release and only then chooses whether to send the follow-up",async()=>{
  const {app,release,calls,question,buttons,resident}=competingModel();
  assert.equal(release.hidden,false);
  const one=release.click();
  assert.equal(buttons["仅排队"].disabled,true);
  await release.click();
  await one;
  await release.click();
  assert.match(calls[0][1],new RegExp(resident.digest));
  assert.deepEqual(calls.map(r=>r[0]),["confirm","submit","run","result"]);
  assert.ok(calls.slice(1).every(r=>r[1]==="a".repeat(32)));
  assert.equal(question.value,"未发追问");
  assert.equal(question.readOnly,false);
  assert.equal(buttons["授权并追问"].disabled,false);
  assert.equal(app.$("panel").open,true);
});
test("same-version release uses the answer threshold, never the composer or a similarly named version",async()=>{
  const {app,release,calls,question}=competingModel();
  app.device.loaded={demo:{digest:pin,bytes:100}};
  app.device.gpu.devices[0].memory_free_mib=4096;
  app.$("minimum").value="10000";
  app.updateFollowUp();
  assert.equal(release.hidden,true);
  await release.click();
  assert.deepEqual(calls,[]);
  app.device.gpu.devices[0].memory_free_mib=4095;
  app.updateFollowUp();
  assert.equal(release.hidden,false);
  app.confirm=s=>{calls.push(s);return false};
  await release.click();
  assert.equal(calls.length,1);
  assert.match(calls[0],new RegExp(pin));
  assert.equal(question.value,"未发追问");
  app.device.loaded.demo.digest="c".repeat(64);
  app.updateFollowUp();
  assert.equal(release.hidden,true);
});
test("local follow-up requires fresh, sole and checked residency before confirmation",async()=>{
  for(const change of [
    ({app})=>app.device.loaded.other.bytes=0,
    ({app})=>app.device.gpu.status="unknown",
    ({app})=>app.device.loaded.second=live,
    ({app})=>app.device.catalog_incomplete=true,
    ({app})=>app.device.loaded.other.digest=pin,
    ({target})=>target.file_hold=true,
    ({resident})=>resident.studio_origin="unverified",
    ({resident})=>resident.import_hold=true,
    ({app})=>app.localPending.held=()=>true,
    ({app})=>app.$("panel").open=false,
    ({app})=>app.state.install_hold="model_install_pending",
    ({app,resident})=>app.state.tasks.push({project:"p",state:"queued",
      spec:{kind:"unload",name:resident.name,pin:resident.digest}}),
  ]){
    const x=competingModel();
    change(x);
    await x.release.click();
    assert.deepEqual(x.calls,[]);
    assert.equal(x.question.value,"未发追问");
  }
});
test("no unasked execution after cancel, stale identity, pending receipt, or competing request",async()=>{
  for(const when of ["cancel","refresh","before","after","close","grant","duplicate","lost"]){
    const {app,release,calls,question}=competingModel();
    if(when==="cancel")app.confirm=()=>false;
    if(when==="refresh")app.refresh=async()=>{};
    const scan=app.scan;
    app.scan=async()=>{
      await scan();
      if((when==="before"&&!calls.length)||(when==="after"&&calls.length))
        app.device.models[1].release_version="new";
    };
    const send=app.sendPrepared;
    app.sendPrepared=async(...args)=>{
      await send(...args);
      if(when==="close")app.$("panel").open=false;
      if(when==="grant")app.state.tasks[1].spec.model_grant="test";
      if(when==="duplicate")app.state.tasks.push({...app.state.tasks[1],id:"b".repeat(32)});
      if(when==="lost")throw Error("回执中断");
    };
    if(when==="lost")await assert.rejects(release.click(),/回执中断/);
    else await release.click();
    if(["refresh","cancel","before"].includes(when))assert.deepEqual(calls,[]);
    else{
      await release.click();
      assert.deepEqual(calls.map(x=>x[0]),["confirm","submit"]);
    }
    assert.equal(question.value,"未发追问");
  }
});
test("clearing a lost release requires the matching observation and a separate confirmation",()=>{
  const pid="1".repeat(32),id="2".repeat(32);
  const makeReceipt=source.slice(source.indexOf("function localTaskReceipts()"),source.indexOf("const localPending="));
  for(const [op,status,allowed] of [
    ["submit","queued",true],["run","queued",false],["run","unknown",false],
    ["submit","running",false],["run","review",true],["run","accepted",true],["run","failed",false]
  ]){
    const task={id,project:pid,revoked:0,state:status,spec:{kind:"unload",request:id,project:pid}};
    let count=0;
    const ctx=vm.createContext({pid,syncSeq:1,state:{tasks:[task]},queueNotice:()=>"",
      names:{[status]:status},confirm:()=>++count>1,draw(){}});
    const ledger=vm.runInContext(makeReceipt+";localTaskReceipts()",ctx);
    ledger.begin(pid,id,op)(false);
    assert.throws(()=>ledger.acknowledgeRelease(task,""),/不能确认/);
    ledger.observe(2,[task]);
    assert.throws(()=>ledger.acknowledgeRelease({...task},""),/不能确认/);
    ctx.state.tasks.push({...task});
    assert.throws(()=>ledger.acknowledgeRelease(task,""),/不能确认/);
    ctx.state.tasks.pop();
    if(allowed){
      assert.equal(ledger.acknowledgeRelease(task,""),false);
      assert.equal(ledger.held(pid,id),true);
      assert.equal(ledger.acknowledgeRelease(task,""),true);
    }else assert.throws(()=>ledger.acknowledgeRelease(task,""),/不能确认/);
    assert.equal(count,allowed?2:0);
    assert.equal(ledger.held(pid,id),!allowed);
  }
});
test("lost submission can reconcile an exact queued version without running or re-registering it",async()=>{
  const {app,release,buttons,calls,question}=competingModel();
  const submit=app.sendPrepared;
  let held=false;
  app.sendPrepared=async(...args)=>{await submit(...args);held=true;throw Error("登记回执中断")};
  app.localPending.held=()=>held;
  app.localPending.acknowledgeRelease=(task,note)=>{
    assert.equal(task.state,"queued");
    assert.match(note,/仍在排队/);
    held=false;
    return true;
  };
  await assert.rejects(release.click(),/登记回执中断/);
  const retry=buttons["核对本次卸载回执"];
  const spec=app.state.tasks[1].spec;
  spec.model.digest="d".repeat(64);
  await assert.rejects(retry.click(),/待核实/);
  assert.equal(held,true);
  spec.model.digest=spec.pin;
  await retry.click();
  assert.equal(held,false);
  assert.equal(question.value,"未发追问");
  assert.equal(retry.hidden,true);
  assert.equal(buttons["授权并追问"].disabled,true);
  assert.equal(buttons["仅排队"].disabled,false);
  assert.deepEqual(calls.map(r=>r[0]),["confirm","submit"]);
});
test("a refused release from an answer does not leave a nonexistent unload to reconcile",async()=>{
  for(const flag of ["modelNotRegistered","unloadPending"]){
    const {app,buttons,release,calls,question,resident}=competingModel();
    const attempt=app.sendPrepared;
    let row;
    app.sendPrepared=async(now,args,start,data,m)=>{
      row=m;
      throw Object.assign(Error("拒绝登记"),{[flag]:true});
    };
    await assert.rejects(release.click(),/拒绝登记/);
    assert.equal(buttons["核对本次卸载回执"].hidden,true);
    assert.equal(row,app.device.models.find(m=>m.name===resident.name));
    assert.notEqual(row,resident);
    assert.equal(question.value,"未发追问");
    assert.deepEqual(calls.map(c=>c[0]),["confirm"]);
    app.sendPrepared=attempt;
    await buttons["刷新原模型状态"].click();
    assert.equal(release.hidden,false);
    assert.deepEqual(calls.map(c=>c[0]),["confirm"]);
    await release.click();
    assert.deepEqual(calls.map(c=>c[0]),["confirm","confirm","submit","run","result"]);
    assert.equal(question.value,"未发追问");
  }
});
test("lost run response needs a matching verified result, never reruns the release",async()=>{
  const {app,buttons,release,calls,question}=competingModel();
  const real=app.executeQueued;
  let held=false;
  app.executeQueued=async row=>{await real(row);held=true;throw Error("执行回执中断")};
  app.localPending.held=()=>held;
  app.localPending.acknowledgeRelease=()=>{held=false;return true};
  await assert.rejects(release.click(),/执行回执中断/);
  const retry=buttons["核对本次卸载回执"];
  assert.equal(retry.hidden,false);
  const checked=app.checkedReply;
  app.checkedReply=async()=>{throw Error("结果不匹配")};
  await assert.rejects(retry.click(),/回执未通过核对/);
  assert.ok(held&&buttons["授权并追问"].disabled);
  app.checkedReply=checked;
  const row=app.state.tasks[1],original=row.spec.pin;
  row.spec.pin="0".repeat(64);
  await assert.rejects(retry.click(),/卸载结果/);
  assert.ok(held);
  row.spec.pin=original;
  await retry.click();
  assert.equal(retry.hidden,true);
  assert.equal(held,false);
  assert.equal(question.value,"未发追问");
  await release.click();
  assert.deepEqual(calls.map(c=>c[0]),["confirm","submit","run","result","result"]);
});
test("a late catalog failure after leaving cannot unset the new tab's active scan",async()=>{
  const ctx=page({},true);
  let fail,finish;
  ctx.api=()=>new Promise((resolve,reject)=>{fail=reject});
  const previous=ctx.scan();
  const queued=ctx.scan();
  vm.runInContext("++visit;scanning=null",ctx);
  let reads=0;
  ctx.api=()=>{reads++;return new Promise(resolve=>{finish=resolve})};
  const fresh=ctx.scan();
  fail(Error("departed"));
  await assert.rejects(previous,/departed/);
  await queued;
  assert.equal(ctx.device.catalogStale,undefined);
  const join=ctx.scan(false,false);
  assert.equal(reads,1);
  finish({models:[model],loaded:{}});
  await Promise.all([fresh,join]);
  assert.equal(ctx.appliedProbe,2);
});
test("a vector-only readout blocks generation but keeps exact unload available",()=>{
  const app=page({demo:live});
  app.row=model;
  vm.runInContext('reported.set(row,capabilities(row,{...row,capabilities:["embedding"]}))',app);
  assert.equal(app.supports(model,"completion"),false);
  assert.match(app.capabilityLabel(model),/向量/);
  assert.equal(app.choices()[0],model);
  assert.match(app.capabilityLabel({...model}),/待核对/);
  assert.throws(()=>app.capabilities(model,{...model,digest:"b".repeat(64),capabilities:["completion"]}));
});
test("device scans keep a previous check through an unavailable inventory, never across replacement",async()=>{
  const app=page({demo:live});
  app.row=model;
  vm.runInContext('reported.set(row,["embedding"])',app);
  let models=null;
  app.api=async()=>({models,loaded:{demo:live},gpu:{status:"ok",devices:[{memory_free_mib:9000}]}});
  await app.scan();
  models=[{...model}];
  await app.scan();
  assert.equal(app.supports(models[0],"completion"),false);
  assert.equal(app.supports(models[0],"embedding"),true);
  assert.equal(app.choices().length,1);
  assert.match(app.queueResources({kind:"text",name:"demo",pin}),/模型详情/);
  assert.equal(app.queueResources({kind:"embedding",name:"demo",pin}),"");
  models=[{...model,digest:"d".repeat(64)}];
  await app.scan();
  assert.match(app.capabilityLabel(models[0]),/待核对/);
  models=[{...model}];await app.scan();
  assert.match(app.capabilityLabel(models[0]),/待核对/);
});
test("interrupted inspection holds the new row until explicit recheck",async()=>{
  const app=page({});
  app.row=model;
  vm.runInContext('reported.set(row,"reading")',app);
  app.api=async()=>({models:[{...model}],loaded:{}});
  await app.scan();
  vm.runInContext('reported.set(row,["completion"])',app);
  assert.equal(app.supports(app.device.models[0],"completion"),false);
  assert.match(app.capabilityLabel(app.device.models[0]),/能力未核实/);
  vm.runInContext('reported.set(device.models[0],["completion"])',app);
  assert.ok(app.supports(app.device.models[0],"completion"));
});
const queueGuard=source.slice(source.indexOf("function queueNotice("),source.indexOf("function taskRow("));
function queuedModel(remote=false){
  const ctx=page({},remote);
  const task={id:"a".repeat(32),project:"b".repeat(32),state:"queued"};
  task.spec={kind:"text",name:model.name,pin,model,minimum:4096,request:task.id,project:task.project};
  const calls=[];
  ctx.device.gpu.status="ok";
  Object.assign(ctx,{lastOwnerRun:new Map(),displayedSeq:3,state:{tasks:[task]},pid:task.project,
    remoteTasks:{queueNotice:()=>"",canRun:()=>true,deviceCheck:()=>""},run:(...args)=>calls.push(args)});
  vm.runInContext(queueGuard,ctx);
  return {ctx,task,calls};
}
for(const remote of [false,true]){
  test((remote?"remote":"owner")+" task needs fresh diagnostics after a resource refusal",()=>{
    const {ctx,task,calls}=queuedModel(remote);
    const guard=remote?ctx.remoteTasks:ctx.localPending;
    guard.deviceCheck=(id,readout)=>{
      assert.equal(id,task.id);
      if(remote)assert.equal(readout,ctx.device);
      return "stale";
    };
    assert.throws(()=>ctx.executeQueued(task),/资源冲突/);
    guard.deviceCheck=()=>"updated";
    ctx.device.loaded=null;
    assert.throws(()=>ctx.executeQueued(task),/驻留状态未核实/);
    ctx.device.loaded={};ctx.device.gpu.devices[0].memory_free_mib=null;
    assert.throws(()=>ctx.executeQueued(task),/显存/);
    ctx.device.gpu.devices[0].memory_free_mib=4095;
    assert.throws(()=>ctx.executeQueued(task),/低于/);
    ctx.device.gpu.devices[0].memory_free_mib=4096;
    ctx.executeQueued(task);
    assert.deepEqual(calls,[[task.id,task.project]]);
  });
}
test("a probe started before a busy lane clears cannot certify a later execution",async()=>{
  const ctx=page({},false);
  let finish;
  ctx.api=()=>new Promise(resolve=>{finish=resolve});
  const old=ctx.scan();
  vm.runInContext("lastBusyProbe=probeSeq",ctx);
  ctx.device={models:[model],loaded:null,gpu:null,catalogStale:true};
  finish({models:[model],loaded:{demo:live}});
  await old;
  assert.equal(ctx.appliedProbe,0);
  assert.equal(ctx.device.loaded,null);
  ctx.api=async()=>({models:[model],loaded:{}});
  await ctx.scan();
  assert.equal(ctx.appliedProbe,2);
  assert.equal(ctx.device.catalogStale,undefined);
});
for(const remote of [false,"personal"]){
  test((remote||"owner")+" rejects an old run click while a different visible project holds the GPU",()=>{
    const {ctx,task,calls}=queuedModel(remote);
    ctx.remoteTasks.currentGrant=()=>true;
    const block={project:"c".repeat(32),state:"running",spec:{kind:"import",lane:"gpu"}};
    ctx.state.tasks.push(block);
    assert.equal(ctx.laneBlock("report"),undefined);
    assert.throws(()=>ctx.executeQueued(task),/正在使用/);
    block.revoked=1;block.state="unknown";block.spec={kind:"unload"};
    assert.throws(()=>ctx.executeQueued(task),/尚未确认停止/);
    assert.deepEqual(calls,[]);
    block.spec={kind:"report",lane:"cpu"};
    assert.equal(ctx.laneBlock("video"),block);
    ctx.executeQueued(task);
    assert.deepEqual(calls,[[task.id,task.project]]);
  });
}
test("a pending setup holds even a different model, without changing approval or blocking CPU",()=>{
  const {ctx,task,calls}=queuedModel();
  ctx.state.install_hold="model_install_pending";
  assert.equal(ctx.laneBlock("video"),undefined);
  assert.equal(ctx.laneBlock("report"),undefined);
  assert.equal(ctx.queueActionNotice(task),"");
  assert.throws(()=>ctx.executeQueued(task),/模型中心 → 下载与许可/);
  ctx.state.install_hold="state_unavailable";
  assert.throws(()=>ctx.executeQueued(task),/无法核实模型安装记录/);
  assert.deepEqual(calls,[]);
  delete ctx.state.install_hold;
  ctx.executeQueued(task);
  assert.deepEqual(calls,[[task.id,task.project]]);
});
function warmQueue(){
  const {ctx,task,calls}=queuedModel();
  task.spec.input_hash="c".repeat(64);
  ctx.device.loaded={demo:{...live,bytes:100}};
  ctx.device.gpu.devices[0].memory_free_mib=500;
  Object.assign(ctx,{project:()=>({}),own:()=>ctx.state.tasks.filter(t=>t.project===ctx.pid),
    localChoice:null,locked:false,sending:false,running:new Set(),laneBlock:()=>false,
    navigate:(...args)=>calls.push(args),choose:m=>calls.push(m),$:()=>({focus(){}})});
  ctx.localPending.held=()=>false;
  return {ctx,task,calls};
}
test("owner draft selects only one exact resident with checked provenance, no question in return link",async()=>{
  const {ctx,calls}=warmQueue();
  const first={...model,studio_origin:"existing"},next={name:"next",digest:"f".repeat(64),studio_origin:"verified"};
  const field={value:"未提交",focus(){}};
  Object.assign(ctx,{kind:"text",view:"studio",selected:next,project:()=>({closed:0}),controls(){},
    $:key=>key==="input"?field:{value:"4096",focus(){}}});
  ctx.device.models=[first,next];
  assert.equal(ctx.draftReleaseTarget(),first);
  for(const row of [{studio_origin:"unverified"},{studio_origin:null},{file_hold:true},{import_hold:true}]){
    for(const held of [first,next]){
      const copy={...held};
      Object.assign(held,row);
      assert.equal(ctx.draftReleaseTarget(),undefined);
      assert.throws(()=>ctx.openDraftReclaim(ctx.pid,next,first),/重新核对/);
      for(const k in row)delete held[k];
      Object.assign(held,copy);
    }
  }
  for(const row of [{remote:"personal"},{view:"models"},{sending:true},{selected:{...next}},{locked:true}]){
    const saved=Object.keys(row).map(k=>[k,ctx[k]]);
    Object.assign(ctx,row);
    assert.equal(ctx.draftReleaseTarget(),undefined);
    Object.assign(ctx,Object.fromEntries(saved));
  }
  next.digest=pin;
  assert.equal(ctx.draftReleaseTarget(),undefined);
  next.digest="f".repeat(64);
  ctx.device.loaded.other=live;
  assert.equal(ctx.draftReleaseTarget(),undefined);
  delete ctx.device.loaded.other;
  assert.throws(()=>ctx.openDraftReclaim("other",next,first),/重新核对/);
  ctx.openDraftReclaim(ctx.pid,next,first);
  assert.deepEqual(calls,[["models","unload"],first]);
  const link=vm.runInContext("memoryReturn",ctx);
  assert.doesNotMatch(JSON.stringify(link),/未提交/);
  ctx.kind="unload";
  Object.assign(ctx,{syncSeq:3,refresh:async()=>{ctx.displayedSeq=++ctx.syncSeq},scan:async()=>{}});
  ctx.drafts.set(ctx.pid+"text",{selected:first});
  await assert.rejects(ctx.returnQuestion(link),/草稿/);
  ctx.drafts.set(ctx.pid+"text",{selected:next});
  await ctx.returnQuestion(link);
  assert.deepEqual(calls.slice(2),[["studio","text"]]);
});
test("a release shortcut is for a single, exact, current, memory-using version only",()=>{
  const {ctx,task,calls}=warmQueue();
  assert.equal(ctx.memoryTarget(task),model);
  const exact=ctx.device.loaded;
  for(const row of [null,{}, {demo:live},{alias:exact.demo},{...exact,other:live},
    {demo:{...exact.demo,digest:"b".repeat(64)}},{demo:{...live,bytes:"1"}}]){
    ctx.device.loaded=row;
    assert.equal(ctx.memoryTarget(task),undefined);
    assert.throws(()=>ctx.openReclaim(task,model),/重新核对/);
  }
  ctx.device.loaded=exact;
  ctx.state.tasks.push({...task,id:"4".repeat(32),spec:{...task.spec,kind:"unload"}});
  assert.equal(ctx.pendingUnloads(model).length,1);
  assert.throws(()=>ctx.openReclaim(task,model),/重新核对/);
  ctx.state.tasks.pop();
  ctx.device.models=[{...model}];
  assert.throws(()=>ctx.openReclaim(task,model),/重新核对/);
  ctx.device.models=[model];
  for(const patch of [{revoked:1},{state:"unknown"},{run_hold:"grant_changed"},{approval_version:"expired"}]){
    const old={...task};
    Object.assign(task,patch);
    assert.throws(()=>ctx.openReclaim(task,model),/重新核对/);
    Object.assign(task,old);
    for(const key of Object.keys(patch))if(!(key in old))delete task[key];
  }
  assert.equal(calls.length,0);
  ctx.openReclaim(task,model);
  assert.deepEqual(calls,[["models","unload"],model]);
});
test("return locates the freshly read question only, never runs it or follows changed input",async()=>{
  const {ctx,task,calls}=warmQueue();
  ctx.openReclaim(task,model);
  const bookmark=vm.runInContext("memoryReturn",ctx), copy={...task,spec:{...task.spec}};
  Object.assign(ctx,{syncSeq:3,refresh:async()=>{ctx.state.tasks=[copy];ctx.displayedSeq=++ctx.syncSeq},
    scan:async()=>{ctx.device.loaded={};ctx.device.gpu.devices[0].memory_free_mib=null},
    locateTask:t=>calls.push(t)});
  copy.spec.input_hash="0".repeat(64);
  await assert.rejects(ctx.returnQuestion(bookmark),/变化/);
  copy.spec.input_hash=task.spec.input_hash;
  await ctx.returnQuestion(bookmark);
  assert.equal(calls[2],copy);
  assert.throws(()=>ctx.executeQueued(copy),/显存或驻留状态未核实/);
  ctx.device.gpu.devices[0].memory_free_mib=4096;
  ctx.device.loaded=null;
  assert.throws(()=>ctx.executeQueued(copy),/显存或驻留状态未核实/);
  assert.equal(calls.length,3);
});
test("an owner task needs a read begun after the run even after clearing the receipt notice",()=>{
  const {ctx,task,calls}=queuedModel();
  ctx.lastOwnerRun.set(task.id,4);
  for(const i of [3,4]){
    ctx.displayedSeq=i;
    assert.throws(()=>ctx.executeQueued(task),/先刷新原任务/);
  }
  ctx.displayedSeq=5;
  ctx.executeQueued(task);
  assert.deepEqual(calls,[[task.id,task.project]]);
});
test("a remote task respects the original read guard and retains stronger grant warnings",()=>{
  const {ctx,task,calls}=queuedModel(true);
  ctx.remoteTasks.canRun=(snap,id)=>snap!==ctx.state||id!==task.id;
  assert.throws(()=>ctx.executeQueued(task),/先刷新原任务/);
  ctx.remoteTasks.queueNotice=()=>"许可已变化";
  assert.throws(()=>ctx.executeQueued(task),/许可已变化/);
  assert.equal(calls.length,0);
});
test("a retained button cannot run a replaced, duplicated or out-of-scope card",()=>{
  const {ctx,task,calls}=queuedModel();
  for(const rows of [[{...task}],[task,task],[]]){
    ctx.state.tasks=rows;
    assert.throws(()=>ctx.executeQueued(task),/无法核对/);
  }
  ctx.state.tasks=[task];
  ctx.pid="other";
  assert.throws(()=>ctx.executeQueued(task),/无法核对/);
  ctx.pid=task.project;
  task.spec={...task.spec,request:"d".repeat(32)};
  assert.throws(()=>ctx.executeQueued(task),/无法核对/);
  assert.equal(calls.length,0);
});
for(const kind of ["text","load","embedding"]){
  test(kind+" queue reads the original minimum and exact residency, leaving unload and CPU available",()=>{
    const {ctx,task,calls}=queuedModel();
    task.spec.kind=kind;
    ctx.device.gpu.devices[0].memory_free_mib=4095;
    assert.throws(()=>ctx.executeQueued(task),/4095.*4096/);
    ctx.device.loaded={demo:{...live,digest:"e".repeat(64)}};
    ctx.device.gpu.devices[0].memory_free_mib=4096;
    assert.throws(()=>ctx.executeQueued(task),/版本驻留/);
    ctx.device.loaded={alias:live};
    assert.throws(()=>ctx.executeQueued(task),/版本驻留/);
    ctx.device.loaded={demo:live};
    ctx.device.catalogStale=true;
    assert.throws(()=>ctx.executeQueued(task),/刷新设备/);
    assert.match(ctx.queueResources({...task.spec,kind:"unload"}),/刷新设备/);
    for(const k of ["report","import","video","comfy","image"])
      assert.equal(ctx.queueResources({...task.spec,kind:k}),"");
    ctx.device.catalogStale=false;
    ctx.executeQueued(task);
    assert.deepEqual(calls,[[task.id,task.project]]);
  });
}
for(const remote of [false,true]){
  test("Studio requires the original version at click time, remote="+remote,()=>{
    const {ctx,task,calls}=queuedModel(remote);
    const other={...model,digest:"c".repeat(64)};
    for(const models of [[],[other],[model,other],[{...model,studio_origin:"unverified"}]]){
      ctx.device.models=models;
      assert.throws(()=>ctx.executeQueued(task),/原任务的模型版本/);
      assert.equal(ctx.registeredVersion(task.spec),"登记版本 "+pin.slice(0,12));
    }
    ctx.device.models=[model];
    task.spec.model=other;
    assert.throws(()=>ctx.executeQueued(task),/无法核对/);
    task.spec.model=model;
    assert.equal(calls.length,0);
    ctx.executeQueued(task);
    assert.equal(calls.length,1);
  });
}
for(const role of [false,"personal","test"]){
  test("queued release requires exact residence even on a retained button, role="+role,()=>{
    const {ctx,task,calls}=queuedModel(role);
    task.spec.kind="unload";
    ctx.remoteTasks.currentGrant=()=>true;
    assert.equal(ctx.registeredVersion(task.spec),"登记版本 "+pin.slice(0,12));
    ctx.device.gpu=null;
    for(const rows of [null,{},{other:live},{demo:{digest:"d".repeat(64)}}]){
      ctx.device.loaded=rows;
      assert.throws(()=>ctx.executeQueued(task),/原名称驻留/);
    }
    ctx.device.loaded={demo:live,other:{digest:"c".repeat(64)}};
    for(const rows of [null,[model,model],[{...model,digest:"d".repeat(64)}]]){
      ctx.device.models=rows;
      assert.throws(()=>ctx.executeQueued(task),/原任务的模型版本/);
    }
    const held={...model,studio_origin:"unverified",file_hold:true};
    ctx.device.models=[held];
    if(role==="personal"){
      task.approval_version="original";
      held.release_version="next";
      assert.throws(()=>ctx.executeQueued(task),/许可已变化/);
      held.release_version="original";
      ctx.remoteTasks.currentGrant=()=>false;
      assert.throws(()=>ctx.executeQueued(task),/原任务的模型版本/);
      ctx.remoteTasks.currentGrant=()=>true;
    }
    assert.deepEqual(calls,[]);
    ctx.executeQueued(task);
    assert.deepEqual(calls,[[task.id,task.project]]);
  });
}
test("locate an active warm-up by project, version, grant and registration without resending",()=>{
  const {ctx,task,calls}=queuedModel("personal");
  ctx.own=()=>ctx.state.tasks.filter(t=>t.project===ctx.pid);
  vm.runInContext(source.slice(source.indexOf("function pendingLoads("),source.indexOf("function engineHint(")),ctx);
  const registration={source:"local",license_note:"terms",minimum:"4096"};
  const approved={...model,approval_version:"e".repeat(64)};
  task.approval_version=approved.approval_version;
  Object.assign(task.spec,{source:"local",license_note:"terms",model_grant:"d".repeat(32),kind:"load"});
  const count=()=>ctx.pendingLoads(approved,registration).length;
  for(const state of ["queued","running","unknown","review"]){
    ctx.state.tasks=[{...task,state}];assert.equal(count(),1);
  }
  for(const changes of [{revoked:1},{state:"accepted"},{project:"other"},{run_hold:"grant_changed"},
    {approval_version:"replaced"},...["source","license_note","minimum","kind","name","pin","project","request"]
       .map(field=>({spec:{...task.spec,[field]:"different"}}))]){
    ctx.state.tasks=[{...task,...changes}];assert.equal(count(),0);
  }
  ctx.state.tasks=[task];
  ctx.remote=false;assert.equal(count(),0);
  task.spec.model_grant="owner";assert.equal(ctx.pendingLoads(model,registration).length,1);
  ctx.remote="test";assert.equal(count(),0);
  task.spec.model_grant="existing:test";assert.equal(ctx.pendingLoads(model,registration).length,1);
  assert.deepEqual(calls,[]);
});
test("an unload choice requires the exact visible name and version",()=>{
  for(const [rows,status] of [
    [{demo:live},"exact"], [{demo:{...live,digest:"c".repeat(64)}},"changed"],
    [{renamed:{...live,digest:"sha256:"+pin.toUpperCase()}},"alias"],
    [{renamed:{...live,digest:"b".repeat(64)}},"absent"], [{}, "absent"], [null,"unknown"]]){
    const app=page(rows);
    assert.equal(app.residency(model),status);
    assert.equal(app.choices().length,status==="exact"?1:0);
  }
});
test("filtered occupancy does not claim the whole device is empty",()=>{
  for(const role of ["test","personal"]){
    const app=page({},role);
    for(const text of [app.residents(),app.residents(true),app.residencyLabel("absent")])
      assert.match(text,/可见范围/);
  }
  assert.equal(page({}).residents(),"暂无驻留模型");
});
test("failed refresh clears old memory and disables stale unload choices",async()=>{
  const app=page({demo:live});
  app.deviceInfo();
  assert.equal(app.$("memory").textContent,"9000");
  await assert.rejects(app.scan(),/offline/);
  assert.equal(app.$("memory").textContent,"未知");
  assert.equal(app.$("resident").textContent,"驻留状态未知");
  assert.equal(app.choices().length,0);
  app.api=async()=>({models:[model],loaded:{demo:live}});
  await app.scan();
  assert.equal(app.choices().length,1);
});

test("composer catalogue help never opens ownership actions from a private or test page",()=>{
  const code=source.slice(source.indexOf("function hasChoiceCatalog("),source.indexOf("function controls("))+
    source.slice(source.indexOf('$("reviewChoices").onclick='),source.indexOf('$("managePersonal").onclick='));
  for(const remote of [false,"test","personal"]){
    const app=page({},remote);
    let opens=0;
    app.$("personalModels").click=()=>++opens;
    Object.assign(app,{kind:"text",view:"studio",state:{remote_configurable:true},
      sending:false,laneBlock:()=>false,remoteTasks:{currentGrant:()=>true,choiceGuide:()=>"本机工作台"}});
    vm.runInContext('lastScan="ready";'+code,app);
    app.choiceHelp();
    assert.equal(app.$("choiceGuide").hidden,remote==="test");
    assert.equal(app.$("reviewChoices").hidden,!!remote);
    assert.equal(opens,0);
    app.$("reviewChoices").onclick();
    assert.equal(opens,Number(!remote));
    vm.runInContext("catalogBusy=true",app);
    app.$("reviewChoices").onclick();
    app.choiceHelp();
    assert.ok(app.$("reviewChoices").hidden&&app.$("choiceGuide").hidden);
    vm.runInContext("catalogBusy=false",app);
    for(const change of [{kind:"image"},{kind:"video"},{kind:"unload"},{view:"models"},
      {sending:true},{laneBlock:()=>true},{device:{models:null}},{device:{models:[],catalogStale:true}},
      {device:{models:[],catalog_incomplete:true}},{device:{models:[{...model,file_hold:true}]}},
      {device:{models:[{...model,studio_origin:"unverified"}]}},
      {device:{models:[model,{...model,name:"other"}]}}]){
      const old=Object.fromEntries(Object.keys(change).map(k=>[k,app[k]]));
      Object.assign(app,change);
      app.$("reviewChoices").onclick();
      app.choiceHelp();
      assert.ok(app.$("reviewChoices").hidden&&app.$("choiceGuide").hidden,JSON.stringify(change));
      Object.assign(app,old);
    }
    for(const file_hold of [false,true]){
      app.device.models=[model,{name:"other",digest:"b".repeat(64),studio_origin:"unverified",file_hold}];
      app.choiceHelp();
      assert.ok(app.$("reviewChoices").hidden);
      assert.equal(app.$("choiceGuide").hidden,!!remote);
      if(!remote){
        assert.match(app.$("choiceGuide").textContent,file_hold?/受管引擎.*勿重复下载/:/原许可.*模型管理.*勿重复下载/);
        assert.doesNotMatch(app.$("choiceGuide").textContent,/other/);
      }
      app.$("reviewChoices").onclick();
    }
    app.device.models=[model];
    app.state.remote_configurable=false;
    app.$("reviewChoices").onclick();
    app.choiceHelp();
    assert.ok(app.$("reviewChoices").hidden);
    assert.equal(opens,Number(!remote));
  }
});
test("model management reuses the owner entry only on the configurable local page",()=>{
  const code=source.slice(source.indexOf("function modelAccess("),source.indexOf("function navigate("))+
    source.slice(source.indexOf('$("managePersonal").onclick='),source.indexOf("async function remoteSettings("));
  for(const remote of [undefined,"test","personal"]){
    for(const configurable of [false,true]){
      const app=page({},remote);
      let opens=0;
      app.$("personalModels").click=()=>++opens;
      Object.assign(app,{view:"models",state:{remote_configurable:configurable}});
      vm.runInContext(code,app);
      app.modelAccess();
      const owner=!remote&&configurable;
      assert.equal(app.$("chatModels").hidden,!owner&&remote!=="personal");
      assert.equal(app.$("managePersonal").hidden,!owner);
      if(remote==="personal")assert.match(app.$("chatModelHelp").textContent,/刷新模型列表/);
      assert.equal(opens,0);
      app.$("managePersonal").onclick();
      app.state.remote_configurable=false;
      app.$("managePersonal").onclick();
      app.state.remote_configurable=true;
      app.view="studio";app.modelAccess();
      assert.ok(app.$("chatModels").hidden);
      app.$("managePersonal").onclick();
      assert.equal(opens,Number(owner));
    }
  }
});
const permissions=source.slice(source.indexOf("async function personalModels("),
                               source.indexOf('bind($("personalModels")'));
function owner(){
  const app=page({});
  const item={...model,official_minimum:4096,studio_origin:"verified"};
  const record={name:model.name,label:"Synthetic",current:null,expected:pin,
    installation:null,revision:null,size:12};
  const changes=[];
  let panel;
  function el(tag,textContent=""){
    return {tag,textContent,children:[],isConnected:true,setAttribute(){},
      append(...kids){this.children.push(...kids)},replaceChildren(...kids){this.children=kids}};
  }
  function find(node,tag,text){
    if(node.tag===tag&&node.textContent.includes(text))return node;
    for(const kid of node.children){
      const found=find(kid,tag,text);
      if(found)return found;
    }
  }
  Object.assign(app,{state:{remote_configurable:true,tasks:[]},project:()=>undefined,menu(){},confirm:()=>true,
    syncSeq:3,displayedSeq:3,lastOwnerRun:new Map(),draw(){},refreshBlock:async()=>{},
    el,details:()=>el("details"),button:(title,click)=>({...el("button",title),click}),
    modal:(title,...kids)=>{panel=el("dialog");panel.append(...kids)},
    device:{models:[],loaded:{},install_checks:{demo:"absent"}},next:[item],checks:{demo:"absent"},api:async(action,args)=>{
      if(action==="diagnostics"){
        if(app.next==="offline")throw Error("offline");
        return {models:app.next,loaded:{},install_checks:app.checks};
      }
      assert.equal(action,"remoteOwner");
      if(args.operation==="personalModelStatus")return [{...record}];
      changes.push(args.operation);
      Object.assign(record,{installation:"verified",current:args.approve===false?null:pin,
        recheck:args.approve===false,revision:changes.length.toString(16).padStart(32,"0")});
      throw Error("lost response after commit");
    }});
  vm.runInContext(queueGuard+permissions,app);
  return {app,changes,item,record,button:text=>find(panel,"button",text),
    findText:(tag,text)=>find(panel,tag,text),
    outcome:()=>panel.children[2].hidden?"":panel.children[2].textContent,
    label:()=>find(panel,"small","").textContent,note:()=>panel.children[1].textContent};
}
test("catalog memory guidance uses the exact suggested threshold and measured single GPU only",async()=>{
  const {app,record,findText}=owner();record.suggested_free_mib=20480;
  await app.personalModels();
  assert.ok(findText("small","建议启动前空闲显存 20.0 GiB · 当前显存未核实"));
  app.device.gpu={status:"ok",devices:[{memory_free_mib:16384}]};
  await app.personalModels();
  assert.ok(findText("small","最近检测 16.0 GiB · 低于建议值"));
  app.device.gpu.devices[0].memory_free_mib=22528;
  await app.personalModels();
  assert.ok(findText("small","最近检测 22.0 GiB · 达到建议值"));
  app.device.gpu.devices.push({memory_free_mib:22528});
  await app.personalModels();
  assert.ok(findText("small","当前显存未核实"));
  app.device.gpu.devices.pop();app.device.catalogStale=true;
  await app.personalModels();
  assert.ok(findText("small","当前显存未核实"));
});
test("new intake queue admits more fixed models during an unresolved running install",async()=>{
  const {app,button,record,note}=owner();
  Object.assign(record,{queue_supported:true,installation:"unconfirmed",engine_check:"busy"});
  const second={...record,name:"second",label:"Second",expected:"b".repeat(64),installation:null};
  const third={...record,name:"third",label:"Third",expected:"c".repeat(64),installation:null};
  const rows=[record,second,third],requests=[];
  app.state.install_hold="model_install_pending";
  const items=[{id:"1",name:record.name,state:"running",phase:"downloading",progress:{completed:5,total:10}}];
  app.api=async(action,args)=>{
    assert.equal(action,"remoteOwner");
    if(args.operation==="personalModelStatus")return rows;
    if(args.operation==="personalModelQueueStatus")return {items,paused:false};
    if(args.operation==="personalModelEnqueue"){
      requests.push(args.name);
      assert.equal(args.confirmed,true);
      items.push({id:String(items.length+1),name:args.name,state:"queued",phase:"queued",progress:{}});
      return {items,paused:false};
    }
    throw Error("unexpected "+args.operation);
  };
  await app.personalModels();
  await button("排队下载并允许私人使用").click();
  assert.match(note(),/已排队/);
  await button("排队下载并允许私人使用").click();
  assert.deepEqual(requests,["second","third"]);
  assert.equal(button("排队下载并允许私人使用"),undefined);
  assert.ok(button("取消排队"));
});
test("reviewed original model has an explicit no-redownload recovery action",async()=>{
  const {app,button,record}=owner();
  Object.assign(record,{queue_supported:true,installation:"closed_unapproved",engine_check:"managed"});
  const row={id:"original",name:record.name,pin:record.expected,state:"needs_review",phase:"review",progress:{last_phase:"manifest_check"}};
  const calls=[];
  app.api=async(action,args)=>{
    assert.equal(action,"remoteOwner");
    if(args.operation==="personalModelStatus")return [record];
    if(args.operation==="personalModelQueueStatus")return {items:[row],paused:true};
    if(args.operation==="personalModelQueueRecover"){
      calls.push(args);
      return {items:[{...row,state:"running",phase:"recovering",recovery:true}],paused:false};
    }
    throw Error("unexpected "+args.operation);
  };
  await app.personalModels();
  assert.ok(button("复核原文件并继续队列"));
  assert.equal(button("核对后恢复队列"),undefined);
  assert.ok(button("保留未授权，继续其余下载"));
  await button("复核原文件并继续队列").click();
  assert.equal(calls.length,1);
  assert.equal(calls[0].id,row.id);
  assert.equal(calls[0].pin,row.pin);
  assert.equal(calls[0].confirmed,true);
  assert.equal(button("复核原文件并继续队列"),undefined);
  assert.equal(button("取消排队"),undefined);
});
test("clean retry is a distinct explicit owner action; old row does not become a fresh grant",async()=>{
  const {app,button,record}=owner();
  Object.assign(record,{queue_supported:true,installation:"closed_unapproved",engine_check:"stopped"});
  const old={id:"old",name:record.name,pin:record.expected,state:"needs_review",phase:"review",progress:{}};
  const calls=[];
  app.api=async(action,args)=>{
    assert.equal(action,"remoteOwner");
    if(args.operation==="personalModelStatus")return [record];
    if(args.operation==="personalModelQueueStatus")return {items:[old],paused:true};
    if(args.operation==="personalModelQueueRetryClean"){
      calls.push(args);
      return {items:[{...old,state:"failed",phase:"clean_retry_replaced"},{...old,id:"new",state:"queued",phase:"clean_retry_queued"}],paused:false};
    }
    throw Error("unexpected "+args.operation);
  };
  await app.personalModels();
  assert.ok(button("确认清理后重新排队"));
  await button("确认清理后重新排队").click();
  assert.equal(calls.length,1);assert.equal(calls[0].id,"old");assert.equal(calls[0].pin,record.expected);assert.equal(calls[0].confirmed,true);
  assert.equal(button("确认清理后重新排队"),undefined);assert.ok(button("取消排队"));
  assert.equal(record.current,null);assert.equal(record.installation,"closed_unapproved");
});
test("only a local fresh-install refusal explicitly certifies no pull",async()=>{
  const app=page({});
  app.key="fixture";
  vm.runInContext(source.slice(source.indexOf("async function requestStudio("),source.indexOf("function problem(")),app);
  for(const [action,operation,approve,status,flag,expected] of [
    ["remoteOwner","personalModel",true,400,true,true],
    ["remoteOwner","personalModel",true,502,true,false],
    ["remoteOwner","personalModel",true,400,"true",false],
    ["remoteOwner","personalModel",false,400,true,false],
    ["remoteOwner","personalModelReapprove",true,400,true,false],
    ["submit","personalModel",true,400,true,false]]){
    app.fetch=async()=>({ok:false,status,json:async()=>({error:"fixture",install_not_started:flag})});
    await assert.rejects(app.requestStudio(action,{operation,approve}),e=>e.installNotStarted===expected);
  }
});
test("grant refusal is scoped to a confirmed owner action, separate from transfer failure",async()=>{
  const app=page({});
  app.key="fixture";
  vm.runInContext(source.slice(source.indexOf("async function requestStudio("),source.indexOf("function problem(")),app);
  for(const [operation,approve,confirmed,status,flag,expected] of [
    ["personalModel",true,undefined,400,true,true],
    ["personalModel",false,undefined,400,true,false],
    ["personalModelReapprove",undefined,true,400,true,true],
    ["personalModelReapprove",undefined,false,400,true,false],
    ["personalModelClose",undefined,true,400,true,false],
    ["personalModelReapprove",undefined,true,502,true,false],
    ["personalModelReapprove",undefined,true,400,"true",false]]){
    app.fetch=async()=>({ok:false,status,json:async()=>({error:"fixture",grant_not_issued:flag})});
    await assert.rejects(app.requestStudio("remoteOwner",{operation,approve,confirmed}),
      e=>e.grantNotIssued===expected&&!e.installNotStarted);
  }
});
test("a declined grant survives a concurrent grant and a failed read without faking a download",async()=>{
  for(const restore of [true,false])for(const lost of [true,false]){
    const {app,button,record,note,outcome,item}=owner();
    if(restore){
      app.device.models=[item];
      Object.assign(record,{installation:"verified",revision:"a".repeat(32),recheck:true});
    }
    const original=app.api;
    let writes=0,fail=lost;
    app.api=async(action,args)=>{
      if(args?.operation==="personalModelStatus"&&writes&&fail){fail=false;throw Error("interrupted")}
      if(!["personalModel","personalModelReapprove"].includes(args?.operation))return original(action,args);
      assert.equal(args.operation,restore?"personalModelReapprove":"personalModel");
      writes++;
      Object.assign(record,{installation:"verified",current:pin,revision:"b".repeat(32)});
      throw Object.assign(Error("本次未授权，请核对原记录"),{grantNotIssued:true});
    };
    await app.personalModels();
    await button(restore?"复核原文件":"下载并允许").click();
    assert.match(outcome(),/本次未授权/);
    assert.doesNotMatch(outcome(),/未请求下载/);
    assert.doesNotMatch(note(),/已回读新许可|已核对安装和许可/);
    if(restore)assert.ok(!app.state.install_hold);
    if(lost)assert.match(note(),/当前记录未核实/);
    await button("刷新本机目录").click();
    assert.match(outcome(),/本次未授权/);
    assert.ok(button("撤销私人许可"));
    assert.equal(button("下载并允许"),undefined);
    assert.equal(writes,1);
  }
});
test("a refusal survives failed record refresh and a lost reply stays unknown",async()=>{
  for(const stopped of [true,false]){
    const {app,button,record,note,outcome}=owner();
    const original=app.api;
    let lost=false,writes=0;
    app.next=[];
    app.api=async(action,args)=>{
      if(args?.operation==="personalModel"){
        writes++;lost=true;
        record.installation="unconfirmed";
        throw Object.assign(Error(stopped?"本次未请求下载":"连接中断"),{installNotStarted:stopped});
      }
      if(lost&&args?.operation==="personalModelStatus"){lost=false;throw Error("offline")}
      return original(action,args);
    };
    await app.personalModels();
    await button("下载并允许私人使用").click();
    assert.match(note(),stopped?/当前记录未核实/:/修改结果未确认/);
    assert.equal(outcome().includes("未请求下载"),stopped);
    if(stopped)assert.equal(app.state.install_hold,"model_install_pending");
    assert.equal(button("下载并允许私人使用"),undefined);
    await button("刷新本机目录").click();
    assert.equal(outcome().includes("未请求下载"),stopped);
    assert.ok(button("刷新核对状态"));
    assert.equal(button("下载并允许私人使用"),undefined);
    assert.equal(writes,1);
  }
});
test("later matching permission does not turn a declined attempt into success",async()=>{
  const {app,button,record,note,outcome}=owner();
  const original=app.api;
  app.api=async(action,args)=>{
    if(args?.operation!=="personalModel")return original(action,args);
    Object.assign(record,{current:pin,installation:"verified"});
    throw Object.assign(Error("本次未请求下载"),{installNotStarted:true});
  };
  await app.personalModels();
  await button("下载并允许私人使用").click();
  assert.match(outcome(),/未请求下载/);
  assert.doesNotMatch(note(),/已核对安装和许可/);
  assert.equal(button("下载并允许私人使用"),undefined);
});
async function installedChoice(setup=()=>{}){
  const view=owner(), {app,item,record}=view, events=[], reads=[], panel=app.$("panel");
  Object.assign(record,{current:pin,revision:"d".repeat(32),installation:"verified"});
  app.device.models=[{...item}];app.next=[{...item}];
  Object.assign(panel,{open:true,close(){this.open=false}});
  Object.assign(app,{pid:"p",project:()=>({closed:0}),revision:2,locked:false,localChoice:null,sending:false,
    navigate:(...a)=>events.push(a.join(":")),choose:m=>events.push(m),tell:()=>{}});
  app.$("model").focus=()=>{};
  const api=app.api;
  app.describe=()=>({...item,capabilities:["completion"]});
  app.api=async(action,args)=>{
    reads.push(action);
    if(action==="describe"){
      assert.equal(args.kind,"text");assert.equal(args.name,item.name);assert.equal(args.pin,item.digest);
      return app.describe();
    }
    return api(action,args);
  };
  setup(view);
  await app.personalModels();
  return {...view,events,panel,reads,pick:()=>view.button("选入创作台")};
}
test("owner selects a fresh text entry exactly once without submitting or installing",async()=>{
  const {app,events,panel,changes,reads,pick}=await installedChoice();
  const action=pick();
  await Promise.all([action.click(),action.click()]);
  assert.deepEqual(events,["studio:text",app.next[0]]);
  assert.equal(events[1],app.next[0]);
  assert.equal(app.$("model").value,model.name);
  assert.equal(panel.open,false);
  assert.deepEqual(changes,[]);
  assert.deepEqual(reads,["remoteOwner","diagnostics","describe","remoteOwner"]);
});
test("owner offers no shortcut for an unconfirmed install, trial, closed project or incomplete grant",async()=>{
  for(const setup of [
    ({record})=>record.revision=null,({record})=>record.installation="unconfirmed",
    ({record})=>record.current=null,({record})=>record.file_hold=true,
    ({app})=>app.project=()=>({closed:1}),({app})=>app.project=()=>undefined,
    ({app})=>app.device.models[0].studio_origin="existing",
    ({app})=>app.device.models[0].import_hold=true,
    ({app})=>app.device.catalogStale=true
  ]){
    const v=await installedChoice(setup);
    assert.equal(v.pick(),undefined);
    assert.deepEqual(v.changes,[]);
  }
});
test("owner selection refuses failed, superseded, ambiguous and replaced catalog readings",async()=>{
  for(const change of [
    app=>app.next="offline",app=>app.next.push({...model,name:"DEMO"}),
    app=>app.next[0].digest="b".repeat(64),app=>app.next[0].official_license="changed",
    app=>app.next[0].file_hold=true,app=>vm.runInContext("lastBusyProbe=probeSeq+1",app)
  ]){
    const v=await installedChoice();
    change(v.app);await v.pick().click();
    assert.deepEqual(v.events,[]);assert.deepEqual(v.changes,[]);
    assert.match(v.note(),/未能核实/);
    assert.equal(v.reads.includes("describe"),false);
  }
});
test("owner selection checks the grant again even after a same-version reapproval",async()=>{
  for(const edit of [{revision:"b".repeat(32)},{current:null},{conflict:true},{file_hold:true}]){
    const v=await installedChoice();
    const describe=v.app.describe;
    v.app.describe=()=>{Object.assign(v.record,edit);return describe()};
    await v.pick().click();
    assert.deepEqual(v.events,[]);assert.deepEqual(v.changes,[]);
    assert.equal(v.panel.open,true);assert.match(v.note(),/许可已有变化/);
    assert.deepEqual(v.reads.slice(-2),["describe","remoteOwner"]);
  }
});
test("a late reply cannot switch project, draft, closed dialog or newer catalog",async()=>{
  for(const edit of [v=>v.app.pid="other",v=>v.app.revision++,v=>v.panel.close(),
                     v=>v.app.visit++,v=>v.app.probeSeq++]){
    const v=await installedChoice();
    const describe=v.app.describe;
    v.app.describe=()=>{edit(v);return describe()};
    await v.pick().click();
    assert.deepEqual(v.events,[]);assert.deepEqual(v.changes,[]);
  }
});
test("owner refuses vector-only, mismatched and unreadable metadata",async()=>{
  for(const reply of [()=>({...model,capabilities:["embedding"]}),
                     ()=>({...model,digest:"b".repeat(64),capabilities:["completion"]}),
                     ()=>{throw Error("offline")}]){
    const v=await installedChoice();
    v.app.describe=reply;
    await v.pick().click();
    assert.deepEqual(v.events,[]);assert.deepEqual(v.changes,[]);
    assert.equal(v.panel.open,true);assert.equal(v.pick(),undefined);
    assert.match(v.note(),/没有文字生成能力|未能核实/);
  }
});
function ownerWithQueue(){
  const view=owner();
  const {app,record,item}=view;
  const task={id:"c".repeat(32),project:"d".repeat(32),state:"queued"};
  task.spec={kind:"text",name:item.name,model:item,pin,minimum:4096,
    request:task.id,project:task.project,model_grant:"a".repeat(32)};
  app.pid=task.project;
  app.state.tasks.push(task);
  Object.assign(record,{installation:"verified",current:pin,revision:task.spec.model_grant});
  app.device.models=[item];
  return {...view,task};
}
test("reading a changed private grant in another tab reconciles even during a separate transfer",async()=>{
  const {app,record,task,button,changes}=ownerWithQueue();
  record.other_pending=true;
  app.state.install_hold="model_install_pending";
  let reads=0;
  app.refreshBlock=async()=>{
    reads++;
    app.displayedSeq=++app.syncSeq;
    task.run_hold="grant_changed";
  };
  await app.personalModels();
  assert.equal(reads,0);
  record.revision="b".repeat(32);
  await button("刷新核对状态").click();
  assert.match(app.queueActionNotice(task),/不能再执行/);
  await button("刷新核对状态").click();
  assert.equal(reads,1);
  assert.deepEqual(changes,[]);
});
test("revocation with a lost reply fences only dependent jobs until a later snapshot",async()=>{
  const {app,task,button,changes}=ownerWithQueue();
  const others=["owner","test","existing:test"].map(model_grant=>({...task,spec:{...task.spec,model_grant}}));
  others.push({...task,spec:{...task.spec,name:"other"}});
  let release,reads=0;
  app.tell=()=>{};
  app.refreshBlock=async()=>{reads++;++app.syncSeq;throw Error("interrupted")};
  const request=app.api;
  app.api=async(action,args)=>{
    if(args?.operation==="personalModel")await new Promise(resolve=>{release=resolve});
    return request(action,args);
  };
  await app.personalModels();
  const change=button("撤销私人许可").click();
  const early=++app.syncSeq;
  assert.throws(()=>app.executeQueued(task),/许可待核对/);
  for(const other of others)assert.equal(app.needsGrantRead(other),false);
  release();
  await change;
  app.displayedSeq=early;
  assert.equal(reads,1);
  for(const kind of ["text","load","unload","embedding"]){
    task.spec.kind=kind;
    assert.throws(()=>app.executeQueued(task),/许可待核对/);
  }
  app.displayedSeq=++app.syncSeq;
  task.run_hold="grant_changed";
  assert.throws(()=>app.executeQueued(task),/不能再执行/);
  assert.deepEqual(changes,["personalModel"]);
});
test("a lost owner-status read cannot leave an old execution control usable",async()=>{
  const {app,task,button,changes,note}=ownerWithQueue();
  await app.personalModels();
  const api=app.api;
  app.api=(action,args)=>{
    if(args?.operation==="personalModelStatus")throw Error("no readback");
    return api(action,args);
  };
  await button("撤销私人许可").click();
  assert.match(note(),/结果未确认/);
  assert.throws(()=>app.executeQueued(task),/许可待核对/);
  assert.deepEqual(changes,["personalModel"]);
});
test("refreshing the same pending install only checks owner status until the hold changes",async()=>{
  const {app,record,button,changes}=owner();
  let reads=0;
  app.refreshBlock=async()=>{reads++};
  app.state.install_hold="model_install_pending";
  Object.assign(record,{installation:"unconfirmed",engine_check:"busy"});
  await app.personalModels();
  for(const state of ["managed","occupied","stopped"]){
    record.engine_check=state;
    await button("刷新核对状态").click();
  }
  assert.equal(reads,0);
  assert.ok(button("结束核对"));
  record.installation="closed_unapproved";
  await button("刷新核对状态").click();
  assert.equal(reads,1);
  assert.equal(button("结束核对"),undefined);
  assert.deepEqual(changes,[]);
});
test("an owner read holds the composer even if refreshing tasks fails",async()=>{
  for(const [installation,hold] of [["unconfirmed","model_install_pending"],["incomplete_pending","state_unavailable"]]){
    const {app,record,button,changes}=owner();
    Object.assign(record,{installation,engine_check:"busy"});
    const notices=[];
    app.tell=message=>notices.push(message);
    app.refreshBlock=async()=>{throw Error("offline")};
    await app.personalModels();
    assert.equal(app.state.install_hold,hold);
    assert.equal(vm.runInContext("installSeenAt",app),app.syncSeq);
    assert.match(notices[0],/勿重发/);
    assert.equal(button("下载并允许"),undefined);
    assert.deepEqual(changes,[]);
  }
});
test("an empty owner list cannot clear a transfer hold if the task snapshot fails",async()=>{
  for(const hold of ["model_install_pending","state_unavailable"]){
    const {app,button,changes,label,note}=owner();
    app.state.install_hold=hold;
    app.tell=()=>{};
    app.refreshBlock=async()=>{throw Error("offline")};
    await app.personalModels();
    assert.equal(button("下载并允许"),undefined);
    assert.match(label(),/暂缓下载/);
    await button("刷新核对状态").click();
    assert.match(note(),/任务状态未核实/);
    assert.equal(button("下载并允许"),undefined);
    assert.equal(app.state.install_hold,hold);
    app.refreshBlock=async()=>{delete app.state.install_hold};
    await button("刷新核对状态").click();
    assert.ok(button("下载并允许"));
    assert.deepEqual(changes,[]);
  }
});
test("a new transfer hold retires open install and reapproval buttons without confirmation",async()=>{
  for(const restore of [true,false]){
    const {app,button,changes,item,record,note}=owner();
    if(restore){
      Object.assign(record,{installation:"verified",revision:"c".repeat(32),recheck:true});
      app.device.models=[item];
    }
    app.confirm=()=>assert.fail("unexpected confirmation");
    await app.personalModels();
    const old=button(restore?"复核原文件":"下载并允许");
    app.state.install_hold="model_install_pending";
    await old.click();
    assert.match(note(),/未下载|未修改/);
    assert.deepEqual(changes,[]);
    await button("刷新本机目录").click();
    assert.equal(button(restore?"复核原文件":"下载并允许"),undefined);
  }
});
test("a transfer hold permits revocation while keeping the installation records",async()=>{
  const {app,button,changes,record,item}=owner();
  Object.assign(record,{installation:"verified",revision:"c".repeat(32),current:pin});
  app.device.models=[item];
  app.state.install_hold="model_install_pending";
  await app.personalModels();
  await button("撤销私人许可").click();
  assert.deepEqual(changes,["personalModel"]);
  assert.equal(button("复核原文件"),undefined);
  assert.equal(record.installation,"verified");
});
test("incomplete owner records keep only revocation and never offer recovery or a transfer",async()=>{
  const {app,button,label,record,changes,item}=owner();
  Object.assign(record,{installation:"incomplete",current:pin,revision:null});
  app.device.models=[item];
  await app.personalModels();
  assert.match(label(),/安装记录不完整/);
  assert.ok(button("撤销私人许可"));
  assert.equal(button("下载并允许"),undefined);
  Object.assign(record,{current:null,recheck:true,revision:"fixture"});
  await button("刷新本机目录").click();
  assert.match(label(),/不会接管/);
  assert.equal(button("复核原文件"),undefined);
  app.next=[];
  await button("刷新本机目录").click();
  assert.equal(button("下载并允许"),undefined);
  Object.assign(record,{installation:"incomplete_pending",engine_check:"stopped"});
  await button("刷新本机目录").click();
  assert.match(label(),/暂缓下载和更新/);
  assert.equal(button("结束核对"),undefined);
  assert.deepEqual(changes,[]);
});
test("original files must agree with both the owner status and the catalog",async()=>{
  for(const missing of ["catalog","status"]){
    const {app,button,label,record,changes,item}=owner();
    Object.assign(record,{installation:"verified",revision:"c".repeat(32),current:pin,file_hold:missing==="status"});
    app.device.models=app.next=[missing==="catalog"?{...item,file_hold:true,studio_origin:"unverified"}:item];
    await app.personalModels();
    assert.match(label(),/原模型文件.*可撤销/);
    assert.ok(button("撤销私人许可"));
    Object.assign(record,{current:null,recheck:true});
    await button("刷新本机目录").click();
    assert.match(label(),/暂不能重授/);
    assert.equal(button("复核原文件"),undefined);
    assert.equal(button("下载并允许"),undefined);
    record.file_hold=false;app.next=[item];
    await button("刷新本机目录").click();
    assert.ok(button("复核原文件"));
    assert.deepEqual(changes,[]);
  }
});
test("a file hold preserves only exact resident release",()=>{
  const app=page({demo:live});
  app.device.models=[{...model,studio_origin:"unverified",file_hold:true}];
  assert.equal(app.choices().length,1);
  app.kind="text";
  assert.equal(app.choices().length,0);
  assert.match(app.queueResources({kind:"text",name:model.name,pin}),/保留原任务/);
});
test("owner card requires the raw probe even when all conflicting rows were hidden",async()=>{
  const {app,button,changes,label}=owner();
  app.next=[];
  delete app.device.install_checks;
  await app.personalModels();
  assert.equal(button("下载并允许"),undefined);
  assert.match(label(),/未完整核实/);
  for(const [check,message] of [["name",/已有同名/],["alias",/同一版本/],
      ["unconfirmed",/未完整核实/],["unknown",/未完整核实/],[null,/未完整核实/]]){
    app.checks={demo:check};
    await button("刷新本机目录").click();
    assert.match(label(),message);
    assert.equal(button("下载并允许"),undefined);
    assert.equal(button("选入创作台"),undefined);
  }
  app.checks={demo:"absent"};
  await button("刷新本机目录").click();
  assert.ok(button("下载并允许"));
  assert.deepEqual(changes,[]);
});
test("a refreshed or busy catalog retires the old download action before confirmation",async()=>{
  for(const reason of ["busy","scanning","stale","changed","removed","refreshed"]){
    const {app,button,changes,note}=owner();
    app.confirm=()=>assert.fail("unexpected confirmation");
    await app.personalModels();
    const old=button("下载并允许");
    if(reason==="busy")vm.runInContext("catalogBusy=true",app);
    if(reason==="scanning")vm.runInContext("scanning=Promise.resolve()",app);
    if(reason==="stale")app.device.catalogStale=true;
    if(reason==="changed")app.device.install_checks.demo="name";
    if(reason==="removed")delete app.device.install_checks;
    if(reason==="refreshed"){app.next=[];await app.scan()}
    await old.click();
    assert.match(note(),/未下载/);
    assert.deepEqual(changes,[]);
  }
});
test("owner card holds same-version aliases without adoption or a second download",async()=>{
  const {app,button,changes,label,record}=owner();
  app.device.models=[{name:"other:latest",digest:"sha256:"+pin.toUpperCase()}];
  await app.personalModels();
  assert.match(label(),/同一版本.*不重复下载/);
  assert.equal(button("下载并允许"),undefined);
  app.next=[{name:"other:latest",digest:"b".repeat(64)}];
  await button("刷新本机目录").click();
  assert.ok(button("下载并允许"));
  app.next=[{name:"other:latest",digest:pin}];
  await button("刷新本机目录").click();
  assert.equal(button("下载并允许"),undefined);
  Object.assign(record,{current:pin,installation:"verified",revision:"fixture"});
  await button("刷新本机目录").click();
  assert.ok(button("撤销私人许可"));
  assert.doesNotMatch(label(),/目录版本匹配/);
  assert.deepEqual(changes,[]);
});
test("installation and reapproval only announce choices actually offered on the owner card",async()=>{
  for(const mode of ["missing","closed","ready","vectors","failed","incomplete"]){
    const {app,button,label,note,changes,item,record}=owner();
    if(mode!=="missing")app.project=()=>({closed:mode==="closed"?1:0});
    if(mode==="vectors"||mode==="failed"){
      app.testItem=item;app.testCaps=mode==="vectors"?["embedding"]:"failed";
      vm.runInContext("reported.set(testItem,testCaps)",app);
    }
    if(mode==="incomplete"){
      const api=app.api;
      app.api=async(action,args)=>{
        if(args?.operation==="personalModelStatus"&&record.current)record.revision=null;
        return api(action,args);
      };
    }
    await app.personalModels();
    for(const step of ["下载并允许","复核原文件"]){
      if(step==="复核原文件")await button("撤销私人许可").click();
      await button(step).click();
      if(mode==="incomplete"){
        assert.match(label(),/许可记录待核对/);
        assert.doesNotMatch(note(),/已核对安装和许可|已回读新许可/);
      }else assert.match(label(),/目录版本匹配/);
      assert.equal(!!button("选入创作台"),mode==="ready",mode);
      assert.equal(note().includes("可在创作台选择"),mode==="ready",mode);
      if(mode==="missing"||mode==="closed")assert.match(note(),/未结项的项目/);
      if(mode==="vectors"||mode==="failed")assert.match(note(),/文本生成/);
      if(mode==="incomplete")assert.match(note(),/许可记录/);
      assert.doesNotMatch(note(),/尚未确认该版本/);
    }
    assert.deepEqual(changes,["personalModel","personalModel","personalModelReapprove"]);
  }
});
test("an ambiguous receipt cannot expose a choice or restore action",async()=>{
  const {app,button,item,record,changes,label}=owner();
  Object.assign(record,{installation:"verified",revision:"invalid",recheck:true});
  app.device.models=[item];
  await app.personalModels();
  assert.match(label(),/许可记录待核对/);
  assert.equal(button("复核原文件"),undefined);
  assert.equal(button("下载并允许"),undefined);
  app.api=async()=>[record,{...record,current:pin,revision:"a".repeat(32)}];
  await assert.rejects(app.personalModels(),/许可记录不唯一/);
  assert.deepEqual(changes,[]);
});
test("owner card reflects the refreshed directory after a lost approval response",async()=>{
  const {app,button,label,note,changes}=owner();
  await app.personalModels();
  await button("下载并允许").click();
  assert.match(label(),/目录版本匹配/);
  assert.match(note(),/未结项的项目/);
  await button("撤销私人许可").click();
  assert.match(label(),/许可已撤销/);
  await button("复核原文件").click();
  assert.match(label(),/目录版本匹配/);
  assert.deepEqual(changes,["personalModel","personalModel","personalModelReapprove"]);
});
test("a saved approval does not imply a selectable model after failed or conflicting scans",async()=>{
  for(const mode of ["offline","missing","other","duplicate","unverified"]){
    const {app,button,label,note,changes,item}=owner();
    await app.personalModels();
    app.next={offline:"offline",missing:null,other:[{...item,digest:"b".repeat(64)}],
      duplicate:[item,item],unverified:[{...item,studio_origin:"unverified"}]}[mode];
    await button("下载并允许").click();
    assert.match(note(),/已核对安装和许可.*无需重复下载/);
    assert.match(label(),/未确认该版本/);
    assert.ok(button("撤销私人许可"));
    assert.equal(button("下载并允许"),undefined);
    app.next=[item];
    await button("刷新本机目录").click();
    assert.match(label(),/目录版本匹配/);
    assert.doesNotMatch(note(),/尚未确认/);
    assert.deepEqual(changes,["personalModel"]);
  }
});
test("a stale editor catalog neither permits a fresh download nor offers reapproval",async()=>{
  const {app,button,item,record,changes}=owner();
  app.next="offline";
  await assert.rejects(app.scan(),/offline/);
  await app.personalModels();
  assert.equal(button("下载并允许"),undefined);
  app.next=[item];
  Object.assign(record,{installation:"verified",revision:"a".repeat(32),recheck:true});
  await button("刷新本机目录").click();
  assert.ok(button("复核原文件"));
  app.next="offline";
  await button("刷新本机目录").click();
  assert.equal(button("复核原文件"),undefined);
  assert.deepEqual(app.device.models,[item]);
  assert.deepEqual(changes,[]);
});

test("a queued model never substitutes a draft threshold for missing or malformed terms",()=>{
  for(const remote of [true,false])for(const kind of ["text","embedding","load"]){
    const {ctx,task,calls}=queuedModel(remote);
    task.spec.kind=kind;
    for(const minimum of [undefined,null,"4096",0,-1,1.2,true,2**53]){
      task.spec.minimum=minimum;
      assert.throws(()=>ctx.executeQueued(task),/原单最低空闲显存未核实/);
    }
    assert.deepEqual(calls,[]);
  }
});
test("an incomplete device reading blocks immediate and queued text, prewarm and vector runs",()=>{
  for(const kind of ["text","embedding","load"]){
    const {ctx,task}=queuedModel();
    task.spec.kind=kind;
    const healthy={...ctx.device};
    for(const change of [{gpu:null},{loaded:null},{loaded:[]},{loaded:{demo:null}},
      {gpu:{status:"ok",devices:[{memory_free_mib:"8192"}]}}]){
      ctx.device={...healthy,...change};
      assert.match(ctx.queueResources(task.spec),/未核实/);
      assert.throws(()=>ctx.executeQueued(task),/未核实/);
    }
    ctx.device=healthy;
    assert.equal(ctx.queueResources(task.spec),"");
  }
});
function composer(items){
  const modelSelect={replaceChildren(...rows){this.rows=rows}},input={value:""};
  const ctx=vm.createContext({kind:"text",remote:false,selected:null,reselect:false,history:[],
    chatEnabled:false,resetChat(){},renderChat(){},
    device:{models:items,loaded:{}},$:key=>key==="input"?input:modelSelect,needsModel:()=>true,memory:()=>"",
    Option:class{constructor(label,value){this.value=value}},own:()=>ctx.history,
    choose:m=>{ctx.selected=m}});
  vm.runInContext(source.slice(source.indexOf("function residency("),
    source.indexOf("function updateLora(")),ctx);
  return {ctx,modelSelect};
}
test("an unbound draft cannot acquire a new single model or one from history",()=>{
  const entry={...model,official_source:"synthetic"};
  for(const prior of [true,false]){
    const {ctx}=composer([]);
    ctx.populate();
    ctx.$("input").value="draft with no selection";
    ctx.device.models=prior?[entry,{...entry,name:"second"}]:[entry];
    if(prior)ctx.history=[{state:"accepted",spec:{kind:"text",name:model.name,pin}}];
    ctx.populate();ctx.populate();
    assert.equal(ctx.selected,null);
    assert.equal(ctx.$("input").value,"draft with no selection");
    ctx.populate(entry);
    assert.equal(ctx.selected,entry);
  }
  const {ctx}=composer([entry]);
  ctx.populate();assert.equal(ctx.selected,entry);
});
test("restoring a private draft will not reuse a registration whose view stamp disappeared",async()=>{
  const stamp="e".repeat(64),project="3".repeat(32);
  for(const [old,current,keep] of [[stamp,undefined,false],[undefined,stamp,false],
      [stamp,"2".repeat(64),false],[stamp,stamp,true],[undefined,undefined,true]]){
    const item={...model,approval_version:current}, {ctx}=composer([item]);
    const form={input:{focus(){}},model:{},reuse:{},grant:{}};
    const t={project,id:"f".repeat(32),approval_version:old,state:"failed",
      spec:{name:model.name,pin,kind:"text",source:"old terms"}};
    Object.assign(ctx,{remote:"personal",remoteTasks:{currentGrant:()=>true},$:key=>form[key],
      api:async()=>"text only",scan:async()=>{},change:0,pid:project,confirm:()=>true,navigate(){},
      fill:spec=>ctx.filled=spec,tell:message=>ctx.message=message,updateCounter(){},edits:new Map(),
      profilesKey:()=>"current",fields:()=>({})});
    vm.runInContext(source.slice(source.indexOf("async function restore(t)"),source.indexOf("function revoke(t)")),ctx);
    await ctx.restore(t);
    assert.equal(form.input.value,"text only");
    assert.equal(ctx.selected,keep?item:null);
    assert.equal(ctx.filled,keep?t.spec:undefined);
    assert.equal(ctx.edits.size,keep?1:0);
    if(!keep)assert.match(ctx.message,/重新选择/);
  }
});
test("same name and digest alone do not select an old private model for a new grant",()=>{
  for(const prior of [{model_grant:"e".repeat(32)},{model:{import_grant:{role:"personal"}}}]){
    const {ctx}=composer([model]);
    ctx.remote="personal";ctx.remoteTasks={currentGrant:()=>true};
    ctx.history=[{state:"accepted",spec:{kind:"text",name:model.name,pin,...prior}}];
    ctx.populate();
    assert.equal(ctx.selected,null);
    ctx.history[0].spec={kind:"text",name:model.name,pin,model_grant:"existing:personal"};
    ctx.populate();
    assert.equal(ctx.selected,model);
  }
});
test("same version with changed source, terms or origin cannot carry a prior selection",()=>{
  const original={...model,official_source:"A",official_license:"fixture",studio_origin:"verified"};
  for(const patch of [{official_source:"B"},{official_license:"changed"},{studio_origin:undefined},{official_minimum:8192},{approval_version:"next"}]){
    const {ctx,modelSelect}=composer([original]);
    ctx.populate();assert.equal(ctx.selected,original);
    ctx.device.models=[{...original,...patch}];ctx.populate();
    assert.equal(ctx.selected,null);assert.equal(modelSelect.value,"");
    assert.ok(ctx.reselect);
  }
});
test("inactive drafts keep their text, never a withdrawn registration when it reappears",()=>{
  const original={...model,official_source:"A",studio_origin:"verified"};
  const {ctx}=composer([original]);
  const draft={kind:"load",selected:original,text:"kept"};
  ctx.drafts=new Map([["prior",draft]]);
  const edit=JSON.stringify(["prior","load",ctx.registrationKey(original)]);
  ctx.edits=new Map([[edit,"old"],[JSON.stringify(["prior","image","other"]),"unrelated"]]);
  ctx.device.models=null;ctx.reconcileCatalog([]);
  assert.equal(ctx.edits.size,2);
  ctx.device.models=[];ctx.reconcileCatalog([]);
  ctx.device.models=[original];ctx.reconcileCatalog([]);
  assert.equal(draft.text,"kept");assert.equal(draft.selected,null);assert.ok(draft.reselect);
  assert.equal(ctx.edits.has(edit),false);assert.equal(ctx.edits.size,1);
});
test("a first visit may select a preset, a lost draft binding cannot select another version",()=>{
  const original={...model,official_source:"A"};
  for(const replacement of [{...original,digest:"b".repeat(64)},{...original,name:"other"}]){
    const {ctx,modelSelect}=composer([original]);
    ctx.populate();
    assert.equal(ctx.selected,original);
    ctx.device.models=[replacement];
    ctx.populate();
    assert.equal(ctx.selected,null);
    ctx.history=[{state:"accepted",spec:{kind:"text",name:replacement.name,pin:replacement.digest}}];
    ctx.populate();
    assert.equal(modelSelect.value,"");
    assert.equal(ctx.reselect,true);
  }
});
test("ambiguous names, unverifiable rows, revoked entries and stale catalogs do not preselect",()=>{
  const alternate={...model,digest:"d".repeat(64)};
  const {ctx,modelSelect}=composer([model,alternate,{name:"empty"},null]);
  ctx.history=[{state:"review",spec:{kind:"text",name:model.name,pin:model.digest}}];
  ctx.populate();
  assert.equal(modelSelect.rows.length,1);
  assert.equal(modelSelect.disabled,true);
  ctx.device.models=[model];
  ctx.history[0].revoked=true;
  ctx.populate();
  assert.equal(ctx.selected,null);
  ctx.history[0].revoked=false;
  ctx.device.catalogStale=true;
  ctx.populate();
  assert.equal(ctx.selected,null);
  assert.equal(modelSelect.disabled,true);
  ctx.device={models:[model],loaded:null};
  ctx.populate();
  assert.equal(ctx.selected,model);
  assert.equal(modelSelect.disabled,false);
});
test("losing a previously chosen model to a revoked grant also holds on subsequent refresh",()=>{
  const {ctx}=composer([{...model,studio_origin:"unverified"}]);
  ctx.populate(model);
  assert.equal(ctx.selected,null);
  ctx.device.models=[{...model,official_source:"approved again"}];
  ctx.populate();
  assert.equal(ctx.selected,null);
});

test("a fresh workspace never reopens a closed old project as the active composer",async()=>{
  const {ctx,a,b,data}=projectSession();
  ctx.pid="";
  ctx.sessionStorage.project=a;
  ctx.api=async()=>data(1);
  await ctx.refresh();
  assert.equal(ctx.pid,b);
  assert.equal(ctx.view,"studio");
  ctx.pid="";
  ctx.syncSeq=0;
  ctx.api=async()=>({projects:[{id:a,closed:1,title:"archived"}],tasks:[],events:[]});
  await ctx.refresh();
  assert.equal(ctx.pid,"");
  assert.equal(ctx.view,"studio");
});
