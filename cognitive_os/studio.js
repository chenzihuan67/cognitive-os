"use strict";
const $ = id => document.getElementById(id);
const remote = document.querySelector('meta[name="remote-role"]')?.content;
const key = remote ? document.querySelector('meta[name="remote-csrf"]').content : location.hash.slice(1) || sessionStorage.session;
history.replaceState(null, "", "/");
if (key&&!remote) sessionStorage.session = key;
// The launcher can reopen the same browser tab using a fresh session fragment.
// Hash-only navigation does not rerun the script; never keep using the old key.
// The server is still the authority for the new fragment.
if(!remote)window.addEventListener("hashchange",()=>{
  const next=location.hash.slice(1);
  if(!next)return;
  if(next===key){history.replaceState(null,"","/");refresh().catch(problem)}
  else location.reload();
});

const paths = {
  studio:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  tasks:"M9 6h12 M9 12h12 M9 18h12 M3 5l1 1 2-2 M3 11l1 1 2-2 M3 17l1 1 2-2",
  folder:"M2 7V5a1 1 0 011-1h6l3 3h9a1 1 0 011 1v11a1 1 0 01-1 1H3a1 1 0 01-1-1z M2 10h20",
  box:"M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5",
  type:"M4 8V5h16v3 M12 5v14 M8 19h8",
  grid:"M3 4h18v16H3z M3 9h18 M3 14.5h18 M9 9v11 M15 9v11",
  image:"M5 3h14a2 2 0 012 2v14a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2z M3 17l5-5 4 4 4-6 5 7 M8 7h1v1H8z",
  video:"M3 5h13v14H3z M16 10l6-4v12l-6-4",
  chip:"M5 5h14v14H5z M9 9h6v6H9z M9 2v3 M15 2v3 M9 19v3 M15 19v3 M2 9h3 M2 15h3 M19 9h3 M19 15h3",
  refresh:"M20 9a8 8 0 00-14-3L3 9 M3 4v5h5 M4 15a8 8 0 0014 3l3-3 M21 20v-5h-5",
  arrow:"M4 12h16 M13 5l7 7-7 7",plus:"M5 12h14 M12 5v14",x:"M6 6l12 12M18 6L6 18",
  chevron:"M9 5l7 7-7 7",menu:"M3 6h18M3 12h18M3 18h18",
  info:"M12 2a10 10 0 100 20 10 10 0 000-20 M12 11v6 M12 7v.5",
  lock:"M5 10h14v11H5z M8 10V7a4 4 0 018 0v3 M12 14v3",
  upload:"M12 16V3 M6 9l6-6 6 6 M4 16v5h16v-5",
  play:"M6 4l14 8L6 20z",power:"M12 2v10 M6 5a9 9 0 1012 0",
  more:"M5 12h.5 M12 12h.5 M19 12h.5"
};
function icon(name,size=18) {
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  const path=document.createElementNS(svg.namespaceURI,"path");
  for(const [k,v] of Object.entries({width:size,height:size,viewBox:"0 0 24 24",fill:"none",stroke:"currentColor","stroke-width":name==="more"?3:1.75,"stroke-linejoin":"round","stroke-linecap":"round","aria-hidden":"true"})) svg.setAttribute(k,v);
  path.setAttribute("d",paths[name]);svg.append(path);return svg;
}
document.querySelectorAll("[data-icon]").forEach(el=>el.prepend(icon(el.dataset.icon)));
function el(tag,text="",cls=""){
  const node=document.createElement(tag);node.textContent=text;node.className=cls;return node;
}
const labels={comfy:"图片生成",text:"文本生成",image:"图片生成",video:"静帧短片",report:"表格合计",load:"加载模型",unload:"卸载模型",import:"导入 GGUF",embedding:"向量模型实测"};
const icons={comfy:"image",text:"type",image:"image",report:"grid",video:"video",load:"box",unload:"box",import:"box"};
const names={queued:"已排队",running:"运行中",unknown:"待核实",review:"待验收",accepted:"已保留",abandoned:"已核实停止",failed:"失败",cancelled:"已撤销"};
const colors={queued:"blue",running:"blue",review:"orange",accepted:"green",failed:"red",unknown:"red"};
const views={studio:"AI 工作台",tasks:"任务中心",library:"成果库",models:"模型中心",rooms:"扩展空间"};
const calls={comfy:"生成图片",text:"生成文本",image:"生成图片",report:"计算合计",video:"制作短片",load:"加载",unload:"卸载",import:"导入"};
let state={projects:[],tasks:[],events:[]}, device={}, pid="", view="studio", kind="text", modelTab="catalog";
let creating=false,creatingRequest=false;
let limit=30, currentURL, toast, scanning, sending=false, showing="", lastScan="", selected=null;
let showingReply=null,updateFollowUp=null;
let reselect=false;
let revision=0, change=0, syncSeq=0, inspection=0;
let displayedSeq=0, locatedId="";
const lastOwnerRun=new Map();
let remoteUploadTimer, remoteUploadBusy=false, remoteUploadSeq=0;
const drafts=new Map(), edits=new Map(), running=new Set();
const project=()=>state.projects.find(p=>p.id===pid);
const own=()=>state.tasks.filter(t=>t.project===pid);
const managed=k=>["import","load","unload"].includes(k);
const needsModel=k=>["comfy","text","image","load","unload"].includes(k);
const memory=n=>Number.isFinite(n)?(n/1024).toFixed(1)+" GiB":"未知";
const localTime=stamp=>new Date(stamp).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
function tell(text="",error=false){
  clearTimeout(toast);$("status").textContent=text;$("status").className=error?"error":"";
  if(text&&!error)toast=setTimeout(()=>tell(),6000);
}
let visit=0,locked=false;
function requireVisit(start){
  if(locked||start!==visit)throw Error("已离开原页面，未继续操作。请核对原任务。");
}
async function api(action,args={},keepalive=false,signal=undefined) {
  const start=visit;
  if(action!=="reviewLeave")requireVisit(start);
  const data=await requestStudio(action,args,keepalive,signal);
  // A late review handle must still reach the existing release path.
  if(action!=="reviewOpen"&&action!=="reviewLeave")requireVisit(start);
  return data;
}
async function requestStudio(action,args,keepalive=false,signal=undefined) {
  if(remote)return remoteTasks.api(action,args);
  let res;
  try{
    res=await fetch("/api",{method:"POST",keepalive,signal,headers:{"X-Session":key,"Content-Type":"application/json"},body:JSON.stringify({action,args})});
  }catch{
    $("connection").textContent="连接中断";
    throw Object.assign(Error("工作台连接中断，请重新打开启动窗口提供的页面。先核对任务状态，避免重复提交。"),{connectionLost:true});
  }
  if(res.status===403)throw Object.assign(Error("会话已失效，请从当前启动窗口重新打开工作台。"),{sessionRejected:true});
  const data=await res.json();
  if(!res.ok){
    const error=Error(data.error||"请求未完成，请查看任务详情");
    error.refused=res.status===400&&typeof data.error==="string";
    error.installNotStarted=action==="remoteOwner"&&args.operation==="personalModel"&&
      args.approve===true&&error.refused&&data.install_not_started===true;
    error.grantNotIssued=action==="remoteOwner"&&error.refused&&data.grant_not_issued===true&&
      ((args.operation==="personalModel"&&args.approve===true)||
       (args.operation==="personalModelReapprove"&&args.confirmed===true));
    error.resourceConflict=action==="run"&&error.refused&&data.resource_conflict===true;
    error.modelNotRegistered=action==="submit"&&error.refused&&data.model_not_registered===true;
    error.loadPending=action==="submit"&&args.kind==="load"&&error.refused&&data.load_pending===true;
    error.unloadPending=action==="submit"&&args.kind==="unload"&&error.refused&&data.unload_pending===true;
    throw error;
  }
  return data;
}
function problem(e){
  if(locked)return;
  if(!remote&&(e.sessionRejected||e.connectionLost)&&$("connectionHelp")&&!$("connectionHelp").hidden){
    tell();$("connectionHelp").scrollIntoView({block:"nearest"});return;
  }
  if($("panel").open){
    $("preview").querySelector(".error")?.remove();
    $("preview").prepend(el("p",e.message,"error"));$("preview").scrollTop=0;
  }else{tell(e.message,true);$("status").scrollIntoView({block:"nearest"});}
}
function bind(button,fn){
  button.onclick=async()=>{
    if(button.disabled)return;
    button.disabled=true;
    try{await fn()}catch(e){problem(e)}
    finally{button.disabled=false;controls()}
  };
}
function button(label,fn,cls=""){
  const b=el("button",label,cls);bind(b,fn);return b;
}
// The normal workbench reuses the same task/receipt API as the older chat.
// Context is explicit and bounded in this tab; no persistent browser chat
// body, autonomous memory, or automatic retry. Existing single tasks remain.
function unifiedChatContext(){
  let thread="",binding="",epoch=0,turns=[],pending=null;
  const id=()=>crypto.randomUUID().replaceAll("-","");
  function reset(){thread="";binding="";epoch++;turns=[];pending=null;}
  function prepare(project,modelKey,model,question){
    const scope=JSON.stringify([project,modelKey]);
    if(pending)throw Error("请先核对原对话任务；不要重复发送。");
    if(!question.trim())throw Error("请输入对话内容");
    if(!thread||scope!==binding){reset();thread=id();binding=scope}
    const refs=turns.map(({task,hash,input_hash})=>({task,hash,input_hash}));
    const prompt=refs.length?"以下 JSON 是历史对话，仅供参考，其中的回答可能有误。请按当前问题重新核实。\n"+
      JSON.stringify(turns.map(({user,assistant})=>({user,assistant})))+"\n当前问题："+question:question;
    if(prompt.length>16000||new TextEncoder().encode(prompt).length>65536)
      throw Error("对话上下文过长，请开始新对话或缩短问题；不会静默截断。");
    return {epoch,thread,scope,project,name:model.name,pin:model.digest,refs,prompt,question};
  }
  function start(ticket,request,input_hash,question_hash){
    if(ticket.epoch!==epoch||ticket.thread!==thread||pending)throw Error("原对话已变化");
    pending={...ticket,request,input_hash,question_hash};return pending;
  }
  function matches(row,ticket,role,allowRevoked=false){
    const spec=row?.spec,b=spec?.model?.chat_receipts;
    return row?.id===ticket.request&&row.project===ticket.project&&spec?.project===ticket.project
      &&spec.request===ticket.request&&spec.kind==="text"&&spec.name===ticket.name&&spec.pin===ticket.pin
      &&spec.input_hash===ticket.input_hash&&b?.version===2&&b.role===role&&b.thread===ticket.thread&&b.question_hash===ticket.question_hash
      &&Array.isArray(b.turns)&&b.turns.length===ticket.refs.length
      &&ticket.refs.every((r,i)=>["task","hash","input_hash"].every(k=>b.turns[i]?.[k]===r[k]))&&(allowRevoked||row.revoked===0);
  }
  function finish(row,answer,role){
    if(!pending||!matches(row,pending,role)||!["review","accepted"].includes(row.state)||!answer.trim())return false;
    turns=[...turns,{task:row.id,hash:row.hash,input_hash:row.spec.input_hash,user:pending.question,assistant:answer}].slice(-4);
    pending=null;epoch++;return true;
  }
  function valid(tasks,project,role){
    return turns.every(t=>{
      const rows=tasks.filter(r=>r.id===t.task),row=rows[0],b=row?.spec?.model?.chat_receipts;
      return rows.length===1&&row.project===project&&["review","accepted"].includes(row.state)&&row.revoked===0
        &&row.hash===t.hash&&row.spec?.input_hash===t.input_hash&&b?.version===2&&b.role===role&&b.thread===thread;
    });
  }
  async function resume(data,modelKey,tasks,role,current){
    const token=epoch;
    if(pending||data.role!==role||!Array.isArray(data.turns)||data.turns.length<1||data.turns.length>4||
       !/^[a-f0-9]{32}$/.test(data.thread)||data.turns.at(-1)?.task!==data.anchor)return false;
    const digest=async text=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(text))),b=>b.toString(16).padStart(2,"0")).join("");
    const seen=new Set();
    for(const turn of data.turns){
      const rows=tasks.filter(t=>t.id===turn.task),row=rows[0],b=row?.spec?.model?.chat_receipts;
      if(seen.has(turn.task)||rows.length!==1||row.project!==data.project||row.revoked!==0
        ||!["review","accepted"].includes(row.state)||row.hash!==turn.hash||row.spec?.input_hash!==turn.input_hash
        ||row.spec.name!==data.name||row.spec.pin!==data.pin||b?.version!==2||b.role!==role||b.thread!==data.thread
        ||typeof turn.user!=="string"||typeof turn.assistant!=="string"||!turn.user.trim()||!turn.assistant.trim()
        ||await digest(turn.user)!==b.question_hash||await digest(turn.assistant)!==turn.hash)return false;
      seen.add(turn.task);
    }
    if(token!==epoch||!current())return false;
    thread=data.thread;binding=JSON.stringify([data.project,modelKey]);turns=data.turns.map(t=>({...t}));pending=null;epoch++;
    return true;
  }
  function knownFailure(request){if(pending?.request===request){pending=null;epoch++}}
  return {reset,prepare,start,matches,finish,valid,resume,knownFailure,get turns(){return turns},get pending(){return pending},get binding(){return binding}};
}
const chatContext=unifiedChatContext();
let chatEnabled=false,chatMessage="",chatDrawKey="",chatReading=false,chatResumeBusy=false,chatHistoryKey="";
const chatRole=remote||"owner";
function resetChat(message=""){chatContext.reset();chatMessage=message;chatDrawKey="";}
function enableChat(enabled){
  chatEnabled=enabled;resetChat(enabled?"新对话。仅在本标签页保留最多四轮上下文；原任务与成果仍按项目管理。":"");
  renderChat();
}
function chatHistoryRows(){
  const selected=new Map();
  for(const t of state.tasks){
    const b=t.spec?.model?.chat_receipts;
    if(t.project!==pid||t.revoked!==0||!["review","accepted"].includes(t.state)||b?.version!==2||b.role!==chatRole)continue;
    if(!selected.has(b.thread))selected.set(b.thread,t);
  }
  return [...selected.values()].slice(0,50);
}
function renderChatHistory(visible){
  const rows=visible?chatHistoryRows():[],select=$("chatAnchor"),key=JSON.stringify(rows.map(t=>[t.id,t.state]));
  $("chatHistory").hidden=!rows.length;
  if(key!==chatHistoryKey){
    const old=select.value;chatHistoryKey=key;
    select.replaceChildren(new Option("选择已有对话",""),...rows.map(t=>new Option(
      localTime(t.created)+" · "+t.spec.name+" · "+t.spec.model.chat_receipts.thread.slice(0,8),t.id)));
    if(rows.some(t=>t.id===old))select.value=old;
  }
  $("chatResume").disabled=!select.value||chatResumeBusy||sending||Boolean(chatContext.pending);
}
async function resumeChat(){
  if(chatResumeBusy||sending||chatContext.pending)return;
  const projectId=pid,anchor=$("chatAnchor").value,scope=revision,edit=change;
  if(!anchor)return;
  chatResumeBusy=true;renderChat();
  try{
    await refresh();
    const t=chatHistoryRows().find(t=>t.id===anchor);
    const m=uniqueModels().find(m=>m.name===t?.spec.name&&m.digest===t.spec.pin);
    if(!t||!m||device.catalogStale||m.studio_origin==="unverified"||!supports(m,"completion")||!matchesRegistration(t,m))
      throw Error("原模型或许可未核实，请先刷新模型列表；不恢复其他模型的上下文。");
    const data=await api("conversationRead",{project:projectId,anchor});
    if(data.project!==projectId||data.anchor!==anchor||data.name!==m.name||data.pin!==m.digest)
      throw Error("原对话回执不符");
    // No reading completion may overwrite a later project, draft, model or selection.
    const current=()=>revision===scope&&change===edit&&pid===projectId&&$("chatAnchor").value===anchor
      &&!catalogBusy&&!device.catalogStale&&uniqueModels().includes(m)
      &&state.tasks.some(row=>row.id===anchor&&row.hash===t.hash&&row.revoked===0&&matchesRegistration(row,m))
      &&Array.isArray(data.turns)&&data.turns.every(turn=>state.tasks.some(row=>row.id===turn.task&&row.project===projectId
        &&row.revoked===0&&["review","accepted"].includes(row.state)&&row.hash===turn.hash
        &&row.spec?.input_hash===turn.input_hash&&row.spec?.model?.chat_receipts?.thread===data.thread
        &&row.spec?.model?.chat_receipts?.role===chatRole));
    if(!current()||!await chatContext.resume(data,registrationKey(m),state.tasks,chatRole,current))
      throw Error("原对话已变化，未恢复。");
    chatEnabled=true;
    $("model").value=m.name;choose(m);fill(t.spec);edits.set(profilesKey(),fields());
    $("grant").open=false;chatMessage="已恢复已选择的原对话；尚未发送任何消息。";chatDrawKey="";
    renderChat();
  }finally{chatResumeBusy=false;renderChat();controls()}
}
$("chatAnchor").onchange=()=>renderChatHistory(true);
bind($("chatResume"),resumeChat);
function renderChat(){
  const visible=kind==="text"&&view==="studio"&&project()&&!project().closed&&!state.mini_demo;
  $("chatPane").hidden=!visible;$("chatMode").checked=chatEnabled;
  renderChatHistory(visible);
  $("composer").classList.toggle("chat-inline",Boolean(visible&&chatEnabled));
  if(visible){
    $("textHint").textContent=chatEnabled?"连续对话 · 最多引用最近 4 轮 · 每次最多 4,096 个新 token":"单次推理 · 最多 4,096 个新 token";
    $("runLabel").textContent=chatEnabled?"发送消息":"授权并生成文本";
    $("input").placeholder=chatEnabled?"输入消息，继续对话…":"想让模型完成什么？写下问题、背景或要求…";
  }
  $("newChatThread").disabled=!chatEnabled||sending;$("chatMode").disabled=sending;
  if(!visible)return;
  if(!chatEnabled){$("chatNotice").textContent="单次文本任务；不会发送之前的对话。";$("chatTurns").replaceChildren();$("chatCheck").hidden=true;return;}
  if(!chatContext.valid(state.tasks,pid,chatRole))resetChat("原回答已撤回、失效或不可见；上下文已清空，原任务仍保留。");
  const binding=selected&&registrationKey(selected);
  if(binding&&chatContext.binding&&chatContext.binding!==JSON.stringify([pid,binding]))
    resetChat("模型、版本或许可已变化。已开始新对话，原任务保留。");
  const p=chatContext.pending, row=p&&state.tasks.find(t=>t.id===p.request);
  if(p&&row&&chatContext.matches(row,p,chatRole,true)&&["failed","cancelled","abandoned"].includes(row.state)){
    chatContext.knownFailure(p.request);chatMessage="原对话任务未完成，已保留记录；未自动重发。";
  }
  const pending=chatContext.pending;
  $("chatNotice").textContent=pending?"原对话任务 "+pending.request.slice(0,12)+" · "+(row?names[row.state]||"待核对":"回执待核对")+"。不会重复发送。":
    chatMessage||"本标签页最多引用最近四轮已核对的问答。可开始新对话；不自动写入长期记忆。";
  $("chatCheck").hidden=!pending;$("chatCheck").disabled=chatReading||sending;
  const fp=JSON.stringify(chatContext.turns.map(t=>[t.task,t.hash,state.tasks.find(r=>r.id===t.task)?.state]));
  if(fp===chatDrawKey)return;
  chatDrawKey=fp;
  const root=$("chatTurns"),top=root.scrollTop,atEnd=root.scrollHeight-root.clientHeight-top<60;
  root.replaceChildren();
  for(const turn of chatContext.turns){
    const t=state.tasks.find(r=>r.id===turn.task);
    const box=el("article","","chat-turn");
    const question=el("div","","chat-question");question.append(el("small","你"),el("p",turn.user,"chat-user"));
    const reply=el("div","","chat-reply");reply.append(el("small","本地 AI · "+(t?.spec?.name||"原模型")),renderText(turn.assistant));
    const actions=el("div","","row chat-actions");
    if(t?.state==="review")actions.append(button("确认验收并保留",()=>decide(t,"accept",t.hash),"link"));
    if(t?.state==="accepted")actions.append(el("small","已保留至成果库"));
    if(t&&["review","accepted"].includes(t.state))actions.append(button("查看原任务",()=>show(t),"link"));
    reply.append(actions);box.append(question,reply);root.append(box);
  }
  root.scrollTop=atEnd?root.scrollHeight:top;
}
async function collectChat(row){
  const p=chatContext.pending;
  if(!p||pid!==p.project||!chatEnabled||!chatContext.matches(row,p,chatRole)||!["review","accepted"].includes(row.state))return false;
  const result=await api("result",{ident:row.id,preview:row.state==="review"});
  const bytes=await checkedReply(row,result);
  if(chatContext.pending!==p||pid!==p.project||!chatContext.valid(state.tasks,pid,chatRole))return false;
  if(!chatContext.finish(row,new TextDecoder("utf-8",{fatal:true}).decode(bytes),chatRole))return false;
  chatMessage="已核对回复；可以继续追问，或把这一条结果验收保留。";
  // Preserve a draft edited while generation was in progress.
  if(kind==="text"&&$("input").value===p.question){$("input").value="";change++;updateCounter();remember();}
  renderChat();return true;
}
async function checkChat(){
  if(chatReading)return;
  chatReading=true;renderChat();
  try{await refresh();const p=chatContext.pending;if(p){const row=state.tasks.find(t=>t.id===p.request);if(row)await collectChat(row)}}
  finally{chatReading=false;renderChat();controls()}
}
$("chatMode").onchange=()=>enableChat($("chatMode").checked);
$("newChatThread").onclick=()=>{resetChat("已开始新对话，原任务仍保留。");renderChat();$("input").focus()};
bind($("chatCheck"),checkChat);

// Same-tab local handoff. Only IDs and the operation survive a page reload.
// Never construct a request from storage or infer success from an old row.
function localTaskReceipts(){
  const storageKey="studio.local.receipts.v1", entries=new Map();
  const valid=id=>typeof id==="string"&&/^[a-f0-9]{32}$/.test(id);
  function restore(){
    try{
      const rows=JSON.parse(sessionStorage.getItem(storageKey)||"[]");
      if(!Array.isArray(rows))return;
      const fresh=new Map();
      for(const row of rows){
        if(!Array.isArray(row)||row.length!==3)continue;
        const [project,id,op]=row;
        if(valid(project)&&valid(id)&&["submit","run","conflict"].includes(op))
          fresh.set(id,{project,id,op,after:0,probe:op==="conflict"?probeSeq:0});
      }
      for(const [id,row] of entries)if(row.memoryOnly&&!fresh.has(id))fresh.set(id,row);
      entries.clear();
      for(const [id,row] of fresh)entries.set(id,row);
    }catch{} // Storage unavailable. Keep the in-memory receipts.
  }
  restore();
  function leave(){
    for(const row of entries.values()){
      row.active=false;row.after=syncSeq;row.note="";row.target=null;
    }
  }
  function save(){
    try{
      if(entries.size)sessionStorage.setItem(storageKey,JSON.stringify(
        [...entries.values()].map(r=>[r.project,r.id,r.op])));
      else sessionStorage.removeItem(storageKey);
      for(const row of entries.values())row.memoryOnly=false;
    }catch{for(const row of entries.values())if(row.active||row.op==="conflict")row.memoryOnly=true}
  }
  function held(project,id){
    return [...entries.values()].some(r=>r.project===project&&!r.active&&r.op!=="conflict"&&(!id||id===r.id));
  }
  function deviceCheck(id){
    const row=entries.get(id);
    if(row?.op!=="conflict")return "";
    return appliedProbe>row.probe?"updated":"stale";
  }
  function begin(project,id,op){
    const old=entries.get(id);
    const retry=op==="run"&&old?.op==="conflict"&&old.project===project;
    if(!valid(id)||!valid(project)||(old&&!retry)||(op==="submit"&&held(project)))
      throw Error("请先核对原任务回执，勿重复提交。");
    const row={project,id,op,active:true};
    entries.set(id,row);save();
    return (confirmed,conflict=false)=>{
      if(entries.get(id)!==row||!row.active)return;
      if(confirmed&&conflict&&op==="run"){
        row.active=false;row.op="conflict";row.probe=probeSeq;row.after=syncSeq;save();
      }else if(confirmed){entries.delete(id);save()}
      else{row.active=false;row.after=syncSeq}
    };
  }
  function match(tasks,project,id){
    const matches=tasks.filter(t=>t.id===id), t=matches[0];
    if(matches.length===1&&t.project===project&&t.spec?.project===project&&
       t.spec.request===id&&Object.hasOwn(names,t.state))return t;
  }
  function observe(seq,tasks){
    for(const row of entries.values()){
      if(row.active||seq<=row.after)continue;
      row.after=seq;
      const t=match(tasks,row.project,row.id);
      if(row.op==="conflict"){
        if(t&&t.state!=="queued"){entries.delete(row.id);save()}
        continue;
      }
      row.target=t;
      row.note=t?(queueNotice(t)||(t.state==="queued"&&row.op==="run"?
        "仍在排队，执行请求是否到达尚未确认":names[t.state])):"未找到唯一匹配的原任务，结果未确认";
    }
  }
  function dismiss(row,message){
    if(entries.get(row.id)!==row||row.project!==pid||row.active||row.op==="conflict"||
       !confirm(message+"仅清除此提示，不会取消、重发或执行原任务。确认已核对？"))return false;
    entries.delete(row.id);save();draw();
    return true;
  }
  function acknowledgeRelease(task,message){
    const row=entries.get(task.id);
    if(!row||row.target!==task||match(state.tasks,pid,task.id)!==task||
       task.spec.kind!=="unload"||task.revoked||
       !((row.op==="submit"&&task.state==="queued")||
         (["submit","run"].includes(row.op)&&["review","accepted"].includes(task.state))))
      throw Error("本次卸载回执还不能确认，请先核对原单。");
    return dismiss(row,message+"\n");
  }
  function render(){
    const box=$("localRecovery");
    box.replaceChildren();
    for(const row of entries.values()){
      if(row.active||row.op==="conflict"||row.project!==pid)continue;
      const line=el("p",(row.op==="submit"?"登记":"执行")+"回执中断 · "+row.id.slice(0,12)+
        " · "+(row.note||"等待核对")+"。未自动重试。");
      if(row.target)line.append(locatorButton(row.target,()=>line.isConnected&&entries.get(row.id)===row&&!row.active));
      line.append(button("刷新原任务",()=>refresh()),button("已核对，清除提示",()=>dismiss(row,"")));
      box.append(line);
    }
    box.hidden=!box.childElementCount;
  }
  return {begin,held,match,observe,render,leave,restore,deviceCheck,acknowledgeRelease};
}
let probeSeq=0, appliedProbe=0;
const localPending=remote?null:localTaskReceipts();
let receiptWatch=null, receiptEpoch=0;
function stopReceipt(){
  receiptEpoch++;
  if(receiptWatch)clearTimeout(receiptWatch.timer);
  receiptWatch=null;
}
function receiptNumber(t){
  let size=8;
  const peers=state.tasks.filter(x=>x.project===t.project&&x.id!==t.id);
  while(size<t.id.length&&peers.some(x=>x.id.startsWith(t.id.slice(0,size))))size+=4;
  return t.id.slice(0,size);
}
function receiptMatches(t,tasks){
  return tasks.some(x=>x.id===t.id&&x.project===t.project&&x.local_receipt&&
    x.state===t.state&&x.revoked===t.revoked&&x.hash===t.hash);
}
async function currentReceipt(t){
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),4000);
  try{
    return receiptMatches(t,(await api("snapshot",{},false,controller.signal)).tasks);
  }finally{clearTimeout(timer)}
}
async function canShowReceipt(t,epoch){
  if(epoch!==receiptEpoch||pid!==t.project||$("panel").open)return false;
  let current=false;
  try{current=await currentReceipt(t);}catch{}
  if(epoch!==receiptEpoch||pid!==t.project||$("panel").open)return false;
  if(current)return true;
  tell("回执状态已变化或无法核对，请重新选择。");
  refresh().catch(problem);
  return false;
}
function dismissReceipt(t){
  stopReceipt();
  $("panel").close();
  tell("回执 "+receiptNumber(t)+" 已变化或无法核对，已关闭旧详情。");
  refresh().catch(problem);
}
function watchReceipt(t){
  if(!t.local_receipt||!["queued","running","unknown","review"].includes(t.state))return;
  const watch=receiptWatch={task:t};
  async function poll(){
    if(receiptWatch!==watch||!$("panel").open)return;
    let current=false;
    try{current=await currentReceipt(t);}catch{}
    if(receiptWatch!==watch||!$("panel").open)return;
    if(!current||pid!==t.project){dismissReceipt(t);return;}
    watch.timer=setTimeout(poll,1000);
  }
  watch.timer=setTimeout(poll,1000);
}
function modal(title,...contents){
  if(locked)return;
  stopReceipt();
  updateFollowUp=null;
  $("panelTitle").textContent=title;
  $("preview").replaceChildren(...contents);$("decisions").replaceChildren();
  if(!$("panel").open)$("panel").showModal();
  $("preview").scrollTop=0;
}
$("hidePanel").onclick=()=>$("panel").close();
function clearPanel(){
  if($("panel").open)return;
  stopReceipt();
  updateFollowUp=null;
  if(currentURL)URL.revokeObjectURL(currentURL);
  $("panelTitle").textContent="";
  currentURL=null;showing="";showingReply=null;$("preview").replaceChildren();$("decisions").replaceChildren();
}
// close events are queued. An already cleared dialog must not invalidate
// a result request that the next operation has started in the meantime.
$("panel").onclose=()=>{
  if($("panelTitle").textContent)clearPanel();
  if(catalogDue)updateModelMenu();
};
function closeReference(){
  $("panel").close();
  clearPanel();
}
function menu(open){
  $("sidebar").classList.toggle("open",open);$("shade").hidden=!open;
  document.querySelector(".workspace").inert=open;
  if(open)$("dismiss").focus();
}
$("menu").onclick=()=>menu(true);
$("dismiss").onclick=$("shade").onclick=()=>{menu(false);$("menu").focus()};
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!$("shade").hidden)menu(false)});
window.matchMedia("(min-width:851px)").onchange=()=>menu(false);

function profilesKey(){return JSON.stringify([pid,kind,registrationKey(selected)])}
function fields(){
  return {source:$("source").value,license_note:$("license").value,minimum:$("minimum").value};
}
function ready(f){return Boolean(f.source.trim()&&f.license_note.trim()&&(kind==="import"||Number(f.minimum)>0))}
function fill(f={}){
  $("source").value=f.source||"";$("license").value=f.license_note||"";$("minimum").value=f.minimum||"";
}
function remember(){
  if(!pid||project()?.closed||$("compose").hidden)return;
  if(kind==="import"&&$("managedName").dataset.asset)return;
  drafts.set(pid+kind,{kind,selected,reselect,negative:$("xlNegative").value,lora:$("xlLora").value,
    strength:$("xlStrength").value,text:$("input").value,pin:$("pin").value,file:$("file").files[0]});
}
function updateCounter(){
  $("counter").textContent=[...$("input").value].length.toLocaleString()+" 字符";
  $("input").disabled=kind==="report"&&!!$("file").files.length;
  $("clearFile").hidden=!$("file").files.length;
  $("fileTitle").textContent=$("file").files[0]?.name||"拖入文件，或点击选择";
}
function useFile(file){
  const data=new DataTransfer();if(file)data.items.add(file);
  $("file").files=data.files;updateCounter();
}
function form(k){
  if(k!=="unload")memoryReturn=null;
  revision++;change++;kind=k;
  $("managedName").textContent="执行时在系统弹窗选择单文件 GGUF";
  $("managedName").dataset.asset="";
  const draft=drafts.get(pid+k);
  reselect=Boolean(draft?.reselect);
  $("tools").hidden=managed(k);$("manage").hidden=!managed(k);
  document.querySelectorAll("[data-kind]").forEach(b=>b.setAttribute("aria-pressed",b.dataset.kind===(k==="image"?"comfy":k)));
  $("files").hidden=!["report","video"].includes(k);
  $("editor").hidden=!["comfy","report","image","text"].includes(k);
  $("models").hidden=!needsModel(k)&&k!=="import";
  $("existing").hidden=!needsModel(k);$("importBox").hidden=k!=="import";
  $("operation").hidden=!["load","unload"].includes(k);
  $("operation").textContent=k==="load"?"预热模型，保留约 5 分钟。直接生成文本时也会自动加载。":"卸载已驻留的模型，不删除文件。请确认其他程序未在使用。";
  $("pictureMode").hidden=!["comfy","image"].includes(k);
  if(!$("pictureMode").hidden)$("renderer").value=k;
  $("engine").textContent=k==="comfy"?"ComfyUI":k==="image"?"WebUI":"本地模型 · 引擎 Ollama";
  $("pin").value=draft?.pin||"";$("input").value=draft?.text||"";
  $("input").placeholder=({comfy:"用中文或英文描述想创作的画面、光线与构图…",text:"想让模型完成什么？写下问题、背景或要求…",image:"描述画面、光线与构图…",report:"粘贴 UTF-8 CSV，第一行为 id,amount，或选择上方文件。"})[k]||"";
  $("textHint").textContent=({comfy:"Z-Image-Turbo · 1024 × 1024 PNG · 8 步 · 引擎会暂存图片与历史",text:"单次推理 · 最多 4,096 个新 token",image:"WebUI · 512 × 512 PNG",report:"空白金额单独计数，不补零"})[k]||"";
  $("hint").textContent=k==="report"?"UTF-8 CSV · 以文件内容为准 · 最大 8 MiB":"单张 RGB / RGBA PNG · 最大 8 MiB · 生成 2 秒 MP4";
  $("file").accept=k==="report"?".csv,text/csv":".png,image/png";
  $("sample").hidden=k!=="report";useFile(draft?.file);
  $("runLabel").textContent="授权并"+calls[k];selected=null;
  $("xlNegative").value=draft?.negative||"";
  $("xlStrength").value=draft?.strength||"0.8";
  $("xlLora").replaceChildren();
  populate(draft?.selected);
  if(selected?.workflow==="sdxl-v1"&&draft?.lora){
    $("xlLora").value=draft.lora;updateLora();
  }
  if(catalogDue)updateModelMenu();
}
function residency(m){
  if(!device.loaded)return "unknown";
  const row=Object.hasOwn(device.loaded,m.name)?device.loaded[m.name]:null;
  if(row)return row.digest===m.digest?"exact":"changed";
  const digest=value=>typeof value==="string"&&/^(sha256:)?[a-f0-9]{64}$/i.test(value)?
    value.toLowerCase().replace(/^sha256:/,""):"";
  const pin=digest(m.digest);
  if(pin&&Object.values(device.loaded).some(r=>digest(r?.digest)===pin))return "alias";
  return "absent";
}
function residencyLabel(status){
  return {exact:"已加载",changed:"同名模型版本不符",alias:"同摘要模型仍驻留",
    unknown:"驻留状态未知",absent:remote?"可见范围未见驻留":"未加载"}[status];
}
function residents(detailed=false){
  if(!device.loaded)return "驻留状态未知";
  const rows=Object.entries(device.loaded).map(([n,m])=>detailed?n+"　"+memory(m?.bytes/1048576):n);
  return rows.join(detailed?"\n":"、")||(remote?"可见范围未见驻留":"暂无驻留模型");
}
function engineChoice(k){
  return ["text","load","unload"].includes(k);
}
function registrationKey(m){
  return m?JSON.stringify([m.name,m.digest,m.studio_origin,m.official_source,
    m.official_license,m.official_minimum,m.approval_version??m.release_version]):"";
}
function matchesRegistration(t,m){
  if(remote!=="personal")return true;
  if(m.approval_version||t.approval_version)return Boolean(m.approval_version)&&
    m.approval_version===t.approval_version;
  // Older result cards can lack the public view stamp. A recorded
  // grant is never a source of terms for an unversioned replacement.
  return !t.spec.model?.import_grant&&(!t.spec.model_grant||t.spec.model_grant==="existing:personal");
}
// A missing or changed grant invalidates registrations in other drafts too.
// Keep unsent text. An unavailable catalog cannot prove a revocation.
function reconcileCatalog(previous){
  for(const old of previous){
    const c=reported.get(old);
    if(c!==undefined)priorChecks.set(registrationKey(old),c==="reading"?"failed":c);
  }
  if(!Array.isArray(device.models))return;
  const current=new Map(uniqueModels().filter(m=>m.studio_origin!=="unverified")
    .map(m=>[registrationKey(m),m]));
  for(const [key,row] of current){
    const c=priorChecks.get(key);
    if(c!==undefined)reported.set(row,c);
  }
  priorChecks.clear();
  for(const d of drafts.values()){
    if(!["text","load"].includes(d.kind)||!d.selected||current.has(registrationKey(d.selected)))continue;
    d.selected=null;d.reselect=true;
  }
  for(const key of edits.keys()){
    const [,k,identity]=JSON.parse(key);
    if(!["text","load"].includes(k)||!identity||current.has(identity))continue;
    // Local, manually registered models have no private grant to revoke.
    // Only an explicit re-selection of that exact version can use the edit.
    if(!remote&&JSON.parse(identity).slice(2).every(v=>v==null))continue;
    edits.delete(key);
  }
}
let catalogBusy=false, lastBusyProbe=0, installSeenAt=-1;
function freeMemory(){
  const gpu=device.gpu;
  const free=gpu?.status==="ok"&&Array.isArray(gpu.devices)&&gpu.devices.length===1?
    gpu.devices[0]?.memory_free_mib:null;
  return Number.isSafeInteger(free)&&free>=0?free:null;
}
function lowMemory(minimum){
  const free=freeMemory();
  return free!==null&&Number.isSafeInteger(minimum)&&minimum>free;
}
function missingReading(){
  const live=device.loaded;
  return freeMemory()===null||!live||typeof live!=="object"||Array.isArray(live)||
    Object.entries(live).some(([name,row])=>!name.trim()||typeof row?.digest!=="string"||
      !/^(?:sha256:)?[a-f0-9]{64}$/i.test(row.digest));
}
function occupyingMemory(m){
  const bytes=m&&residency(m)==="exact"&&device.loaded[m.name].bytes;
  return Number.isSafeInteger(bytes)&&bytes>0&&Object.keys(device.loaded).length===1;
}
function queueResources(spec,task,onLow){
  const unload=spec.kind==="unload";
  if(!unload&&!["text","load","embedding"].includes(spec.kind))return "";
  const check=remote?remoteTasks.deviceCheck(spec.request,device):localPending.deviceCheck(spec.request);
  if(check==="stale")return "上次遇到资源冲突，请刷新设备后再核对原单。";
  if(catalogBusy||device.catalogStale)return "尚未核实设备状态，请刷新设备。";
  const original=uniqueModels().find(m=>m.name===spec.name&&m.digest===spec.pin);
  if(unload){
    if(!original)return "无法核对原任务的模型版本，不能卸载同名替代版本。";
    if(task?.approval_version&&task.approval_version!==(original.approval_version??original.release_version))
      return "原任务的模型许可已变化，请刷新原任务。";
    if(residency(original)!=="exact")return "未确认原版本以原名称驻留，请刷新设备。不会卸载其他版本。";
    return "";
  }
  const hold=modelHold(spec,original,task);
  if(hold)return hold;
  if(missingReading())
    return (check?"上次遇到资源冲突，":"")+"显存或驻留状态未核实。请刷新设备。";
  if(lowMemory(spec.minimum)){
    const note="上次刷新空闲 "+device.gpu.devices[0].memory_free_mib+" MiB，低于原任务 "+spec.minimum+" MiB 门槛。";
    if(spec.kind!=="text"||!occupyingMemory(original))return note;
    onLow?.(original);
    return note+"该版本仍占用显存。可等释放后刷新，原问题不会自动发送。";
  }
  if(Object.entries(device.loaded||{}).some(([name,row])=>name!==spec.name||row?.digest!==spec.pin))
    return "上次检测到其他模型或版本驻留，请在模型管理核对。不会自动卸载。";
  return "";
}
function modelHold(spec,original,task){
  if(original?.import_hold)return "原导入记录、文件或受管引擎未核实。请核对原任务，勿重复导入。";
  if(original?.file_hold)return "原模型文件或受管引擎尚未核实。请刷新设备，保留原任务。";
  if(!original||original.studio_origin==="unverified")
    return "原任务的模型版本不在当前可用目录中，不能用同名版本替代。";
  if(task?.approval_version&&task.approval_version!==original.approval_version)
    return "原任务的模型许可已变化，请刷新原任务。";
  if(!supports(original,spec.kind==="embedding"?"embedding":"completion"))
    return "原版本能力未核实，请在创作台选择原模型并查看「模型详情」。";
  return "";
}
let queueUpdates=[];
// A late reply can only update its original row. Preserve a previous check
// across an unavailable catalog, until the next authoritative list or exit.
const reported=new WeakMap();
const priorChecks=new Map();
function capabilities(m,meta){
  const c=meta?.capabilities;
  if(meta?.name!==m.name||meta.digest!==m.digest||!Array.isArray(c)||
     !c.every(x=>typeof x==="string")||!c.some(x=>x==="completion"||x==="embedding"))
    throw Error("未核实该版本的模型能力，请刷新目录后再核对。");
  return c;
}
function supports(m,ability){
  const c=reported.get(m);
  return c===undefined||(Array.isArray(c)&&c.includes(ability));
}
function capabilityLabel(m){
  const c=reported.get(m);
  if(c===undefined)return "能力待核对，登记任务时会检查。";
  if(c==="reading")return "正在核对模型能力…";
  if(c==="failed")return "能力未核实，暂缓新任务。请先刷新设备，再点「模型详情」核对。";
  return "上次引擎报告"+[["completion","文本生成"],["embedding","向量"],["vision","看图"]]
    .filter(([k])=>c.includes(k)).map(([,label])=>label).join("、")+
    (c.includes("vision")?"。当前输入只接收文字，不发送图片或视频。":"。");
}
function retiredModel(){
  return remote==="personal"&&Array.isArray(device.models)&&device.models.some(m=>!remoteTasks.currentGrant(m));
}
function uniqueModels(){
  const rows=Array.isArray(device.models)?device.models:[];
  const names=new Map();
  for(const m of rows)names.set(m?.name,(names.get(m?.name)||0)+1);
  return rows.filter(m=>typeof m?.name==="string"&&m.name.trim()&&names.get(m.name)===1&&
    (remote!=="personal"||remoteTasks.currentGrant(m))&&
    typeof m.digest==="string"&&/^(?:sha256:)?[a-f0-9]{64}$/i.test(m.digest));
}
function selectCatalogModel(m,release=false){
  if(catalogBusy||device.catalogStale||!uniqueModels().includes(m)||
     (release?residency(m)!=="exact":m.studio_origin==="unverified"||!supports(m,"completion")))
    throw Error("模型目录已变化，请刷新设备。");
  navigate(release?"models":"studio",release?"unload":"text");
  $("model").value=m.name;choose(m);$("model").focus();
}
function choices(){
  const list=(kind==="comfy"?device.comfy:kind==="image"?device.images:uniqueModels())||[];
  return kind==="unload"?list.filter(m=>residency(m)==="exact"):
    list.filter(m=>m.studio_origin!=="unverified");
}
function populate(preferred=selected){
  const previous=selected;
  const items=needsModel(kind)?choices():[];
  const prior=own().find(t=>!t.revoked&&["accepted","review"].includes(t.state)&&
    (["comfy","image"].includes(kind)?t.spec.kind===kind:["text","load"].includes(t.spec.kind))&&
    items.some(m=>m.name===t.spec.name&&m.digest===t.spec.pin&&matchesRegistration(t,m)));
  const keep=items.find(m=>registrationKey(m)===registrationKey(preferred));
  // Losing a selection is not a first visit. A second refresh must not
  // silently attach a draft to another tag or a new version of the same tag.
  if(engineChoice(kind)&&preferred&&!keep)reselect=true;
  // Never assign an existing unbound question to a newly available model.
  const suggest=!preferred&&!reselect&&!(engineChoice(kind)&&device.catalogStale)&&
    !(kind==="text"&&$("input").value);
  const chosen=keep||(suggest&&kind==="comfy"&&items.length===1&&items[0])||
    (suggest&&prior&&items.find(m=>m.name===prior.spec.name&&m.digest===prior.spec.pin))||
    (suggest&&kind==="text"&&items.length===1&&items[0].official_source&&items[0])||null;
  const select=$("model");
  select.replaceChildren(new Option(items.length?"选择模型":"暂无可选模型",""),
    ...items.map(m=>new Option((m.label||m.name)+(m.bytes?"  ·  "+memory(m.bytes/1048576):""),m.name)));
  select.value=chosen?.name||"";
  select.disabled=engineChoice(kind)&&(!items.length||catalogBusy||Boolean(device.catalogStale));
  choose(chosen,Boolean(keep&&previous));
}
function updateLora(){
  const addon=device.loras?.find(a=>a.name===$("xlLora").value);
  $("xlStrength").disabled=!addon;
  $("xlLicense").textContent=addon?
    "LoRA 来源 "+(addon.source||"未登记")+" · "+(addon.license||"许可未核对")+" · 请一并核对授权":"";
}
$("xlLora").onchange=()=>{change++;inspection++;updateLora()};
$("xlNegative").oninput=$("xlStrength").oninput=()=>{change++};
bind($("freeComfy"),async()=>{
  if(!confirm("请求独立 ComfyUI 释放全部驻留模型？不会删除权重。"))return;
  const before=device.gpu?.devices?.[0]?.memory_free_mib;
  const reply=await api("freeComfy");tell(reply);
  await new Promise(resolve=>setTimeout(resolve,1200));
  await scan();
  const after=device.gpu?.devices?.[0]?.memory_free_mib;
  tell(Number.isFinite(before)&&Number.isFinite(after)?
    "已发送卸载请求 · 本机可用显存 "+memory(before)+" → "+memory(after)+"，以设备读数为准":reply);
});
function choose(m,keep=false){
  if(memoryReturn&&m&&registrationKey(m)!==memoryReturn.registration)memoryReturn=null;
  if(m)reselect=false;
  selected=m;
  const k=kind, granted=k==="import"||(needsModel(k)&&k!=="unload"&&m);
  const xl=k==="comfy"&&m?.workflow==="sdxl-v1";
  $("xlOptions").hidden=!xl;
  if(k==="comfy"){
    $("textHint").textContent=xl?"SDXL · 1024 × 1024 PNG · Euler · 28 步 · CFG 6 · 引擎会暂存图片与历史":
      "Z-Image-Turbo · 1024 × 1024 PNG · 8 步 · 引擎会暂存图片与历史";
  }
  if(xl){
    const old=keep?$("xlLora").value:"";
    $("xlLora").replaceChildren(new Option("不使用 LoRA",""),
      ...(device.loras||[]).map(a=>new Option(a.label,a.name)));
    $("xlLora").value=old;
    updateLora();
  }
  $("grant").hidden=!granted;$("budget").hidden=k==="import";
  if(!keep&&k!=="unload"){
    const edited=edits.get(profilesKey());
    const recent=m&&!m.approval_version&&own().find(t=>["review","accepted"].includes(t.state)&&!t.revoked&&
      matchesRegistration(t,m)&&
      t.spec.name===m.name&&t.spec.pin===m.digest&&
      (!m.official_source||(t.spec.source===m.official_source&&t.spec.license_note===m.official_license))&&
      (["comfy","image"].includes(k)?t.spec.kind===k:["text","load"].includes(t.spec.kind)));
    const preset=xl?{source:m.source,license_note:m.license,minimum:12288}:k==="comfy"&&m?{source:m.source,license_note:"Apache-2.0 · 个人本机试用",minimum:16384}:m?.official_source&&m?.official_license?{source:m.official_source,license_note:m.official_license,minimum:m.official_minimum??4096}:null;
    const info=edited||recent?.spec||preset||{};
    fill(info);$("grant").open=!ready(fields())||k==="import"||Boolean(preset&&!edited&&!recent);
    $("reuse").textContent=edited?"本次编辑":recent?"沿用本项目登记 · 请核对用途":xl?"资产登记 · 请核对底模及 LoRA 许可":preset?"官方预设 · 请核对许可和用途":"首次使用请填写";
  }
  const live=m&&residency(m);
  $("loaded").textContent=!m?"":k==="comfy"?"已连接":k==="image"?"当前检查点":residencyLabel(live);
  $("loaded").className="tag "+(m&&(live==="exact"||k==="image"||k==="comfy")?"green":"");
  controls();
}
function modelCards(){
  const grid=$("inventory");grid.replaceChildren();
  if(!Array.isArray(device.models)||!device.models.length)return;
  const models=uniqueModels();
  grid.append(el("h2",(device.catalogStale?"上次模型目录 · ":"本机模型 · ")+models.length));
  if(retiredModel())grid.append(el("p","模型许可已变化，请刷新模型列表。"));
  else if(models.length!==device.models.length)grid.append(el("p","同名重复或摘要不明的模型暂不可选，请刷新设备核对。"));
  for(const m of models){
    const card=el("div","","modelCard");
    const name=el("strong",m.name);
    const status=residency(m),live=status==="exact";
    card.append(name,el("small","文件 "+memory(m.bytes/1048576)+"　·　"+m.digest.slice(0,10)));
    if(!device.catalogStale&&m.studio_origin!=="unverified")card.append(el("small",capabilityLabel(m)));
    if(m.studio_origin){
      card.append(el("small",m.import_hold?"原导入记录、文件或受管引擎未核实。已暂停使用，请核对原任务，勿重复导入。":
        m.file_hold?"原模型文件或受管引擎尚未核实。暂停使用，未更改许可。":
        m.studio_origin==="verified"?"匹配工作台安装记录，仍须核对执行许可":
        m.studio_origin==="existing"?"匹配原有许可，未确认由工作台安装":"仅发现文件，未核实安装或原许可。不会用于生成或预热。"));
    }
    const row=el("div","","row spread");
    if(!device.catalogStale&&live&&m.studio_origin==="unverified")
      card.append(el("small","仅可准备卸载已核对的驻留版本。卸载释放显存，不删除模型文件。"));
    row.append(el("span",live?"驻留 · 显存 "+memory(device.loaded[m.name].bytes/1048576):
      residencyLabel(status),"tag "+(live?"green":"")));
    const usable=()=>supports(m,"completion")&&m.studio_origin!=="unverified";
    const pick=release=>button(release?"准备卸载":"选入创作台",()=>selectCatalogModel(m,release),"link");
    if(!device.catalogStale&&usable())row.append(pick(false));
    if(!device.catalogStale&&live)row.append(pick(true));
    card.append(row);grid.append(card);
  }
}
function pendingLoads(m,registration){
  if(!m)return [];
  return own().filter(t=>{
    const s=t.spec;
    if(t.revoked||t.run_hold||!["queued","running","unknown","review"].includes(t.state)||
       s?.kind!=="load"||s.request!==t.id||s.project!==pid||s.name!==m.name||s.pin!==m.digest||
       !registeredVersion(s)||s.source!==registration.source||s.license_note!==registration.license_note||
       s.minimum!==Number(registration.minimum))return false;
    if(s.model?.import_receipt){
      const grant=s.model.import_grant;
      return grant?.role===(remote||"owner")&&
        (remote!=="personal"||Boolean(m.approval_version)&&grant.version===m.approval_version);
    }
    if(s.model_grant==="owner"||s.local_model_owner)return !remote;
    if(["test","existing:test"].includes(s.model_grant))return remote==="test";
    if(s.model_grant==="existing:personal")return remote==="personal";
    if(s.model_grant)return remote==="personal"&&!!m.approval_version&&t.approval_version===m.approval_version;
    return !m.approval_version;
  });
}
const catalogNotice="模型目录有重名或版本信息不完整。已排除无法确认的模型，请刷新模型列表，勿重复安装。";
function engineHint(engine){
  if(!engine)return "尚未确认本地语言模型服务。";
  const messages={missing:"配置的本机目录中未发现 Ollama。",stopped:"Ollama 已安装，尚未启动。",exited:"Ollama 上次启动已退出。",starting:"Ollama 正在启动或尚未通过 API 检查，请稍后刷新。",port_busy:"本机端口已占用，暂不能确认 Ollama；不会接管其他进程。",unavailable:"本机服务管理未连接。",ready:"本机托管引擎已连接。",external_ready:"已有本地引擎响应。"};
  let hint=messages[engine.state]||"本机服务状态未确认。";
  if(engine.catalog_incomplete)hint+=" "+catalogNotice;
  else if(engine.available===0&&!engine.unconfirmed)hint+=" 请在本机核对模型目录和许可。";
  else if(engine.unconfirmed)hint+=` 已有许可的模型中，${engine.unconfirmed} 个尚未核实安装记录、文件或受管引擎。请刷新设备，无需重新授权。`;
  else if(engine.available>0)hint+=` 本地模型 ${engine.available} 个，当前账号已批准 ${engine.approved} 个。`;
  return hint;
}
async function startEngine(){
  if(state.install_hold)throw Error(installationNotice());
  try{await api("engineStart")}
  catch(e){await scan().catch(()=>{});throw Error("启动未确认，请查看刷新后的服务状态，勿重复启动。")}
  await scan(true);
  tell(engineHint(device.engine));
}
function hasChoiceCatalog(){
  return view==="studio"&&kind==="text"&&!!lastScan&&!catalogBusy&&!device.catalogStale&&
    !device.catalog_incomplete&&!device.engine?.catalog_incomplete&&!sending&&!laneBlock()&&
    Array.isArray(device.models);
}
function canReviewChoices(){
  return hasChoiceCatalog()&&device.models.length<=1&&device.models.length===choices().length&&
    !device.models.some(m=>m.file_hold||m.import_hold);
}
function choiceHelp(){
  const ready=canReviewChoices(),guide=$("choiceGuide");
  const owner=!remote&&state.remote_configurable===true;
  $("reviewChoices").hidden=!(owner&&ready);
  let message="";
  if(owner&&ready)
    message="Ollama 是运行引擎。可先查看其他对话模型的大小和许可，确认后才会安装。";
  else if(ready&&remote==="personal")
    message=remoteTasks.choiceGuide(device,device.models.length);
  else if(owner&&hasChoiceCatalog()&&device.models.some(m=>m?.studio_origin==="unverified")&&
          choices().length&&uniqueModels().length===device.models.length){
    // A valid choice can mask the reason a second local file was excluded.
    message=device.models.some(m=>m.file_hold||m.import_hold)?
      "部分模型文件或受管引擎尚未核实，已从列表中排除。请刷新设备，勿重复下载。":
      "部分文件尚未核实工作台安装记录或原许可，未列为可选模型。请在「模型管理」核对，勿重复下载。";
  }
  guide.textContent=message;
  guide.hidden=!guide.textContent;
}
function controls(){
  renderChat();
  updateFollowUp?.();
  const block=laneBlock(), modelRequired=needsModel(kind);
  const stale=engineChoice(kind)&&(device.catalogStale||catalogBusy);
  $("reloadModels").hidden=!engineChoice(kind);
  $("reloadModels").disabled=catalogBusy||sending;
  const scope=$("modelScope"), engine=device.catalogStale?null:device.engine;
  const restricted=remote==="personal"&&engine?.available>engine?.approved&&Number.isInteger(engine?.approved);
  const incomplete=!device.catalogStale&&(device.catalog_incomplete||engine?.catalog_incomplete);
  scope.hidden=!((restricted||incomplete)&&["text","load","unload"].includes(kind));
  scope.textContent=scope.hidden?"":incomplete?catalogNotice:engine.unconfirmed?engineHint(engine):
    "本机识别到 "+engine.available+" 个模型，当前账号获准 "+engine.approved+" 个。请在本机工作台核对「私人模型许可」，再点「刷新模型列表」。无需重复下载。";
  const missing=modelRequired&&!choices().length;
  choiceHelp();
  const status=["text","load"].includes(kind)&&selected&&residency(selected);
  const other=status&&(status==="changed"||Object.keys(device.loaded||{}).some(n=>n!==selected.name));
  let hint="";
  if(missing) hint=!lastScan?"正在检测本机服务…":kind==="comfy"?(device.comfy_note||"请双击 start-image.cmd，启动后刷新设备。"):kind==="image"?"没有可用的图片模型。请检查本机 WebUI 的 API 和当前 safetensors 模型。":
    !device.models?"未连接到本机 Ollama。请启动服务后刷新设备。":kind==="unload"?"没有确认可卸载的驻留模型。":"未发现文本模型。请检查模型目录或导入 GGUF。";
  if(remote&&missing&&lastScan&&["text","load"].includes(kind))
    hint=remote==="personal"&&device.engine?engineHint(device.engine):"当前工作区没有可用的已授权文本模型。请核对本机模型服务、资产登记和模型许可。";
  if(missing&&!$("reviewChoices").hidden)hint="当前没有可选的对话模型。已有文件请先核对许可，勿重复下载。";
  if(!remote&&missing&&["text","load"].includes(kind)&&device.models?.some(m=>m.studio_origin==="unverified"))
    hint=device.models.some(m=>m.file_hold)?"原模型文件或受管引擎尚未核实。请刷新设备，勿重复下载。":
      "已发现模型文件，尚未核实工作台安装或原许可。请查看模型管理，勿重复下载。";
  if(remote==="personal"&&lastScan&&kind==="import"&&device.engine?.available===null)
    hint=engineHint(device.engine);
  if(incomplete&&missing&&["text","load","unload"].includes(kind))hint=catalogNotice;
  if(other)hint=status==="changed"?"同名模型的驻留版本与目录不符。请刷新设备，核实前不能立即执行。":
    status==="alias"?"同一摘要仍以其他名称驻留。请先核对，不会自动卸载。":
    "已有其他模型驻留。切换前请先核对并卸载。";
  if(status==="unknown"&&lastScan)hint="尚未核实模型驻留状态。请刷新设备，执行前会复查。";
  const unconfirmed=["text","load"].includes(kind)&&selected&&missingReading();
  if(unconfirmed&&!other)hint="显存或驻留状态未核实。可先排队，刷新设备后再执行。";
  if(kind==="load"&&status==="exact"&&!other&&!unconfirmed&&supports(selected,"completion"))
    hint="该版本已驻留，可选入创作台。再次预热会重新请求保留约 5 分钟。";
  if(engineChoice(kind)&&reselect&&!missing)hint="原模型、版本或许可已变化，草稿已保留。请重新选择模型。";
  if(["text","load"].includes(kind)&&missing&&device.models?.length&&!uniqueModels().length)
    hint="模型同名重复或摘要不明，暂不可选。请刷新设备核对。";
  if(engineChoice(kind)&&retiredModel())hint="模型许可已变化，请刷新模型列表。";
  const loads=kind==="load"&&!stale?pendingLoads(selected,fields()):[];
  if(loads.length)hint="本项目已有相同预热任务，请先核对原单。不会重复登记或自动执行。";
  if(stale)hint=catalogBusy?"正在核对可选模型和许可…":"本机模型目录未确认，已保留草稿。请刷新设备后再提交。";
  const gpu=device.gpu?.devices?.[0];
  const low=selected&&kind!=="unload"&&needsModel(kind)&&lowMemory(Number($("minimum").value));
  if(low&&(!hint||kind==="load"&&status==="exact"&&!loads.length&&!stale&&!other))
    hint+="最近检测可用 "+gpu.memory_free_mib+" MiB，低于选定门槛。可先排队，执行前会复查。";
  if(low&&kind==="text"&&remote!=="test"&&!stale&&occupyingMemory(selected))
    hint+="该版本仍占用显存。可等释放后刷新，或先排队，再从原问题准备卸载。";
  if(state.install_hold&&(missing||kind==="import"))hint=installationNotice();
  $("availability").hidden=!hint;$("availability").textContent=hint;
  const unloads=kind==="unload"&&selected?pendingUnloads(selected):[];
  const unloading=unloads.length;
  if(unloading){
    $("availability").hidden=false;
    $("availability").append(" 本项目已有卸载任务，请先核对原单。");
    if(unloading===1)$("availability").append(locatorButton(unloads[0],()=>
      kind==="unload"&&selected&&pendingUnloads(selected).includes(unloads[0]),"定位已有卸载"));
  }
  if(memoryReturn&&kind==="unload"&&view==="models"){
    const link=memoryReturn;
    $("availability").hidden=false;
    $("availability").append(" 卸载不会发送原问题。",button(link.draft?"返回创作台草稿":"返回核对原问题",()=>returnQuestion(link),"link"));
  }
  const resident=draftReleaseTarget();
  if(resident){
    const target=selected,projectId=pid;
    $("availability").append(button("准备卸载，保留输入",()=>openDraftReclaim(projectId,target,resident)));
  }
  if(loads.length===1)$("availability").append(locatorButton(loads[0],()=>
    kind==="load"&&pendingLoads(selected,fields()).includes(loads[0])));
  if(loads.length>1)$("availability").append(button("查看任务",()=>navigate("tasks")));
  if(stale||status==="changed"||status==="unknown"||(low||unconfirmed)&&!other)$("availability").append(button("刷新设备",()=>scan(true)));
  else if(other)$("availability").append(button("查看驻留模型",()=>navigate("models","unload")));
  if(missing&&lastScan&&!stale)$("availability").append(button("重新检测",()=>scan(true)));
  if(remote==="personal"&&!state.install_hold&&engine?.can_start&&["text","load","import"].includes(kind))
    $("availability").append(button("启动已安装引擎",startEngine));
  if(remote==="personal"&&!state.install_hold&&!block&&!stale&&!incomplete&&!engine?.unconfirmed&&lastScan&&engine&&
      (device.engine.state==="missing"||device.engine.available===0)&&["text","load","import"].includes(kind)){
    const link=el("a","初始化 Qwen3 4B");link.href="/remote-control";link.rel="noreferrer";
    $("availability").append(link);
  }
  if(missing&&lastScan&&["text","load"].includes(kind)&&view!=="models")
    $("availability").append(button("前往模型中心",()=>navigate("models")));
  const language=engineChoice(kind)&&selected&&!stale&&selected.studio_origin!=="unverified";
  const unsupported=language&&kind!=="unload"&&!supports(selected,"completion");
  const abilities=$("modelAbilities");
  abilities.hidden=!language;
  abilities.textContent=language?capabilityLabel(selected)+
    (unsupported&&Array.isArray(reported.get(selected))?" 未报告文本生成，不能用于本页生成或预热。":""):"";
  $("inspect").disabled=!selected||Boolean(stale)||selected?.studio_origin==="unverified"||
    reported.get(selected)==="reading";
  $("inventory").hidden=!managed(kind);
  if(managed(kind))modelCards();
  const noEncoder=kind==="video"&&device.ffmpeg===false;
  $("fileNotice").hidden=!noEncoder;
  $("fileNotice").textContent=noEncoder?"当前未找到 FFmpeg，需将可信的 FFmpeg 加入 PATH 后重启工作台。":"";
  const blocked=state.local_connection_hold||sending||kind==="text"&&chatEnabled&&chatContext.pending||unsupported||!project()||project().closed||missing||noEncoder||localPending?.held(pid)||
    stale||loads.length||unloading||(engineChoice(kind)&&!selected);
  $("submit").disabled=Boolean(blocked||block||other||unconfirmed||(low&&engineChoice(kind))||
    (remote==="personal"&&kind==="import"&&device.engine?.available===null));
  $("queue").disabled=Boolean(blocked);
  const box=$("blocker");box.hidden=!block||$("compose").hidden;
  if(!box.hidden){
    if(block.install){
      box.replaceChildren(laneNotice(block),button("刷新任务状态",refreshBlock));
      offerInstallCheck(box,block);
      return;
    }
    const p=state.projects.find(p=>p.id===block.project);
    box.replaceChildren((p?"「"+p.title+"」的":"")+(labels[block.spec.kind]||"任务")+
      (block.state==="unknown"?"尚未确认停止":"正在执行")+"，可先排队。",button("刷新任务状态",refreshBlock));
    if(p)box.append(button("查看任务",()=>switchTo(block.project,"tasks")));
  }
}
$("renderer").onchange=()=>{remember();form($("renderer").value);if(kind==="image")scan(true).catch(problem)};
$("model").onchange=()=>{
  change++;inspection++;
  const model=choices().find(m=>m.name===$("model").value);
  if(engineChoice(kind)&&!model)reselect=true;
  choose(model||null);
};
$("grant").oninput=()=>{
  change++;
  if(kind!=="import"||!$("managedName").dataset.asset)edits.set(profilesKey(),fields());
  $("reuse").textContent="本次编辑";controls();
};
$("input").oninput=()=>{change++;updateCounter()};
$("clearFile").onclick=()=>{change++;useFile()};
$("file").onchange=()=>{change++;updateCounter()};
$("drop").ondragover=e=>e.preventDefault();
$("drop").ondrop=e=>{e.preventDefault();change++;useFile(e.dataTransfer.files[0])};
$("sample").onclick=()=>{
  if(($("file").files.length||$("input").value)&&!confirm("将当前表格草稿替换为示例？"))return;
  change++;$("input").value="id,amount\n001,12\n001,\n002,7";useFile();
};
function deviceInfo(){
  const gpu=device.gpu?.devices?.[0];
  $("gpuName").textContent=gpu?.name?.replace("NVIDIA GeForce ","")||"显卡状态未知";
  $("gpuDot").classList.toggle("on",Boolean(gpu));
  $("memory").textContent=memory(gpu?.memory_free_mib);
  $("vram").max=gpu?.memory_total_mib||1;$("vram").value=gpu?.memory_free_mib||0;
  $("resident").textContent=residents();
  $("resident").title=$("resident").textContent;
}
async function scan(notify=false,fresh=true){
  // An earlier probe may predate a newly started service or a completed job.
  const start=visit;
  if(fresh&&scanning)await scanning.catch(()=>{});
  if(start!==visit)return;
  if(!scanning){
    const probe=++probeSeq;
    scanning=api("diagnostics",{legacy:kind==="image"}).then(data=>{
      if(start!==visit||probe<=lastBusyProbe)return;
      appliedProbe=probe;
      const previous=uniqueModels();
      // A returning tab can learn about a download before its task list
      // refreshes. Only a later snapshot can clear the resulting hold.
      if(data.install_hold&&remote!=="test"){
        state.install_hold=data.install_hold;
        installSeenAt=syncSeq;
      }
      if(remote==="personal")remoteTasks.observeGrants(state,data.models);
      device=data;lastScan=new Date().toLocaleTimeString();deviceInfo();
      reconcileCatalog(previous);
      if(remote==="test")$("freeComfy").hidden=!device.shared_release;
      if(needsModel(kind))populate();
      else controls();
    },error=>{
      // Keep the draft and last catalog, not stale occupancy or free VRAM.
      if(start!==visit)throw error;
      device={...device,loaded:null,gpu:null,catalogStale:true};lastScan="本次检测失败";deviceInfo();
      if(needsModel(kind))populate();
      else controls();
      throw error;
    }).finally(()=>{
      if(start!==visit)return;
      scanning=null;
      for(const update of queueUpdates)update();
    });
  }
  await scanning;
  if(notify&&start===visit)tell("设备已刷新 · "+lastScan);
}
bind($("scan"),()=>scan(true));
let catalogHidden=false,catalogDue=false;
async function updateModelMenu(){
  if(!catalogDue||catalogHidden||locked||catalogBusy||sending)return;
  // Keep the refresh due until the picker is usable again, including
  // returning from model details or another view with the same draft.
  if(state.mini_demo||!project()||!engineChoice(kind)||$("compose").hidden||$("panel").open||localChoice)return;
  catalogDue=false;
  const start=visit;
  catalogBusy=true;
  $("model").disabled=true;
  controls();
  for(const update of queueUpdates)update();
  try{await scan()}
  catch(e){if(start===visit)problem(e)}
  finally{
    if(start===visit){
      catalogBusy=false;
      if(engineChoice(kind))$("model").disabled=!choices().length||Boolean(device.catalogStale);
      controls();
      for(const update of queueUpdates)update();
      if(catalogDue)updateModelMenu();
    }
  }
}
bind($("reloadModels"),()=>{catalogDue=true;return updateModelMenu()});
if(remote==="personal")remoteTasks.watchModelFocus(()=>{
  if(locked)return;
  catalogDue=true;updateModelMenu();
});
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){catalogHidden=true;return}
  if(!catalogHidden)return;
  catalogHidden=false;catalogDue=true;
  updateModelMenu();
});
function details(label,value){
  const box=el("details");box.append(el("summary",label),el("pre",typeof value==="string"?value:JSON.stringify(value,null,2)));return box;
}
function devices(){
  menu(false);
  const gpu=device.gpu?.devices?.[0];
  modal("设备与服务",el("h3",gpu?.name||"未确认可用显卡"),
    el("p","可用 "+memory(gpu?.memory_free_mib)+" / "+memory(gpu?.memory_total_mib)+" · 快照 "+(lastScan||"尚未完成")),
    el("h3","Ollama · "+(device.models?device.models.length+(remote?" 个已授权模型":" 个模型"):"未连接")),
    ...(remote==="personal"&&device.engine?[el("p",engineHint(device.engine))]:[]),
    el("p",residents(true)),
    el("h3","图片与短片"),el("p","ComfyUI "+(device.comfy?.length?"已连接":"未就绪")+"　·　旧版 WebUI "+(device.images?.length?"已连接":"未确认")+"　·　FFmpeg "+(device.ffmpeg?"可用":"未检测到")),
    details("原始检测数据",device));
  $("decisions").append(button("刷新设备",async()=>{await scan();if($("panel").open)devices()},"primary"));
  if(state.install_hold)$("preview").append(el("p",installationNotice()));
  if(remote==="personal"&&!state.install_hold&&device.engine?.can_start)
    $("decisions").append(button("启动已安装引擎",async()=>{await startEngine();if($("panel").open)devices()}));
}
$("topDevice").onclick=$("system").onclick=devices;
bind($("inspect"),async()=>{
  const m=selected, id=revision, language=engineChoice(kind);
  if(!m||locked||$("panel").open||language&&(catalogBusy||device.catalogStale||m.studio_origin==="unverified"))return;
  // A later answer or dialog owns the panel, even after the user closes it.
  const epoch=++receiptEpoch, choice=inspection;
  const current=()=>epoch===receiptEpoch&&choice===inspection&&revision===id&&selected===m&&
    !$("panel").open&&!locked&&!(language&&(device.catalogStale||catalogBusy));
  if(language){reported.set(m,"reading");controls();for(const update of queueUpdates)update()}
  let meta;
  try{
    meta=await api("describe",{kind,name:m.name,...(language?{pin:m.digest}:{}),
      ...(language&&remote==="personal"&&m.approval_version?{approval_version:m.approval_version}:{}),
      ...(m.workflow==="sdxl-v1"?{lora:$("xlLora").value}:{})});
    if(language)reported.set(m,capabilities(m,meta));
  }catch(e){
    if(language)reported.set(m,"failed");
    if(current())throw e;
    return;
  }finally{if(language)for(const update of queueUpdates)update()}
  if(!current())return;
  if(m.digest!==meta.digest)throw Error("模型摘要已改变，请刷新设备并重新核对");
  const use=language?[el("h3","本次能力核对"),el("p",capabilityLabel(m)),
    el("p","图片生成使用独立图像引擎。静帧短片把一张 PNG 制成两秒视频。")]:[];
  modal(m.label||m.name,...use,el("p","SHA-256　"+meta.digest),el("h3","许可信息"),el("pre",meta.license||"暂无许可信息，请核对发布方。"),details("模型与工作流",meta));
});

// The local terminal owns the grant, preview and final decision.
let localChoice=null, offerWatch=null;
function localInvitation(){
  const invite=localChoice||state.local_review;
  return !remote&&Number.isSafeInteger(invite?.slot)&&invite.slot>0?invite:null;
}
function watchOffer(invitation){
  if(offerWatch?.invitation===invitation)return;
  if(offerWatch)clearTimeout(offerWatch.timer);
  offerWatch=null;
  if(!invitation)return;
  const watch=offerWatch={invitation};
  async function check(){
    if(offerWatch!==watch)return;
    let available=false;
    try{available=await api("reviewAvailable",invitation);}catch{}
    if(offerWatch!==watch||state.local_review!==invitation||localChoice)return;
    if(available===true){
      watch.timer=setTimeout(check,1000);
      return;
    }
    delete state.local_review;
    drawReview();
    projectList();
    if(invitation.project===pid&&!$("status").textContent)tell("本机复核邀请已失效或已在其他页面打开，请刷新核对。");
  }
  watch.timer=setTimeout(check,1000);
}
function drawReview(){
  const b=$("localReview");
  const invite=localInvitation();
  b.hidden=!project()||project().closed||invite?.project!==pid;
  const hint=$("reviewNumber");
  hint.hidden=b.hidden;
  hint.textContent=b.hidden?"":"本次工作室项目 "+invite.slot+" · 请核对本机终端编号";
  b.textContent=b.hidden?"本机复核":(localChoice?"退出 ":"复核 ")+invite.slot;
  b.title=b.hidden?"":(localChoice?"退出复核":"本机复核")+" · 本次工作室项目 "+invite.slot;
  watchOffer(!localChoice&&invite?invite:null);
}
function leaveReview(){
  const row=localChoice;
  if(!row)return;
  localChoice=null;
  clearTimeout(row.timer);
  if(row.handle)api("reviewLeave",{handle:row.handle},true).catch(()=>{});
  drawReview();
  projectList();
  if(catalogDue)updateModelMenu();
}
async function signalReview(row){
  if(row!==localChoice)return;
  try{
    if(!await api("reviewHere",{handle:row.handle}))throw Error();
    if(row===localChoice)row.timer=setTimeout(()=>signalReview(row),1000);
  }catch{
    if(row===localChoice){leaveReview();tell("本机复核已结束或连接已中断");}
  }
}
$("localReview").onclick=async()=>{
  if(localChoice){leaveReview();return;}
  const invitation=localInvitation();
  if(!invitation||!project()||project().closed||invitation.project!==pid)return;
  const row=localChoice={project:pid,slot:invitation.slot};
  delete state.local_review;
  drawReview();
  try{
    row.handle=await api("reviewOpen",invitation);
    if(!row.handle)throw Error();
    if(row!==localChoice){
      await api("reviewLeave",{handle:row.handle},true);
      return;
    }
    tell("请在本机终端核对用途和范围，离开项目将取消复核。");
    await signalReview(row);
  }catch{
    if(row===localChoice){leaveReview();tell("邀请已失效、已在其他页面打开或连接中断，请刷新核对。",true);}
  }
};
// The browser may restore this very document after logout. Closing a
// dialog queues a later event, so clear the preview synchronously too.
function shieldStudio(on){
  $("sidebar").hidden=document.querySelector(".workspace").hidden=on;
  $("returnGate").hidden=!on;
}
window.addEventListener("pagehide",()=>{
  memoryReturn=null;
  priorChecks.clear();
  catalogHidden=catalogDue=catalogBusy=false;
  scanning=null;
  ++visit;++revision;++change;++miniEpoch;++syncSeq;++assetSeq;++remoteUploadSeq;
  locked=true;
  shieldStudio(true);
  if(remote)remoteTasks.leave();
  localPending?.leave();
  leaveReview();watchOffer(null);menu(false);
  if($("panel").open)$("panel").close();
  clearPanel();
  for(const timer of [assetSearch,assetTimer,remoteUploadTimer])clearTimeout(timer);
  remember();
  for(const draft of drafts.values())delete draft.file;
  for(const id of ["file","remoteAssetFile","remoteAssetSha","remoteAssetSource","remoteAssetLicense",
                    "assetSource","assetLicense","assetQuery"])$(id).value="";
  for(const id of ["tasks","projects","history","inventory","assetJob","assetRows","assetPages",
                    "assetHistory","remoteAssetPending","localRecovery","workspaceRows","workspaceTotals","workspaceAttention","welcomeAttention"])$(id).replaceChildren();
  assetToken=null;assetReviewToken="";
  $("assetStop").hidden=$("assetReview").hidden=true;
  $("assetSize").textContent="";
  $("remoteAssetStatus").textContent="";
  pid="";selected=null;locatedId="";
  state={projects:[],tasks:[],events:[]};device={catalogStale:true};
  lastScan="";deviceInfo();
  $("returnState").textContent="正在核对本次访问和原任务。";
});
async function returnStudio(){
  if(!locked)return;
  catalogHidden=catalogDue=false;
  const start=visit,seq=++syncSeq;
  $("returnCheck").disabled=true;
  try{
    if(remote)remoteTasks.resume();
    const data=await requestStudio("snapshot",{});
    if(start!==visit)return;
    localPending?.restore();
    applySnapshot(data,seq);
    locked=false;
    shieldStudio(false);
    if(!state.mini_demo)scan(false,false).catch(problem);
  }catch{
    if(start===visit)$("returnState").textContent="无法核对当前访问。旧页面已隐藏，未重发任务。";
  }finally{if(start===visit)$("returnCheck").disabled=false}
}
$("returnCheck").onclick=returnStudio;
window.addEventListener("pageshow",event=>{if(event.persisted)returnStudio()});

// Locate only a receipt already reconciled in this view. No request, result
// read, switch of project, or implicit release of a local review handle.
function locatorButton(task,current,label="定位原任务"){
  return button(label,()=>{
    if(locked||!current())return;
    locateTask(task);
  },"link");
}
function locateTask(task){
  if(localChoice||$("panel").open)throw Error("请先结束当前复核或关闭详情，未切换页面。");
  const id=task.id;
  if(task.project!==pid)throw Error("请先选择原任务所属项目，再定位任务。");
  if(!/^[a-f0-9]{32}$/.test(id)||!project()||!state.tasks.includes(task)||
     state.tasks.filter(t=>t.id===id).length!==1||task.spec?.request!==id||
     task.spec.project!==pid||!Object.hasOwn(names,task.state))
    throw Error("未能唯一核对原任务，请刷新任务列表。");
  navigate("tasks",undefined,false,id);
  const card=$("tasks").querySelector('article[data-task="'+id+'"]');
  if(!card)throw Error("原任务已变化，请刷新任务列表。");
  card.tabIndex=-1;
  card.focus({preventScroll:true});
  card.scrollIntoView({block:"center"});
}
if(remote)remoteTasks.setLocator(locatorButton);
function modelAccess(){
  const owner=!remote&&state.remote_configurable===true;
  $("chatModels").hidden=view!=="models"||(!owner&&remote!=="personal");
  $("managePersonal").hidden=!owner;
  $("chatModelHelp").textContent=owner?
    "选择所需模型加入后台下载队列。核验完成后，从 AI 工作台选择模型并发送问题。图片和短片使用独立工具。":
    remote==="personal"?"模型下载与许可由 Windows 本机所有者管理。安装并授权后，在 AI 工作台点「刷新模型列表」。":"";
}
function modelSections(){
  const models=view==="models";
  $("modelSections").hidden=!models;
  document.querySelectorAll("[data-model-tab]").forEach(b=>{
    b.setAttribute("aria-pressed",String(b.dataset.modelTab===modelTab));
    if(b.dataset.modelTab==="catalog")b.hidden=remote==="test"||(!remote&&!state.remote_configurable);
  });
  $("assetPane").hidden=!models||modelTab!=="assets";
  if(models&&modelTab!=="catalog")$("chatModels").hidden=true;
  return models&&modelTab==="runtime";
}
// Schema version 1: UI blueprints only. These records never map to API actions,
// grants, model identifiers or provider URLs. Backend-qualified working capabilities
// remain in the existing Studio, asset and owner contracts.
const roomBlueprints=Object.freeze([
  {id:"image",label:"高级图像工作室",icon:"image",needs:"模型和适配器须通过实际图像流程验收",desc:"预留多模型组合、多个 LoRA、画布和输出控制。现有 SDXL 单 LoRA 仍在图片创作中使用，是否可运行取决于本机安装和授权。",canvas:"图片预览与画布",fields:[["图像引擎","select"],["基础模型 / Checkpoint","select"],["LoRA 组合","select"],["模型侧强度","range"],["文字编码侧强度（适用时）","range"],["参考图与遮罩","select"],["画面要求","text"],["工作流与输出规格","select"]],existing:"新建已有图片任务",target:"comfy"},
  {id:"video",label:"生成式视频工作室",icon:"video",needs:"真实生成式视频引擎与时序验收",desc:"预留文本到视频、参考图、模型及运动控制。当前单图静帧短片入口继续保留，但不是生成式视频。",canvas:"视频预览与时间线",fields:[["视频生成模型","select"],["LoRA / 控制模型（适用时）","select"],["参考素材","select"],["画面与运动要求","text"],["时长、帧率与分辨率","select"],["输出格式","select"]],existing:"新建已有静帧短片任务",target:"video"},
  {id:"audio",label:"音频工作室",icon:"type",needs:"可信音频引擎、来源与成果验收",desc:"预留转写、声音处理和其他音频制作，与图像和文本引擎分开登记。",canvas:"波形与音频预览",fields:[["处理方式","select"],["音频模型","select"],["输入素材","select"],["语言与输出要求","text"],["输出格式","select"]]},
  {id:"knowledge",label:"资料理解与检索",icon:"folder",needs:"已核验的文件与索引能力接入正式工作流",desc:"预留在获准资料范围内进行文档解析、图片或视频分析、原文定位和检索。独立实验不是可执行产品入口。",canvas:"来源原文与引用结果",fields:[["已授权资料范围","select"],["解析、OCR 或索引能力","select"],["查询","text"],["结果类型及引用","select"]],existing:"前往现有私人储物间",target:"vault"},
  {id:"learning",label:"经验与学习空间",icon:"grid",needs:"独立经验复核、迁移与反例验收",desc:"预留经验候选、验证、修订和跨模型继承；不会自动写入长期认知。",canvas:"经验候选与证据对照",fields:[["任务与证据来源","select"],["学习模式","select"],["候选方法","text"],["独立验证样本与评估","select"],["保留范围与撤回","select"]]},
  {id:"butler",label:"常驻管家",icon:"tasks",needs:"真实代理能力与授权、恢复边界验收",desc:"预留观察、计划、委派和任务回执。当前实验管家还不是可长期运行的个人代理。",canvas:"任务与授权审查",fields:[["管家适配器及能力","select"],["任务与目标","text"],["可用权限范围","select"],["资源预算及停止条件","select"],["回执与恢复","select"]]},
  {id:"compute",label:"算力协作中心",icon:"chip",needs:"真实设备和可信外部适配器接入验收",desc:"预留本地与外部获准算力的任务分配和预算控制；现有性能驾驶舱仍只读运行。",canvas:"资源、预算与执行状态",fields:[["执行设备或提供方","select"],["任务及模型能力","select"],["预算与资源上限","select"],["任务队列与回执","select"]],existing:"打开已有性能驾驶舱",target:"performance"}
]);
let activeRoom="image";
function paintRooms(){
  if(view!=="rooms"||remote==="test")return;
  const selected=roomBlueprints.find(r=>r.id===activeRoom)||roomBlueprints[0];
  $("roomCatalog").replaceChildren(...roomBlueprints.map(room=>{
    const b=el("button","","room-card");b.type="button";
    b.setAttribute("aria-pressed",String(room===selected));
    b.append(icon(room.icon,22),el("strong",room.label),el("small","暂未开发 · 查看预留"));
    b.onclick=()=>{activeRoom=room.id;paintRooms();$("roomCatalog").querySelector("[aria-pressed=true]")?.focus()};
    return b;
  }));
  $("roomTitle").textContent=selected.label;$("roomDescription").textContent=selected.desc;
  $("roomCanvasTitle").textContent=selected.canvas;
  $("roomRequirement").textContent="启用前还需要："+selected.needs+"。当前控件不读写任何资料或任务。";
  const fieldset=$("roomFields");fieldset.disabled=true;fieldset.replaceChildren();
  for(const [label,type] of selected.fields){
    const row=el("label",label),field=el(type==="select"?"select":type==="text"?"textarea":"input");
    if(type==="select"){const opt=el("option","待接入");opt.value="";field.append(opt)}
    else if(type==="range"){field.type="range";field.setAttribute("aria-label",label+"（范围由实际适配器确定）")}
    else field.placeholder="待开发";
    field.disabled=true;row.append(field);fieldset.append(row);
  }
  $("roomExecute").disabled=true;
  const existing=$("roomExisting");existing.hidden=!selected.existing||selected.target==="vault"&&!$("vaultLink").hasAttribute("href");
  existing.textContent=selected.existing||"";
  existing.onclick=()=>{
    if(["comfy","video"].includes(selected.target)){openNewWork();createWork(quickTitles[selected.target],selected.target)}
    else if(selected.target==="vault"&&$("vaultLink").hasAttribute("href"))$("vaultLink").click();
    else if(selected.target==="performance")$("performanceLink").click();
  };
  $("roomPreview").hidden=false;
}
$("welcomeRooms").onclick=()=>navigate("rooms");
$("roomBack").onclick=()=>navigate("studio");
function navigate(next,k,switching=false,taskId="",tab=null){
  if(next==="rooms"&&remote==="test")return;
  memoryReturn=null;
  miniEpoch++;
  leaveReview();
  menu(false);if(!switching)remember();creating=false;view=next;limit=30;tell();
  if(view==="models")modelTab=tab||(k?"runtime":remote==="test"||(!remote&&!state.remote_configurable)?"assets":"catalog");
  $("heading").textContent=$("breadcrumb").textContent=views[view];
  $("roomsPane").hidden=view!=="rooms";
  if(view==="rooms")paintRooms();
  document.querySelectorAll("[data-view]").forEach(b=>b.setAttribute("aria-current",b.dataset.view===view?"page":"false"));
  locatedId=taskId;
  $("filter").value="";$("search").value=taskId;
  modelAccess();modelSections();
  if(view==="models"&&modelTab==="assets"){assetList().catch(problem);if(remote)remotePending().catch(problem);}
  else clearTimeout(remoteUploadTimer);
  if(view==="models"&&modelTab==="catalog"){
    if(!remote&&state.remote_configurable===true&&$("modelCatalog").hidden)personalModels(true).catch(problem);
  }else {$("modelCatalog").hidden=true;$("modelCatalog").replaceChildren()}
  $("welcome").hidden=view!=="studio"||Boolean(project()&&!project().closed);
  $("cancelCreate").hidden=!project();
  $("compose").hidden=!project()||project().closed||!(view==="studio"||view==="models"&&modelTab==="runtime");
  if(!$("compose").hidden)form(k||(view==="models"?"load":"text"));
  else {revision++;change++}
  $("filters").hidden=!["tasks","library"].includes(view);
  $("filter").hidden=view==="library";$("all").hidden=!$("filters").hidden;
  draw();window.scrollTo(0,0);
}
function switchTo(id,next){
  if(receiptWatch)$("panel").close();
  stopReceipt();
  remember();if(pid!==id){chatEnabled=false;resetChat()}pid=id;revision++;change++;
  // A failed preference write must not leave the old editor under a new id.
  try{sessionStorage.project=id}catch{}
  if(!project()||project().closed)clearComposer();
  navigate(next||(project()?.closed?"library":"studio"),undefined,true);
}
function projectList(){
  $("projects").replaceChildren();
  for(const p of [...state.projects].sort((a,b)=>Number(Boolean(a.closed))-Number(Boolean(b.closed)))){
    const b=button("",()=>switchTo(p.id));
    b.append(el("span",p.title));b.title=p.title+" · "+p.id.slice(0,6);
    b.setAttribute("aria-current",String(p.id===pid));
    if(p.closed)b.append(el("small","已结项"));
    else if(localInvitation()?.project===p.id)b.append(el("small","复核 "+localInvitation().slot));
    else if(state.projects.some(q=>q.id!==p.id&&q.title===p.title))b.append(el("small",p.id.slice(0,6)));
    $("projects").append(b);
  }
}
document.querySelectorAll("[data-view]").forEach(b=>b.onclick=()=>navigate(b.dataset.view));
document.querySelectorAll("[data-model-tab]").forEach(b=>b.onclick=()=>navigate("models",undefined,false,"",b.dataset.modelTab));
document.querySelectorAll("[data-kind]").forEach(b=>b.onclick=()=>{
  if(kind!==b.dataset.kind){remember();tell();form(b.dataset.kind)}
});
$("all").onclick=()=>navigate("tasks");
$("taskDownloads").onclick=()=>navigate("models");
$("emptyNewProject").onclick=()=>$("newProject").click();
$("emptyDownloads").onclick=()=>navigate("models");
$("welcomeModels").onclick=()=>navigate("models");
$("newProject").onclick=()=>openNewWork();
function openNewWork(){
  leaveReview();menu(false);if(view!=="studio")navigate("studio");remember();
  creating=true;revision++;change++;draw();
  $("quickStarts").querySelector("button")?.focus();
}
$("startWork").onclick=openNewWork;
$("cancelCreate").onclick=()=>{creating=false;revision++;change++;draw()};
async function createWork(title,targetKind,chat=false){
  if(creatingRequest||!displayedSeq||locked||state.local_connection_hold)return;
  creatingRequest=true;draw();
  const epoch=revision,edit=change,savedTitle=$("title").value;
  const current=()=>epoch===revision&&edit===change&&!$("welcome").hidden&&$("title").value===savedTitle;
  let chosen=false;
  try{
    const id=await api("project",{title});
    try{
      await refresh(()=>{chosen=current();return chosen?id:null});
    }catch(e){
      if(!locked)tell("项目已创建，列表未刷新。请刷新项目列表，勿重复创建。",true);
      return;
    }
    if(chosen&&pid===id&&view==="studio"&&project()&&!project().closed){
      if(targetKind!=="text")form(targetKind);
      else enableChat(chat);
      $("title").value="";
      if(targetKind==="video")$("file").focus();else $("input").focus();
    }
    tell(pid===id?"工作区已准备好，请填写内容；不会自动运行模型":"项目已创建，请在项目列表核对，勿重复创建。");
  }catch(e){problem(e)}finally{creatingRequest=false;draw()}
}
const quickTitles={text:"日常对话",comfy:"图片创作",video:"静帧短片",report:"表格处理"};
document.querySelectorAll("[data-start-kind]").forEach(b=>b.onclick=()=>createWork(quickTitles[b.dataset.startKind],b.dataset.startKind,b.dataset.startKind==="text"));
$("projectForm").onsubmit=async e=>{
  e.preventDefault();if(!$("title").reportValidity())return;
  await createWork($("title").value,"text");
};
function clearComposer(){
  chatEnabled=false;resetChat();
  revision++;change++;inspection++;
  selected=null;reselect=false;memoryReturn=null;
  for(const id of ["input","pin","file","model","xlNegative","xlStrength"])$(id).value="";
  $("managedName").dataset.asset="";$("managedName").textContent="";
  $("xlLora").replaceChildren();
  fill();updateCounter();
}
function discardClosedDrafts(projects){
  const closed=new Set(projects.filter(p=>p.closed).map(p=>p.id));
  if(!closed.size)return;
  for(const [key,draft] of drafts)
    if(closed.has(key.slice(0,-draft.kind.length)))drafts.delete(key);
  for(const key of edits.keys())if(closed.has(JSON.parse(key)[0]))edits.delete(key);
  if(closed.has(pid))clearComposer();
}
bind($("close"),async()=>{
  const id=pid;
  if(!project()||project().closed)return;
  if(!confirm("结项「"+project().title+"」将删除本项目的暂存输入与草稿。保留已验收成果和回执，不清理独立备份或引擎缓存。确认结项？"))return;
  leaveReview();
  try{
    if(await api("close",{project:id})!==null)throw Error("结项回执异常，请刷新核对。");
  }catch(e){
    if(e.refused||locked)throw e;
    await refresh().catch(()=>{});
    if(!state.projects.some(p=>p.id===id&&p.closed))throw e;
  }
  // A confirmed close is authoritative even if the following read fails.
  const row=state.projects.find(p=>p.id===id);
  if(row)row.closed=1;
  discardClosedDrafts([{id,closed:1}]);
  if(pid===id)navigate("library");
  try{await refresh()}
  catch{
    if(!locked)tell("原项目已结项，列表未刷新。请刷新核对已保留的成果。",true);
    return;
  }
  if(pid===id)tell("已结项，已保留成果仍可下载");
});
async function refresh(go){
  const seq=++syncSeq;
  let data;
  try{data=await api("snapshot")}
  catch(e){
    // Only a current local snapshot refusal can change the connection state.
    // No token or address is fabricated; a fresh successful read is required.
    if(!remote&&!locked&&seq===syncSeq&&(e.sessionRejected||e.connectionLost)){
      state.local_connection_hold=true;
      $("connection").textContent=e.sessionRejected?"会话已失效":"连接中断";
      $("connectionHelpTitle").textContent=e.sessionRejected?"此页面已失去本机会话":"暂时无法连接本机工作台";
      $("connectionHelpText").textContent=e.sessionRejected?
        "请从 Windows 当前启动窗口重新打开工作台。这通常是旧页面或更新后会话失效，不需要重新安装软件。未核实的旧状态不能用于提交新任务。":
        "保留当前输入。先确认本机程序仍在运行，然后重新核对连接。未核对原任务之前不要重复发送。";
      $("connectionHelp").hidden=false;
      $("create").disabled=true;$("submit").disabled=true;$("queue").disabled=true;
      document.querySelectorAll("[data-start-kind]").forEach(b=>b.disabled=true);
    }
    throw e;
  }
  if(seq!==syncSeq)return;
  const target=go?.();
  applySnapshot(data,seq,target&&data.projects.some(p=>p.id===target&&!p.closed)?target:null);
}
async function refreshBlock(){
  await refresh();
  if(!laneBlock("text")&&device.catalogStale)await scan();
}
function applySnapshot(data,seq,go){
  const busy=laneBlock("text");
  if(seq<=installSeenAt&&state.install_hold&&!data.install_hold)data.install_hold=state.install_hold;
  state=data;
  const port=data.companion_port;
  const links=Boolean(remote)||Number.isInteger(port)&&port>=1&&port<=65535;
  $("companionNav").hidden=!links;
  if(links){
    for(const [id,path] of Object.entries({vaultLink:"/vault",chatLink:"/chat?history",labLink:"/model-lab",controlLink:"/"})){
      $(id).href=remote ? ({vaultLink:"/remote-vault",chatLink:"/remote-chat",labLink:"/remote-lab",controlLink:"/remote-control"}[id]) : `http://127.0.0.1:${port}${path}`;
    }
  }
  $("roomsButton").hidden=$("welcomeRooms").hidden=remote==="test";
  $("welcomeVault").hidden=!links;
  if(links)$("welcomeVault").href=$("vaultLink").href;
  $("chatLink").hidden=Boolean(remote);
  $("remoteSettings").hidden=Boolean(remote)||!data.remote_configurable;
  $("personalModels").hidden=true;
  modelAccess();modelSections();
  $("remoteLogout").hidden=!remote;
  $("assetFiles").hidden=$("assetFolder").hidden=Boolean(remote);
  $("remoteAssetUpload").hidden=!remote;
  if(remote==="test")$("freeComfy").hidden=!device.shared_release;
  for(const t of state.tasks)t.spec=JSON.parse(t.spec);
  discardClosedDrafts(state.projects);
  if(remote==="personal"&&remoteTasks.observeGrants(state,device.models)){
    reconcileCatalog([]);
    if(engineChoice(kind))populate();
  }
  if(busy&&!laneBlock("text")){
    // A task transition is not a fresh GPU reading. Discard any probe
    // started before we learned that the prior operation had ended.
    lastBusyProbe=probeSeq;
    device={...device,loaded:null,gpu:null,catalogStale:true};
    deviceInfo();
  }
  displayedSeq=seq;
  if($("connectionHelp"))$("connectionHelp").hidden=true;
  localPending?.observe(seq,state.tasks);
  $("connection").replaceChildren(el("i","","dot on"),remote==="test"?"远程测试已连接":remote?"私人远程已连接":"本机已连接");
  if(go||(!project()&&pid)||(!pid&&seq===1)){
    let prev;
    try{prev=sessionStorage.project}catch{}
    const latest=state.tasks.find(t=>state.projects.some(p=>p.id===t.project&&!p.closed));
    const target=go||state.projects.find(p=>p.id===prev&&!p.closed)?.id||latest?.project||state.projects.find(p=>!p.closed)?.id||"";
    switchTo(target);
  }else{draw()}
}
bind($("refresh"),()=>refresh());
bind($("connectionRetry"),async()=>{await refresh();await scan(true)});
async function decide(t,action,note=""){
  await api("decide",{ident:t.id,action,note});
  if($("panel").open)$("panel").close();
  await refresh();tell(action==="accept"?"已保留，可在成果库查看或下载":"任务状态已更新");
}
function receipt(t){
  const {spec,...info}=t;
  return details("任务回执和授权",Object.assign(info,{spec}));
}
function renderText(text){
  const reader=el("div");
  for(const line of text.split(/\n+/)){
    if(!line.trim()||line.trim()==="---")continue;
    const title=/^#{1,6} /.test(line);
    const p=el(title?"h3":"p");
    const clean=line.replace(/^#{1,6} /,"").replace(/^\s*[-*] /,"• ");
    const chunks=clean.split("**");
    chunks.forEach((part,i)=>p.append(i%2&&i<chunks.length-1?el("strong",part):document.createTextNode(part)));
    reader.append(p);
  }
  return reader;
}
function reportTable(raw){
  // Sums can exceed JS safe integers. Read the original numeric lexemes in Chromium.
  let unsafe=false;
  const rows=Object.entries(JSON.parse(raw,(key,value,context)=>{
    if(typeof value==="number"&&!Number.isSafeInteger(value)){
      if(!context?.source)unsafe=true;
      return context?.source;
    }
    return value;
  }));
  if(unsafe)return el("pre",raw);
  const table=el("table"),head=el("tr");
  for(const col of ["ID","已知合计","缺失","行数"])head.append(el("th",col));
  table.append(head);
  for(const [key,val] of rows.slice(0,100)){
    const row=el("tr");
    for(const cell of [key,val.known_sum??"未知",val.missing,val.rows])row.append(el("td",String(cell)));
    table.append(row);
  }
  const out=el("div");out.append(table);
  if(rows.length>100)out.append(el("small","共 "+rows.length+" 项，仅预览前 100 项。"));
  out.append(details("原始 JSON",raw));return out;
}
async function checkedReply(t,data){
  const imported=t.spec.kind==="import";
  const vector=t.spec.kind==="embedding";
  const unload=t.spec.kind==="unload";
  const load=t.spec.kind==="load";
  if(!currentReply(t)||data?.suffix!==(vector||unload||load||imported?"json":"txt")||typeof data.data!=="string")throw Error();
  const bytes=Uint8Array.from(atob(data.data),c=>c.charCodeAt(0));
  const hash=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
  if(Array.from(hash,b=>b.toString(16).padStart(2,"0")).join("")!==t.hash||!currentReply(t))throw Error();
  const text=new TextDecoder("utf-8",{fatal:true}).decode(bytes);
  if(!text.trim())throw Error();
  if(vector)vectorSummary(text,t.spec.name);
  if(unload)unloadSummary(text,t.spec.name);
  if(load)loadSummary(text,t.spec.name,t.spec.pin);
  if(imported)importSummary(t,t.spec,text);
  return bytes;
}
function currentReply(t){
  const rows=state.tasks.filter(row=>row.id===t.id);
  if(rows.length!==1)return false;
  const row=rows[0],s=row.spec,old=t.spec;
  if(s?.kind==="import")return row.project===t.project&&row.hash===t.hash&&row.revoked===0&&
    row.state===t.state&&["review","accepted"].includes(row.state)&&s.project===t.project&&
    s.request===t.id&&s.name==="studio-"+t.id+":latest"&&/^[0-9a-f]{64}$/.test(s.pin)&&
    (s===old||JSON.stringify(s)===JSON.stringify(old));
  return row.project===t.project&&row.hash===t.hash&&row.revoked===0&&row.state===t.state&&["review","accepted"].includes(row.state)&&
    s?.request===t.id&&s.project===t.project&&old.request===t.id&&old.project===t.project&&
    ["text","embedding","load","unload"].includes(s.kind)&&s.kind===old.kind&&s.input_hash===old.input_hash&&
    typeof s.name==="string"&&s.name&&s.name===old.name&&s.model?.name===s.name&&old.model?.name===s.name&&
    typeof s.pin==="string"&&/^(?:sha256:)?[a-f0-9]{64}$/i.test(s.pin)&&s.pin===old.pin&&
    s.model.digest===s.pin&&old.model.digest===s.pin&&s.owner===old.owner&&s.model_grant===old.model_grant&&
    (s===old||JSON.stringify(s)===JSON.stringify(old));
}
function importSummary(t,spec,text){
  const r=JSON.parse(text),m=r?.installed,w=r?.weight_check;
  if(spec.kind!=="import"||spec.project!==t.project||spec.request!==t.id||!/^[0-9a-f]{32}$/.test(t.id)||
     spec.name!=="studio-"+t.id+":latest"||m?.name!==spec.name||
     !/^[0-9a-f]{64}$/.test(spec.pin)||r.source_sha256!==spec.pin||
     typeof m.digest!=="string"||!/^(?:sha256:)?[0-9a-fA-F]{64}$/.test(m.digest))throw Error();
  if(!Object.hasOwn(r,"weight_check"))
    return "已核对原导入回执。仅记录来源与目录版本，未独立核验安装权重。";
  if(w?.kind!=="gguf-sha256-v1"||w.source!==spec.pin||
     w.manifest!==m.digest.replace(/^sha256:/,"").toLowerCase()||
     !Number.isSafeInteger(w.bytes)||w.bytes<4)throw Error();
  return "导入时已核对清单和模型权重，与选定文件一致。当前安装状态和使用许可需另行核对。";
}
function loadSummary(text,name,pin){
  const r=JSON.parse(text),live=r?.resident;
  if(r?.action!=="load"||r.model!==name||!live||typeof live!=="object"||
     Array.isArray(live)||!Object.hasOwn(live,name))throw Error();
  if(Object.hasOwn(r,"scope")&&(r.scope!=="target"||Object.keys(live).length!==1))throw Error();
  const target=live[name];
  if(target?.digest!==pin||!Number.isSafeInteger(target.bytes)||target.bytes<0)throw Error();
  return "当时已核对该版本驻留，引擎报告显存 "+(target.bytes/1048576).toFixed(1)+
    " MiB。当前是否仍驻留请刷新设备，不能据此判断回答质量。";
}
function unloadSummary(text,name){
  const r=JSON.parse(text);
  if(r?.action!=="unload"||r.model!==name||!r.resident||typeof r.resident!=="object"||
     Array.isArray(r.resident)||Object.hasOwn(r.resident,name))throw Error();
  if(!Object.hasOwn(r,"scope"))return "旧版卸载回执仅按名称核对。当前驻留和空闲显存请刷新设备核实。";
  if(r.scope!=="target"||Object.keys(r.resident).length)throw Error();
  return "当时已核对目标不再驻留。此回执不能证明显存已回收，请刷新设备查看当前状态。";
}
function vectorSummary(text,name){
  const v=JSON.parse(text);
  if(v?.kind!=="embedding"||v.model!==name||(v.reported_model!=null&&v.reported_model!==name)||
    !Number.isSafeInteger(v.dimensions)||v.dimensions<=0||
    ![v.related_similarity,v.unrelated_similarity].every(x=>Number.isFinite(x)&&Math.abs(x)<=1+1e-9))throw Error();
  const label=v.reported_model==null?"引擎未提供型号，型号未核实":"引擎回报型号 "+v.reported_model;
  return label+" · "+v.dimensions+" 维 · 相关句相似度 "+v.related_similarity.toFixed(4)+
    " · 无关句相似度 "+v.unrelated_similarity.toFixed(4)+"。仅反映这组样本。";
}
function offerFollowUp(t,recovered,answerBytes){
  if(remote||project()?.closed||t.spec.kind!=="text"||t.state!=="accepted"||
     (t.spec.model?.import_receipt&&t.spec.model.import_grant?.role!=="owner")||
     (t.spec.model_grant!=null&&t.spec.model_grant!=="owner"))return;
  const {name,pin,source,license_note,minimum}=t.spec;
  const hasMinimum=registeredMinimum(t.spec);
  const panel=$("panel"),start=visit;
  const area=el("section","","followUp"),question=el("textarea");
  question.setAttribute("aria-label","追问内容");
  question.placeholder="针对这条回答继续提问…";
  question.maxLength=65536;question.autocomplete="off";
  const live=()=>start===visit&&!locked&&panel.open&&showingReply===t&&area.isConnected&&
    pid===t.project&&project()?.closed===0&&currentReply(t)&&
    state.tasks.some(row=>row.id===t.id&&row.state==="accepted");
  const note=el("small","只引用这条已验收回答，不附带原问题和其他对话。新问题暂存至项目结项。关闭窗口会清空未发的追问。");
  const info=el("div","","row");
  const status=el("small");status.setAttribute("role","status");
  let pending=false,checking=false;
  const original=()=>uniqueModels().find(m=>m.name===name&&m.digest===pin);
  function reason(){
    if(answerBytes>65536)return "原回答超过 64 KiB，无法完整引用。请单独提问。";
    if(!hasMinimum)return "原单最低空闲显存未核实。请在创作台另行提问。";
    if(checking||catalogBusy)return "正在核对原模型…";
    if(device.catalogStale)return "设备状态未核实，请刷新设备。";
    return modelHold(t.spec,original(),t);
  }
  async function ask(now){
    if(pending||sending)return;
    if(!live())throw Error("项目或回答已变化，请重新打开原回答。");
    if(localPending.held(pid))throw Error("请先核对原任务回执。");
    const blocked=reason();
    if(blocked)throw Error(blocked);
    const raw=new TextEncoder().encode(question.value);
    if(!question.value.trim()||raw.length>65536)throw Error("请输入不超过 64 KiB 的新问题。");
    const model=original();
    const args={project:t.project,request:crypto.randomUUID().replaceAll("-",""),kind:"text",
      name,pin,source,license_note,minimum,answer_reference:{task:t.id,hash:t.hash}};
    if(now){
      const hold=queueResources(args);
      if(hold||laneBlock("text"))throw Error((hold||"执行通道忙。")+"本次未登记，可选择仅排队。");
    }
    pending=true;question.readOnly=true;status.textContent="正在登记追问，请勿重发。";
    try{
      await sendPrepared(now,args,start,raw,model,live);
    }finally{
      pending=false;status.textContent="";update();
    }
  }
  // Leave the question in its original textarea. A release has its own
  // confirmation, empty input, task ID and receipt. No answer is attached.
  const releaseInfo=el("small");
  releaseInfo.setAttribute("role","status");
  let releaseId="",releaseSpec=null,releaseRead=false;
  function ownRelease(){
    const row=localPending.match(state.tasks,t.project,releaseId);
    if(row&&!row.revoked&&row.spec.kind==="unload"&&row.spec.name===releaseSpec.name&&
       row.spec.pin===releaseSpec.pin&&(row.spec.model_grant==null||row.spec.model_grant==="owner"))return row;
  }
  async function readRelease(recovery){
    const row=ownRelease();
    const label="卸载任务 "+releaseId.slice(0,12)+" · "+releaseSpec.name;
    let detail;
    if(recovery&&row?.state==="queued"&&registeredVersion(row.spec)){
      detail="已登记，仍在排队。未确认卸载，勿重复提交。";
    }else if(row&&["review","accepted"].includes(row.state)){
      const data=await api("result",{ident:releaseId,preview:row.state==="review"});
      let bytes;
      try{bytes=await checkedReply(row,data)}
      catch{throw Error("卸载回执未通过核对，请保留原任务，勿重复提交。")}
      detail=unloadSummary(new TextDecoder().decode(bytes),releaseSpec.name);
    }else throw Error("卸载结果待核实，请核对原单。");
    if(!live())return;
    if(ownRelease()!==row)throw Error("卸载记录已变化，请重新核对。");
    const message=label+" · "+detail;
    if(recovery&&localPending.held(pid,releaseId)&&!localPending.acknowledgeRelease(row,message))return;
    releaseInfo.textContent=message+" 追问未发送。";
    releaseRead=true;
  }
  const recover=button("核对本次卸载回执",async()=>{
    if(!live()||!releaseId||releaseRead||pending||checking||sending)return;
    pending=true;update();
    try{
      const before=syncSeq;
      await refresh();
      if(!live())return;
      if(displayedSeq<=before)throw Error("卸载状态尚未刷新。");
      await readRelease(true);
      if(live()&&releaseRead){
        $("preview").querySelector(".error")?.remove();
        await scan();
      }
    }finally{pending=false;update()}
  },"link");
  function releaseTarget(){
    if(!live()||reason()||localPending.held(pid)||laneBlock("text"))return;
    return checkedResident(original(),minimum);
  }
  async function releaseResident(){
    if(pending||sending||checking||scanning||releaseId)return;
    const resident=releaseTarget();
    if(!resident||pendingUnloads(resident).length)return;
    const targetKey=registrationKey(resident),answerKey=registrationKey(original());
    const same=()=>registrationKey(releaseTarget())===targetKey&&registrationKey(original())===answerKey;
    pending=true;update();
    releaseInfo.textContent="正在核对原回答和驻留版本…";
    try{
      const before=syncSeq;
      await refresh();
      if(!live())return;
      await scan();
      const refreshed=releaseTarget();
      if(displayedSeq<=before||!refreshed||!same()||pendingUnloads(refreshed).length){
        releaseInfo.textContent="驻留、许可或任务已变化，未登记卸载。请重新核对。";
        return;
      }
      if(!confirm("确认卸载 "+resident.name+"（"+resident.digest+"）？请先核实其他程序不在使用。不会删除文件或提交追问。")){
        releaseInfo.textContent="已取消，未登记卸载。";
        return;
      }
      releaseId=crypto.randomUUID().replaceAll("-","");
      const args={project:t.project,request:releaseId,kind:"unload",name:resident.name,pin:resident.digest,
        minimum:0,source:"",license_note:""};
      releaseSpec=args;
      const label="卸载任务 "+releaseId.slice(0,12);
      releaseInfo.textContent=label+" 正在登记，请勿重发。";
      await sendPrepared(false,args,start,new Uint8Array(0),refreshed);
      if(!live())return;
      // The registration snapshot must still contain the same accepted
      // answer. Only our own newly registered release may be executed.
      await scan();
      const row=ownRelease(),existing=pendingUnloads(resident);
      if(!same()||!row||existing.length!==1||existing[0]!==row){
        releaseInfo.textContent=label+" 已登记，本窗口未请求执行。请在任务中心核对。";
        return;
      }
      releaseInfo.textContent=label+" 正在执行，追问未发送。";
      await executeQueued(row);
      if(!live())return;
      await readRelease(false);
    }catch(e){
      // Only an explicit registration refusal rules out this temporary
      // receipt. A lost submission or execution still needs reconciliation.
      if(e.modelNotRegistered||e.unloadPending){
        releaseId="";releaseSpec=null;
        releaseInfo.textContent="本次未登记新卸载任务。追问未发送。";
      }else{
        releaseInfo.textContent=releaseId?"请核对卸载任务 "+releaseId.slice(0,12)+"，勿重复提交。追问未发送。":
          "暂时无法核对，未登记卸载。";
      }
      throw e;
    }finally{
      pending=false;update();
    }
  }
  const release=button("核对并卸载驻留模型",releaseResident,"link");
  const queue=button("仅排队",()=>ask(false)),send=button("授权并追问",()=>ask(true),"primary");
  info.append(queue,send);
  area.append(el("h3","引用这条回答追问"),note,question,
    el("small",name+" · "+registeredVersion(t.spec)+" · "+(hasMinimum?minimum+" MiB":"显存门槛未核实")),
    details("本次沿用的来源与许可",{来源:source,许可:license_note}),release,releaseInfo,recover,info,status);
  area.hidden=true;
  $("preview").append(area);
  function open(){
    if(!live())throw Error("请重新打开原回答。");
    area.hidden=false;question.focus();area.scrollIntoView({block:"nearest"});
  }
  const launch=button("引用回答追问",open);
  const warning=el("small");warning.setAttribute("role","status");
  const retry=button("刷新原模型状态",async()=>{
    if(!live()||pending||checking)return;
    checking=true;update();
    try{
      if(laneBlock("text")||localPending.held(pid)||own().some(row=>
        row.spec.kind==="unload"&&row.state==="queued"&&!row.revoked))await refresh();
      if(live())await scan();
    }
    catch(e){if(!device.catalogStale)throw e}
    finally{checking=false;update()}
  });
  $("decisions").append(launch,retry,warning);
  function update(){
    if(!live())return;
    const hold=reason()||(localPending.held(pid)?"有回执中断，请先在原项目核对，勿重复发送。":"");
    const wait=hold?"":laneNotice(laneBlock("text"))||queueResources({kind:"text",name,pin,minimum},t);
    const resident=!pending&&!sending&&!releaseId&&wait&&releaseTarget();
    const exists=resident&&pendingUnloads(resident).length;
    release.hidden=!resident||!!exists;
    recover.hidden=!releaseId||releaseRead||pending||checking||sending;
    warning.hidden=!hold&&!wait;
    warning.textContent=hold?"暂不能追问。"+hold+" 原回答仍可查看和下载。":
      wait?wait+(exists?" 本项目已有卸载任务，先核对原单。":"")+" 可仅排队，或在这里刷新后再追问。刷新不会发送。":"";
    retry.hidden=warning.hidden||answerBytes>65536||!hasMinimum;
    retry.disabled=pending||checking||catalogBusy;
    launch.disabled=queue.disabled=pending||sending||!!hold;
    send.disabled=queue.disabled||!!wait;
    question.readOnly=pending||!!hold;
  }
  updateFollowUp=update;
  update();
  if(recovered){
    question.value=recovered;
    status.textContent="已找回追问草稿。未重发，请核对原回答和许可。";
    open();
  }
}
async function show(t,download=false,recovered="",card=null){
  const start=visit;
  if(card&&!card.isConnected)return;
  // A later preview owns the dialog, even if the first read finishes first.
  const epoch=download?receiptEpoch:++receiptEpoch;
  const superseded=()=>!download&&(epoch!==receiptEpoch||start!==visit||locked||pid!==t.project);
  const modelReply=!t.local_receipt&&["text","embedding","load","unload","import"].includes(t.spec.kind);
  if(modelReply&&!currentReply(t))throw Error("原任务已变化，请刷新后核对。");
  let data;
  try{data=await api("result",{ident:t.id,preview:t.state==="review"});}
  catch(error){
    if(superseded())return;
    if(!t.local_receipt||download)throw error;
    if(epoch===receiptEpoch&&pid===t.project&&!$("panel").open){
      tell("回执暂不可用，请核对任务状态。");
      refresh().catch(problem);
    }
    return;
  }
  if(start!==visit||locked||pid!==t.project||superseded())return;
  if(t.local_receipt&&!download&&!await canShowReceipt(t,epoch))return;
  let bytes;
  if(modelReply){
    try{bytes=await checkedReply(t,data)}
    catch{
      if(superseded())return;
      throw Error(({embedding:"向量样本",unload:"卸载回执",load:"预热回执",import:"导入回执"}[t.spec.kind]||"回答")+"未通过核对，请重新读取原任务，勿重复发送。");
    }
    if(pid!==t.project||epoch!==receiptEpoch||(card&&!card.isConnected))return;
  }else bytes=Uint8Array.from(atob(data.data),c=>c.charCodeAt(0));
  const ext=data.suffix;
  const blob=new Blob([bytes],{type:({png:"image/png",mp4:"video/mp4"})[ext]||"text/plain"});
  if(download){
    const a=el("a");a.href=URL.createObjectURL(blob);a.download=t.id+"."+ext;a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);return;
  }
  const text=["txt","json"].includes(ext)?new TextDecoder().decode(bytes):"";
  let body;
  if(ext==="txt")body=renderText(text);
  else if(modelReply&&t.spec.kind==="unload")body=el("p",unloadSummary(text,t.spec.name));
  else if(modelReply&&t.spec.kind==="load")body=el("p",loadSummary(text,t.spec.name,t.spec.pin));
  else if(t.spec.kind==="report")body=reportTable(text);
  else if(ext==="json")body=el("pre",JSON.stringify(JSON.parse(text),null,2));
  else{
    body=el(ext==="png"?"img":"video");currentURL=URL.createObjectURL(blob);body.src=currentURL;
    body.controls=true;body.alt="图片成果";
  }
  showing=t.id;showingReply=modelReply?t:null;
  modal(t.local_receipt?"本机复核回执 · "+receiptNumber(t):
    labels[t.spec.kind]+" · "+(t.spec.model?.base?.label||t.spec.name||t.id.slice(0,8))+
      (modelReply?" · "+receiptNumber(t):""),body);
  watchReceipt(t);
  if(modelReply&&t.spec.kind==="import")$("preview").prepend(el("p",importSummary(t,t.spec,text)));
  else if(modelReply)$("preview").prepend(el("small",registeredVersion(t.spec)));
  if(modelReply&&t.spec.kind==="embedding")$("preview").prepend(el("p",vectorSummary(text,t.spec.name)));
  if(ext==="txt"){
    if(t.spec.release_after_text===true)
      $("preview").append(el("p","本次推理已请求用完卸载。显存是否回收，请刷新设备核对。"));
    $("preview").append(details("查看原文",text));
    if(t.state==="accepted")$("decisions").append(button("复制原文",async()=>{
      await navigator.clipboard.writeText(text);$("decisions").firstChild.textContent="已复制";
    }));
  }
  if(t.local_receipt)$("preview").prepend(el("p","这里只显示固定回执。保留回执不会确认本机报告，也不会写入记忆。"));
  $("preview").append(receipt(t));
  if(t.state==="review")$("decisions").append(button("稍后验收",()=>$("panel").close()),button(t.local_receipt?"仅保留回执":"确认验收并保留",()=>decide(t,"accept",t.hash),"primary"));
  else $("decisions").append(button("下载成果",()=>show(t,true),"primary"));
  if(modelReply)offerFollowUp(t,recovered,bytes.length);
}
async function restoreReference(t){
  const ref=t.spec.model?.answer_reference,start=visit,scope=revision;
  const original=state.tasks.find(r=>r.id===ref?.task);
  if(remote||project()?.closed||!ref||ref.version!==1||!original||original.project!==pid||pid!==t.project||
     original.hash!==ref.hash||original.state!=="accepted"||!currentReply(original)||
     original.spec.kind!=="text"||original.spec.pin!==t.spec.pin||original.spec.name!==t.spec.name||
     !["failed","abandoned"].includes(t.state))throw Error("无法核对原回答，未恢复追问。");
  const raw=await api("draft",{ident:t.id,project:pid});
  if(typeof raw!=="string"||!raw.trim())throw Error("追问草稿为空，未恢复。");
  const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(raw));
  if(Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("")!==t.spec.input_hash||
     !state.tasks.includes(t)||scope!==revision||pid!==t.project||start!==visit||$("panel").open)
    throw Error("草稿或页面已变化，未恢复追问。");
  await show(original,false,raw);
}
async function restore(t){
  const chat=t.spec.model?.chat_receipts;
  if(chat&&chat.version!==2)throw Error("旧版对话包含历史上下文，请保留原任务记录并另行提问。");
  if(t.spec.model?.answer_reference)throw Error("请从已验收的原回答另行追问。");
  if(!confirm("恢复该任务的输入到文本草稿？现有文本草稿将被替换，执行前仍须重新授权。"))return;
  const token=change;
  const [draft]=await Promise.all([api("draft",{ident:t.id,project:pid}),scan()]);
  if(t.project!==pid||token!==change)throw Error("页面已切换，未覆盖当前输入");
  const m=uniqueModels().find(m=>m.name===t.spec.name&&m.digest===t.spec.pin);
  if(m?.studio_origin==="unverified")throw Error("原模型尚未核实，未覆盖草稿。");
  if(!m)throw Error("原模型未发现或摘要变化，未覆盖草稿");
  navigate("studio","text");
  if(chatEnabled||chat?.version===2){resetChat("已恢复此次问题，原历史上下文不再发送。");renderChat();}
  if(!matchesRegistration(t,m)){
    reselect=true;$("model").value="";choose(null);fill();
    $("input").value=draft;updateCounter();$("input").focus();
    tell("已恢复原问题。原许可与当前登记不一致或无法核对，请重新选择模型。");
    return;
  }
  $("model").value=m.name;choose(m);
  $("input").value=draft;fill(t.spec);edits.set(profilesKey(),fields());
  $("reuse").textContent="已恢复登记 · 请核对用途";$("grant").open=false;
  updateCounter();$("input").focus();tell("已恢复原问题和模型资料，确认后即可生成。");
}
function revoke(t){
  if(confirm("撤权后丢弃待验成果。已经发出的请求可能仍会继续，确认撤权？"))return decide(t,"revoke");
}
function queueNotice(t){
  if(remote)return remoteTasks.queueNotice(t);
  if(t?.state!=="queued")return "";
  if(t.revoked)return "任务已撤权，不能执行。";
  if(t.run_hold==null)return "";
  if(t.run_hold==="grant_changed")return "原模型许可已变化，这条排队任务不能再执行。重新授权只适用于新任务。";
  if(t.run_hold==="original_role")return "无法确认原提交角色仍有该版本的许可。保留原任务，不会借用其他许可执行，请勿重发。";
  if(t.run_hold==="context_changed")return "追问引用的原回答已撤回或无法核实。原任务保留，不能执行。";
  return "暂时无法核实这条排队任务的模型许可，请刷新核对。";
}
// A local device read cannot certify a private queue entry. The files may
// still have exactly the same digest after revocation and reapproval.
const grantReads=new Map();
function privateQueue(t){
  const s=t.spec;
  return !remote&&t.state==="queued"&&!t.revoked&&
    ["text","load","embedding","unload"].includes(s?.kind)&&
    !["owner","test","existing:test"].includes(s.model_grant);
}
function needsGrantRead(t){
  return privateQueue(t)&&displayedSeq<=(grantReads.get(t.spec.name)??-1);
}
function laneBlock(k=kind){
  const lane=["video","report"].includes(k)?"cpu":"gpu";
  return state.tasks.find(t=>["running","unknown"].includes(t.state)&&
    (t.spec.lane??(["video","report"].includes(t.spec.kind)?"cpu":"gpu"))===lane)||
    (lane==="gpu"&&state.install_hold?{install:state.install_hold}:undefined);
}
function installationNotice(hold=state.install_hold){
  return hold==="model_install_pending"?
    "模型下载中或结果待核实。请在本机「模型中心 → 下载与许可」核对，勿重复安装。原任务保留，不会自动执行。":
    "暂时无法核实模型安装记录。请刷新任务状态，勿重复安装或发送。";
}
function offerInstallCheck(box,block){
  if(!remote&&state.remote_configurable&&block.install==="model_install_pending")
    box.append(button("核对模型安装",()=>$("personalModels").click(),"link"));
}
function laneNotice(block){
  if(!block)return "";
  if(block.install)return installationNotice(block.install);
  return block.state==="unknown"?
    "上一项任务尚未确认停止。请在本机核实后刷新任务状态，勿重复发送。":
    "同一执行通道正在使用。请等待完成后刷新任务状态，原单不会自动执行。";
}
function registeredVersion(spec){
  if(!["text","load","embedding","unload"].includes(spec.kind)||!spec.name||spec.model?.name!==spec.name||
     typeof spec.pin!=="string"||!/^(?:sha256:)?[a-f0-9]{64}$/i.test(spec.pin)||spec.model.digest!==spec.pin)return "";
  return "登记版本 "+spec.pin.replace(/^sha256:/i,"").slice(0,12);
}
function registeredTask(t){
  return registeredVersion(t.spec)&&t.spec.request===t.id&&t.spec.project===t.project&&
    state.tasks.filter(row=>row.id===t.id).length===1;
}
function registeredMinimum(spec){
  return Number.isSafeInteger(spec.minimum)&&spec.minimum>0;
}
function queueActionNotice(t){
  const scope=queueNotice(t);
  if(scope||t.state!=="queued")return scope;
  if(needsGrantRead(t))return "原任务的模型许可待核对。请刷新任务状态，勿重复发送。";
  const needsRead=remote ? !remoteTasks.canRun(state,t.id) :
    lastOwnerRun.has(t.id)&&displayedSeq<=lastOwnerRun.get(t.id);
  if(needsRead)
    return "执行回执待核对，请先刷新原任务，勿重复执行。";
  if(["text","load","embedding","unload"].includes(t.spec.kind)&&!registeredTask(t))
    return "无法核对原任务及模型，请刷新任务列表。";
  if(["text","load","embedding"].includes(t.spec.kind)&&!registeredMinimum(t.spec))
    return "原单最低空闲显存未核实，请核对任务记录。";
  return "";
}
function executeQueued(t){
  if(t.project!==pid||t.state!=="queued"||state.tasks.filter(row=>row.id===t.id).length!==1||
     !state.tasks.includes(t)||t.spec?.project!==t.project||t.spec.request!==t.id)
    throw Error("当前无法核对原任务，请刷新任务列表。");
  const hold=queueActionNotice(t)||laneNotice(laneBlock(t.spec.kind))||queueResources(t.spec,t);
  if(hold)throw Error(hold);
  return run(t.id,t.project);
}
// Use the full snapshot, not the visible page or the short event history.
// The ledger serializes model descriptors canonically, including array order.
function answerLinks(tasks,projectId){
  const parents=new Map(),children=new Map(),byId=new Map();
  if(remote||!projectId)return {parents,children};
  for(const t of tasks)byId.set(t.id,byId.has(t.id)?null:t);
  function eligible(t){
    const s=t?.spec;
    return s?.kind==="text"&&!t.local_receipt&&t.project===projectId&&s.project===projectId&&
      typeof t.id==="string"&&/^[a-f0-9]{32}$/.test(t.id)&&t.id===s.request&&byId.get(t.id)===t&&
      Object.hasOwn(names,t.state)&&(s.model_grant==null||s.model_grant==="owner")&&registeredVersion(s);
  }
  function descriptor({answer_reference,...model}){return JSON.stringify(model)}
  for(const t of tasks){
    const ref=t.spec?.model?.answer_reference;
    if(ref?.version!==1||Object.keys(ref).length!==3||typeof ref.hash!=="string"||
       !/^[a-f0-9]{64}$/.test(ref.hash)||!eligible(t))continue;
    const parent=byId.get(ref.task);
    if(parent===t||!eligible(parent)||parent.state!=="accepted"||parent.revoked!==0||
       parent.hash!==ref.hash||parent.spec.owner!==t.spec.owner||
       parent.spec.model_grant!==t.spec.model_grant||parent.spec.pin!==t.spec.pin||
       parent.spec.name!==t.spec.name||descriptor(parent.spec.model)!==descriptor(t.spec.model))continue;
    parents.set(t,parent);
    if(!children.has(parent))children.set(parent,[]);
    children.get(parent).push(t);
  }
  return {parents,children};
}
function appendAnswerLinks(box,t,links){
  const parent=links.parents.get(t),children=links.children.get(t);
  if(!parent&&!children)return;
  const snapshot=state.tasks;
  const current=()=>box.isConnected&&state.tasks===snapshot&&t.project===pid;
  if(parent)box.append(locatorButton(parent,current,"定位原回答"));
  if(!children)return;
  const list=el("details","","replyList");
  list.append(el("summary","直接追问 · "+children.length));
  for(const child of children){
    const row=el("div","","row spread");
    const status=child.revoked?"已撤权 · "+names[child.state]:names[child.state];
    row.append(el("small",localTime(child.created)+" · "+child.id.slice(0,12)+" · "+status),
      locatorButton(child,current,"定位追问"));
    list.append(row);
  }
  box.append(list);
}
// The original answer and composer may refer to different models. Only
// consider one checked resident and the threshold of the actual question.
function checkedResident(target,minimum){
  if(remote||!target||locked||localChoice||
     catalogBusy||device.catalogStale||device.catalog_incomplete||device.engine?.catalog_incomplete||
     missingReading()||!supports(target,"completion"))return;
  const models=uniqueModels();
  const checked=m=>["verified","existing"].includes(m?.studio_origin)&&!m.file_hold&&!m.import_hold;
  if(!models.includes(target)||!checked(target))return;
  const resident=models.find(occupyingMemory);
  if(!checked(resident)||residency(target)==="alias")return;
  if(resident!==target||lowMemory(minimum))return resident;
}
// Only a navigation bookmark for this visit. It never contains the
// question and cannot grant permission or run either operation.
let memoryReturn=null;
function draftReleaseTarget(){
  if(view!=="studio"||kind!=="text"||sending||!pid||project()?.closed!==0||
     localPending?.held(pid)||laneBlock("text"))return;
  return checkedResident(selected,Number($("minimum").value));
}
function openDraftReclaim(projectId,target,resident){
  if(scanning||$("panel").open||pid!==projectId||selected!==target||!resident||draftReleaseTarget()!==resident)
    throw Error("项目或模型已变化，请重新核对。");
  selectCatalogModel(resident,true);
  memoryReturn={draft:true,project:pid,registration:registrationKey(resident),target:registrationKey(target)};
  controls();
}
function memoryTarget(t){
  if(locked||remote==="test"||!project()||project().closed||pid!==t.project||
     t.state!=="queued"||t.revoked||t.run_hold||t.spec.kind!=="text"||
     !/^[a-f0-9]{32}$/.test(t.id)||!/^[a-f0-9]{64}$/.test(t.spec.input_hash)||
     !state.tasks.includes(t)||queueActionNotice(t)||laneBlock("text")||
     running.has(t.id)||localPending?.held(pid))return;
  let target;
  queueResources(t.spec,t,m=>{target=m});
  return target;
}
function openReclaim(t,model){
  if(sending||scanning||localChoice||$("panel").open||!model||memoryTarget(t)!==model||pendingUnloads(model).length)
    throw Error("任务或设备状态已变化，请重新核对。");
  navigate("models","unload");
  memoryReturn={id:t.id,project:pid,registration:registrationKey(model),input:t.spec.input_hash,pin:t.spec.pin,
    name:t.spec.name,minimum:t.spec.minimum,approval:t.approval_version};
  $("model").value=model.name;
  choose(model);
  $("model").focus();
}
function pendingUnloads(m){
  return own().filter(row=>!row.revoked&&["queued","running","unknown"].includes(row.state)&&
    row.spec.kind==="unload"&&row.spec.name===m.name&&row.spec.pin===m.digest);
}
async function returnQuestion(link){
  if(locked||!link||link!==memoryReturn||link.project!==pid||sending||kind!=="unload")return;
  const before=syncSeq;
  await refresh();
  if(locked||link!==memoryReturn)return;
  if(displayedSeq<=before)throw Error("原任务尚未刷新，请稍后再核对。");
  // Even a failed probe marks the catalog stale. Keep the original
  // question reachable in that case, with execution still blocked.
  try{await scan()}catch(e){if(!device.catalogStale)throw e}
  if(locked||link!==memoryReturn||link.project!==pid||sending||kind!=="unload")return;
  if(link.draft){
    const draft=drafts.get(pid+"text");
    if(remote||project()?.closed!==0||!draft||localChoice||$("panel").open||
       (draft.selected&&registrationKey(draft.selected)!==link.target))
      throw Error("草稿或项目已变化，请在创作台核对。");
    navigate("studio","text");
    $("input").focus();
    return;
  }
  const t=state.tasks.find(row=>row.id===link.id), s=t?.spec;
  if(s?.kind!=="text"||s.input_hash!==link.input||s.pin!==link.pin||s.name!==link.name||
     s.minimum!==link.minimum||t.approval_version!==link.approval||!registeredVersion(s))
    throw Error("原问题或许可已变化，请在任务中心核对。");
  locateTask(t);
}
function taskRow(t,links){
  const box=el("article"),row=el("div","","row"),spec=t.spec;
  box.dataset.task=t.id;
  const mark=el("div","","kind "+spec.kind);mark.append(icon(icons[spec.kind],20));
  const item=el("div","","item");
  item.append(el("strong",labels[spec.kind]+(spec.name?" · "+(spec.model?.base?.label||spec.name):"")),el("small",localTime(t.created)+"　"+receiptNumber(t)));
  const version=registeredVersion(spec);
  if(version)item.append(el("small",version));
  if(spec.model?.answer_reference)item.append(el("small","引用回答 · "+String(spec.model.answer_reference.task).slice(0,12)));
  const buttons=el("div","","row buttons");
  const badge=el("span",names[t.state]+(t.revoked&&["running","unknown"].includes(t.state)?" · 已撤权":""),"tag "+(colors[t.state]||""));
  row.append(mark,item,badge,buttons);box.append(row);
  if(t.state==="queued"&&!t.revoked&&["text","load","embedding"].includes(spec.kind)&&
     registeredTask(t)&&registeredMinimum(spec))
    box.append(el("p","原单最低空闲显存 "+spec.minimum+" MiB。修改表单不会改变原单。"));
  const hold=queueActionNotice(t);
  const block=t.state==="queued"&&laneBlock(spec.kind);
  if(hold){
    const note=el("p",hold);
    if((needsGrantRead(t)&&!t.run_hold)||(spec.model?.import_receipt&&t.run_hold==="unconfirmed"))
      note.append(button("刷新任务状态",refreshBlock,"link"));
    box.append(note);
  }
  else if(block){
    const note=el("p",laneNotice(block));
    note.append(button("刷新任务状态",refreshBlock,"link"));
    if(block.install)offerInstallCheck(note,block);
    else if(block.project===pid)note.append(locatorButton(block,()=>laneBlock(spec.kind)===block,"定位占用任务"));
    box.append(note);
  }
  else if(t.state==="queued"&&!running.has(t.id)&&!localPending?.held(t.project,t.id)){
    const execute=button("执行",()=>executeQueued(t));
    buttons.append(execute);
    if(["text","load","embedding","unload"].includes(spec.kind)){
      const info=el("p"),text=el("span"),options=el("span");
      info.append(text,button("刷新设备",()=>scan(true),"link"),options);
      box.append(info);
      const update=()=>{
        const note=queueResources(spec,t);
        text.textContent=note;
        execute.hidden=Boolean(note);
        info.hidden=!note;
        options.replaceChildren();
        const target=note&&spec.kind==="text"&&lowMemory(spec.minimum)&&memoryTarget(t);
        if(target){
          const pending=pendingUnloads(target);
          if(pending.length===1)options.append(locatorButton(pending[0],()=>memoryTarget(t)===target,"定位已有卸载"));
          else if(pending.length)options.append("本项目已有卸载单，请先核对。");
          else options.append(button("准备卸载此版本",()=>openReclaim(t,target),"link"));
        }
      };
      queueUpdates.push(update);update();
    }
  }
  if(t.local_receipt){
    box.append(el("small",t.state==="review"?
      "本机复核回执 · 请在终端确认报告。若终端已中断，可撤权后重新申请。":
      "本机复核回执 · 任务状态不能证明报告已确认。"));
  }
  if(t.state==="review")buttons.append(button(t.local_receipt?"查看回执":"预览并验收",()=>show(t,false,"",box),"link"));
  if(t.state==="accepted")buttons.append(button("查看",()=>show(t,false,"",box),"link"),button("下载成果",()=>show(t,true)));
  if(spec.kind==="text"&&["abandoned","failed"].includes(t.state)&&!project().closed){
    if(spec.model?.chat_receipts?.version===2)buttons.append(button("恢复本次问题（不含历史）",()=>restore(t),"link"));
    else if(!spec.model?.answer_reference&&!spec.model?.chat_receipts)buttons.append(button("恢复为文本草稿",()=>restore(t),"link"));
    else if(!remote&&spec.model?.answer_reference)buttons.append(button("恢复追问草稿",()=>restoreReference(t),"link"));
  }
  if(t.state==="unknown"&&remote)box.append(el("p","执行结果待核实。只有本机工作台可以登记停止依据。"));
  if(t.state==="unknown"&&!remote)buttons.append(button("登记停止依据",()=>{
    const note=prompt("仅在独立确认该请求或相关进程结束后，填写至少 8 字的核实依据。仅超时不可解除占用。");
    if(note)return decide(t,"stopped",note);
  }));
  if(t.state==="failed"){
    const event=state.events.find(e=>e.task===t.id&&e.action==="failed");
    if(event)box.append(el("small",event.note));
  }
  if(!t.revoked&&["queued","running","review","unknown"].includes(t.state))buttons.append(button("撤权",()=>revoke(t),"danger"));
  const more=button("",async()=>{
    if(t.local_receipt&&!await canShowReceipt(t,++receiptEpoch))return;
    const data=receipt(t);data.open=true;
    modal((t.local_receipt?"本机复核回执":labels[spec.kind])+" · "+receiptNumber(t),data);
    watchReceipt(t);
  },"icon");
  more.title="任务回执和授权";more.setAttribute("aria-label",more.title);more.append(icon("more"));
  buttons.append(more);
  appendAnswerLinks(box,t,links);
  return box;
}
let miniEpoch=0;
function drawMini(){
  const offers=remote||view!=="studio"||!project()||project().closed
    ? [] : (state.mini_offers||[]).filter(o=>o.project===pid);
  let card=$("miniCenter");
  if(state.mini_demo)document.body.classList.add("mini-demo");
  if(!offers.length&&!state.mini_demo){card?.remove();return;}
  if(!card){
    card=el("section","","card");card.id="miniCenter";
    $("compose").before(card);
  }
  const row=el("div","","row");
  const rehearsal=state.mini_demo&&typeof state.mini_slot==="string";
  const title=rehearsal&&state.mini_slot?"合成项目 "+state.mini_slot:"小程序";
  card.replaceChildren(el("h2","开发中心 · "+title),
    el("p","仅下载原生源码 ZIP，不含项目资料或 AppID。每份邀请限用一次。"),row);
  if(!offers.length)row.append(el("p",rehearsal?
    "暂无下载。请在本机终端选择项目并授权，再刷新。":"已无待下载工程，请返回本机终端退出。"));
  if(rehearsal)row.append(button("刷新本机选择",()=>refresh()));
  for(const offer of offers){
    const name=offer.target==="wechat"?"微信":"抖音";
    const template=offer.template==="catalog"?"商品目录":offer.template==="booking3"?"三时段预约":"预约";
    const color=offer.color==="blue"?"蓝色":"青绿";
    row.append(button("下载"+name+"工程 · "+template+" · "+color+" · v"+offer.revision,async()=>{
      const epoch=miniEpoch;
      if(pid!==offer.project||!state.mini_offers?.some(x=>x.ticket===offer.ticket))return;
      let result;
      try{result=await api("miniExport",offer);}
      catch(error){
        if(epoch!==miniEpoch)return;
        await refresh();
        throw error;
      }
      if(epoch!==miniEpoch||pid!==offer.project||project()?.closed)return;
      const live=()=>epoch===miniEpoch&&pid===offer.project&&!project()?.closed&&
        state.mini_offers?.some(x=>x.ticket===offer.ticket&&x.sha256===offer.sha256);
      if(!live())return;
      let bytes;
      try{
        if(!result.data||result.data.length>65536||result.sha256!==offer.sha256)throw Error();
        bytes=Uint8Array.from(atob(result.data),c=>c.charCodeAt(0));
        const hash=await crypto.subtle.digest("SHA-256",bytes);
        const hex=Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("");
        if(hex!==offer.sha256)throw Error();
      }catch{
        if(!live())return;
        state.mini_offers=state.mini_offers.filter(x=>x.ticket!==offer.ticket);
        drawMini();
        throw Error("工程校验失败，已停止下载。请重新核对本机版本。");
      }
      if(!live())return;
      const a=el("a");
      a.href=URL.createObjectURL(new Blob([bytes],{type:"application/zip"}));
      a.download=offer.revision==="0"?offer.target+"-demo.zip":
        [offer.target,offer.template,offer.color,"v"+offer.revision].join("-")+".zip";
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
      state.mini_offers=state.mini_offers?.filter(x=>x.ticket!==offer.ticket);
      drawMini();tell("已请求下载"+name+"示例，请在官方工具中核验。");
    }));
  }
}
// All summaries use only the already authorized snapshot. They never read
// another project's payload, infer a grant or execute an existing task.
function visibleProjectTasks(){
  const ids=new Set(state.projects.map(p=>p.id));
  return state.tasks.filter(t=>ids.has(t.project));
}
const overviewGroups=[
  ["等待",["queued"]],["运行中",["running"]],["待验收",["review"]],
  ["需核对",["unknown","failed"]],["已保留",["accepted"]]
];
function countStates(tasks,states){return tasks.filter(t=>states.includes(t.state)).length}
function overviewAttention(box){
  box.replaceChildren();box.hidden=!state.install_hold||remote==="test";
  if(box.hidden)return;
  box.append(el("strong","模型安装需要处理"),el("p",state.install_hold!=="model_install_pending"?"暂时无法读取原安装状态，先重新核对设备和任务，勿重复发送或下载。":remote==="personal"?
    "请在 Windows 本机的模型中心核对原下载。当前远程账户不能安装或恢复模型。表格等非 GPU 工作仍可按实际状态使用。":
    "原下载结果还没有核实。打开模型中心处理原记录，勿重复下载；不需要新建项目。"));
  if(state.install_hold==="model_install_pending"&&!remote&&state.remote_configurable===true)box.append(button("前往下载与许可",()=>navigate("models",undefined,false,"","catalog"),"primary"));
  else box.append(button("刷新状态",refreshBlock));
}
function paintOverview(){
  const active=["tasks","library"].includes(view),library=view==="library";
  const box=$("workspaceSummary");box.hidden=!active;
  if(!active)return;
  const tasks=visibleProjectTasks(), byProject=new Map(state.projects.map(p=>[p.id,[]]));
  for(const task of tasks)byProject.get(task.project).push(task);
  const attention=new Map([...byProject].map(([id,rows])=>[id,countStates(rows,["unknown","failed","review","running","queued"])]));
  const groups=library?[overviewGroups[4]]:overviewGroups;
  $("workspaceSummaryTitle").textContent=library?"全部项目的成果":"全部项目的任务";
  $("workspaceSummaryHint").textContent=library?"先选择成果所属项目，再预览或下载已保留的内容。":
    "查看所有可见项目的进度，选择项目查看原任务。";
  $("workspaceTotals").replaceChildren(...groups.map(([label,states])=>{
    const item=el("div","","overview-count");item.append(el("strong",String(countStates(tasks,states))),el("small",label));return item;
  }));
  overviewAttention($("workspaceAttention"));
  $("workspaceAttention").hidden=library||$("workspaceAttention").hidden;
  const rows=$("workspaceRows");rows.replaceChildren();
  for(const p of [...state.projects].sort((a,b)=>{
    return Number(Boolean(attention.get(b.id)))-Number(Boolean(attention.get(a.id)))||Number(Boolean(a.closed))-Number(Boolean(b.closed));
  })){
    const own=byProject.get(p.id);
    if(library&&!countStates(own,["accepted"]))continue;
    const row=el("button","","overview-project");row.type="button";
    row.setAttribute("aria-pressed",String(p.id===pid));
    row.setAttribute("aria-label",(library?"查看成果：":"查看任务：")+p.title+(p.closed?"，已结项":"")+(state.projects.some(q=>q.id!==p.id&&q.title===p.title)?"，"+p.id.slice(0,6):""));
    const detail=el("span","","overview-project-text");
    const title=el("strong",p.title),sub=el("small",(p.closed?"已结项 · ":"")+(library?"已保留 "+countStates(own,["accepted"]):groups.filter(([,states])=>countStates(own,states)>0).map(([label,states])=>label+" "+countStates(own,states)).join(" · ")||"还没有任务"));
    detail.append(title,sub);row.append(detail,icon("chevron"));
    row.onclick=()=>{switchTo(p.id,view);$("taskTitle").tabIndex=-1;$("taskTitle").focus({preventScroll:true});$("taskPanel").scrollIntoView({block:"start"})};
    rows.append(row);
  }
  if(!rows.children.length)rows.append(el("p",library?"还没有保留的成果。任务完成并验收后会出现在这里。":"还没有工作项目，从 AI 工作台开始即可。","empty"));
}
bind($("overviewRefresh"),()=>refresh());
function draw(){
  queueUpdates=[];
  localPending?.render();
  drawMini();
  if(receiptWatch&&!receiptMatches(receiptWatch.task,state.tasks)){
    stopReceipt();$("panel").close();tell("回执状态已变化，已关闭旧详情。");
  }
  if(!project()||project().closed)leaveReview();
  drawReview();
  projectList();controls();
  const choosing=view==="studio"&&(creating||!project()||project().closed);
  $("welcome").hidden=!choosing;
  if(choosing)overviewAttention($("welcomeAttention"));
  else {$("welcomeAttention").hidden=true;$("welcomeAttention").replaceChildren()}
  paintOverview();
  $("cancelCreate").hidden=!creating||!project();
  $("projectName").textContent=choosing?"开始工作":project()?.title||"私人空间";
  $("close").hidden=choosing||!project()||project().closed;
  $("compose").hidden=choosing||!project()||project().closed||!(view==="studio"||view==="models"&&modelTab==="runtime");
  $("create").disabled=creatingRequest||!displayedSeq||locked||Boolean(state.local_connection_hold);
  document.querySelectorAll("[data-start-kind]").forEach(b=>b.disabled=creatingRequest||!displayedSeq||locked||Boolean(state.local_connection_hold));
  $("version").textContent=state.build?"Git · "+state.build:"Studio 02";
  $("taskPanel").hidden=choosing||!project()||view==="rooms"||view==="models"&&modelTab!=="runtime";
  $("noProject").hidden=!(["tasks","library"].includes(view)&&!project()||view==="models"&&modelTab==="runtime"&&(!project()||project().closed));
  $("taskDownloads").hidden=view!=="tasks";
  $("closedMessage").hidden=choosing||!project()?.closed||!(view==="studio"||view==="models"&&modelTab==="runtime");
  const list=own(), filter=$("filter").value,term=$("search").value.toLowerCase().trim();
  const exact=view==="tasks"&&locatedId&&term===locatedId;
  const globalPending=countStates(visibleProjectTasks(),["unknown","review","running","queued"]);
  $("pending").textContent=globalPending||"";
  $("pending").setAttribute("aria-label",`${globalPending} 项待处理任务`);
  const filtered=list.filter(t=>{
    if(view==="library"&&t.state!=="accepted")return false;
    if(view==="tasks"&&filter){
      const group=({issue:["unknown","failed"],past:["abandoned","cancelled"]})[filter]||[filter];
      if(!group.includes(t.state))return false;
    }
    if(exact)return t.id===term;
    return !term||[labels[t.spec.kind],t.id,t.spec.name,registeredVersion(t.spec)&&t.spec.pin]
      .some(value=>typeof value==="string"&&value.toLowerCase().includes(term));
  });
  const compact=$("filters").hidden;
  $("taskTitle").textContent=compact?"最近任务":(view==="library"?"已保留成果":"项目任务")+" · "+(project()?.title||"未选择项目")+" · "+filtered.length;
  const links=answerLinks(state.tasks,pid);
  $("tasks").replaceChildren(...filtered.slice(0,compact?5:limit).map(t=>taskRow(t,links)));
  if(!filtered.length){
    const empty=el("div",term||filter?"没有匹配的任务":view==="library"?"验收并保留后，成果会在这里出现。":"还没有任务。","empty");
    empty.prepend(icon(view==="library"?"folder":"tasks",26));
    if(term||filter)empty.append(button("清除筛选",()=>{$("filter").value="";$("search").value="";locatedId="";draw()},"link"));
    else if(view==="library")empty.append(button("前往任务中心",()=>navigate("tasks"),"link"));
    else if(view==="tasks")empty.append(button("新建工作",openNewWork,"link"));
    $("tasks").append(empty);
  }
  $("more").hidden=compact||filtered.length<=limit;
  const ids=new Set(list.map(t=>t.id));
  $("history").textContent=state.events.filter(e=>ids.has(e.task)).map(e=>[localTime(e.stamp),e.task.slice(0,8),names[e.action]||e.action,e.note].join("  ")).join("\n")||"暂无记录";
  if(showing&&(!list.some(t=>t.id===showing&&["accepted","review"].includes(t.state))||
    (showingReply&&!currentReply(showingReply))))$("panel").close();
}
$("filter").onchange=$("search").oninput=()=>{locatedId="";limit=30;draw()};
$("more").onclick=()=>{limit+=30;draw()};
async function run(id,projectId){
  const start=visit;
  if(running.has(id))return;
  const finish=localPending?.begin(projectId,id,"run");
  running.add(id);const scope=revision;
  const tick=()=>{if(start===visit)refresh().catch(problem)};
  const poll=setInterval(tick,2000);
  let failure;
  try{
    tell("正在核对授权与资源，可以继续编辑草稿。");
    const call=api("run",{ident:id});
    setTimeout(()=>{if(running.has(id))tick()},180);
    const response=await call;
    if(finish&&response!==null)throw Error("执行回执格式不符，请先核对原任务。");
  }catch(e){
    failure=e;
    finish?.(e.refused===true,e.resourceConflict===true);
  }finally{
    clearInterval(poll);running.delete(id);
    requireVisit(start);
    if(!remote)lastOwnerRun.set(id,syncSeq);
    try{
      await refresh();
      if(finish&&!failure){
        const found=localPending.match(state.tasks,projectId,id);
        if(!found||found.state==="queued")throw Error("本次执行结果未确认，请刷新原任务。");
        finish(true);
      }
    }
    catch(e){finish?.(false);draw();throw e}
    finally{scan().catch(problem)}
  }
  const t=state.tasks.find(t=>t.id===id);
  if(failure)throw queueNotice(t)?Error(queueNotice(t)):failure;
  tell();
  if(t?.state==="review"&&chatEnabled&&chatContext.pending?.request===id&&projectId===pid){
    try{if(await collectChat(t))return}catch{tell("对话回答待核对；请使用原对话任务核对入口，不要重复发送。",true);return}
  }
  if(t?.state==="review"&&scope===revision&&projectId===pid&&!$("panel").open)await show(t);
  else if(t?.state==="review")tell("任务已完成，可在原项目验收");
}
async function submit(now){
  const start=visit;
  if(sending)return;
  const k=kind, file=$("file").files[0],m=selected,id=pid;
  if(!id||project()?.closed)throw Error("请先创建一个开放项目");
  if(now&&laneBlock(k))throw Error(laneNotice(laneBlock(k))+"本次未登记，可选择仅排队。");
  if(needsModel(k)&&!m){$("model").focus();throw Error("请选择要使用的本地模型")}
  if(engineChoice(k)&&(catalogBusy||device.catalogStale||!choices().includes(m)))
    throw Error("模型目录尚未核实，请刷新设备后再提交。");
  if(["text","load"].includes(k)&&!supports(m,"completion"))
    throw Error("当前版本未确认文本生成能力，未提交。");
  if(k==="load"&&pendingLoads(m,fields()).length)
    throw Error("本项目已有相同预热任务，请先核对原单。");
  if(k==="unload"&&pendingUnloads(m).length)
    throw Error("本项目已有卸载任务，请先核对原单。");
  if(now&&["text","load"].includes(k)){
    const conflict=queueResources({kind:k,name:m.name,pin:m.digest,minimum:Number($("minimum").value)});
    if(conflict)throw Error(conflict+" 本次未登记，可选仅排队。");
  }
  if(!$("grant").hidden&&!ready(fields())){
    $("grant").open=true;
    [$("source"),$("license"),$("minimum")].find(input=>!input.value.trim()||!input.validity.valid)?.focus();
    throw Error("请先填写来源、许可与适用的显存门槛");
  }
  if(file&&file.size>8388608)throw Error("输入超过 8 MiB");
  if(k==="video"&&!file)throw Error("请先选择 PNG 文件");
  if(!$("editor").hidden&&!file&&!$("input").value.trim()){$("input").focus();throw Error("请先填写内容")}
  const args={project:id,request:crypto.randomUUID().replaceAll("-",""),kind:k,name:needsModel(k)?m.name:"",
    pin:k==="import"?$("pin").value.trim().toLowerCase():needsModel(k)?m.digest:"",
    source:"",license_note:"",minimum:0};
  if(k==="comfy"&&m.workflow==="sdxl-v1"){
    if($("xlLora").selectedIndex<0)throw Error("LoRA 已变化，请重新选择");
    const addon=device.loras?.find(a=>a.name===$("xlLora").value);
    if(addon&&!$("xlStrength").checkValidity())throw Error("请核对 LoRA 强度");
    Object.assign(args,{negative:$("xlNegative").value,lora:addon?.name||"",
      lora_pin:addon?.digest||"",strength:addon?Number($("xlStrength").value):1});
  }
  if(k==="import"&&$("managedName").dataset.asset)args.asset=$("managedName").dataset.asset;
  if(remote==="personal"&&engineChoice(k)){
    const stamp=m.approval_version??(k==="unload"?m.release_version:null);
    if(stamp)args.approval_version=stamp;
  }
  if(!$("grant").hidden)Object.assign(args,fields(),{minimum:k==="import"?0:Number($("minimum").value)});
  const prompt=$("editor").hidden?"":$("input").value;
  if(now&&["import","unload"].includes(k)&&!confirm(k==="import"?"确认导入到本机 Ollama 模型库？结项不会移除模型。":"确认卸载 "+m.name+"？请先核实其他程序不在使用。"))return;
  tell(k==="comfy"&&m.workflow==="sdxl-v1"?"正在核对 SDXL 权重和图片引擎…":k==="comfy"?"正在校验三份模型文件，首次读取约 20.7 GB，请稍候…":"正在登记"+labels[k]+"…");
  // Only the composer depends on the visible selection. A follow-up and
  // its unload action have their own binding inside the answer window.
  const edit=change,key=registrationKey(m);
  const stillSelected=()=>edit===change&&id===pid&&k===kind&&project()?.closed===0&&
    key===registrationKey(selected)&&(k!=="import"||(
      $("pin").value.trim().toLowerCase()===args.pin&&($("managedName").dataset.asset||"")===(args.asset||"")))&&
    ($("grant").hidden||(
      $("source").value===args.source&&$("license").value===args.license_note&&
      (k==="import"||Number($("minimum").value)===args.minimum)));
  let chatTicket=null;
  if(k==="text"&&chatEnabled){
    chatTicket=chatContext.prepare(id,key,m,prompt);
    args.chat_thread=chatTicket.thread;args.chat_receipts=chatTicket.refs;
  }
  return sendPrepared(now,args,start,file||new TextEncoder().encode(chatTicket?chatTicket.prompt:prompt),m,null,stillSelected,chatTicket);
}
async function sendPrepared(now,args,start,input,model,referenceOpen=null,stillSelected=null,chatTicket=null){
  const id=args.project;
  const binding=["text","load"].includes(args.kind)?registrationKey(model):"";
  function changed(){
    if(!binding)return false;
    const current=uniqueModels().find(row=>registrationKey(row)===binding);
    return catalogBusy||device.catalogStale||!current||current.studio_origin==="unverified"||
      !supports(current,"completion");
  }
  sending=true;controls();
  try{
    const raw=input instanceof Uint8Array?input:new Uint8Array(await input.arrayBuffer());
    requireVisit(start);
    if(stillSelected&&!stillSelected())throw Error("当前选择或登记条件已变化，未登记。请核对后再提交。");
    if(changed())throw Error("原模型、许可或文字能力待核对，未登记。请检查原模型详情。");
    let binary="";
    for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
    args.data=btoa(binary);
    if(chatTicket){
      const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",raw)),b=>b.toString(16).padStart(2,"0")).join("");
      if(!chatEnabled||!stillSelected?.())throw Error("对话选择已变化，未登记。");
      const questionHash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(chatTicket.question))),b=>b.toString(16).padStart(2,"0")).join("");
      if(!chatEnabled||!stillSelected?.())throw Error("对话选择已变化，未登记。");
      chatContext.start(chatTicket,args.request,digest,questionHash);renderChat();
    }
    let finish;
    try{finish=localPending?.begin(id,args.request,"submit")}
    catch(e){if(chatTicket)chatContext.knownFailure(args.request);throw e}
    let task;
    try{
      task=await api("submit",args);
      if(task!==args.request)throw Error("登记回执和原任务编号不符，未请求执行。请核对 "+args.request);
    }catch(e){
      finish?.(e.refused===true);
      if(chatTicket&&(e.refused===true||e.modelNotRegistered||remote&&(remoteTasks.isChatRefusal(e)||remoteTasks.isRefusal(e))))
        chatContext.knownFailure(args.request);
      requireVisit(start);
      if(e.modelNotRegistered){
        const previous=uniqueModels();
        if(previous.includes(model)){
          device={...device,models:device.models.filter(row=>row!==model),catalog_incomplete:true,
            engine:device.engine&&{...device.engine,catalog_incomplete:true}};
          reconcileCatalog(previous);
          if(engineChoice(kind))populate();
          for(const update of queueUpdates)update();
          updateFollowUp?.();
        }
        throw e;
      }
      if((args.kind==="load"&&e.loadPending)||(args.kind==="unload"&&e.unloadPending)){
        await refresh().catch(()=>{});
        throw e;
      }
      if(remote==="personal"&&remoteTasks.isRefusal(e)){
        reconcileCatalog([]);
        if(engineChoice(kind))populate();
        for(const update of queueUpdates)update();
        throw e;
      }
      if(finish&&!e.refused){
        if(referenceOpen?.())closeReference();
        draw();
        await refresh().catch(()=>{});
        throw Error("登记回执未确认，请核对原任务 "+args.request.slice(0,12)+"。未请求执行。");
      }
      throw e;
    }
    requireVisit(start);
    if(referenceOpen){
      if(referenceOpen())closeReference();
      else now=false;
    }
    const edited=now&&stillSelected&&!stillSelected();
    const held=now&&(edited||changed());
    if(held||now&&laneBlock(args.kind))now=false;
    if(now){
      finish?.(true);
      try{await run(task,id)}
      catch(e){
        const queued=state.tasks.find(t=>t.id===task);
        if(queueNotice(queued))throw Error(queueNotice(queued));
        if(queued?.state==="queued")
          throw Error(e.message+"。任务已排队，请核对原任务状态，无需重新提交。");
        throw e;
      }
    }
    else{
      try{
        await refresh();
        if(finish&&!localPending.match(state.tasks,id,task))throw Error("登记结果未确认，请刷新原任务。");
        if(referenceOpen){
          const original=answerLinks(state.tasks,id).parents.get(state.tasks.find(t=>t.id===task));
          if(!original||original.id!==args.answer_reference.task||original.hash!==args.answer_reference.hash)
            throw Error("追问已登记，未能核对原回答。请刷新任务列表，勿重复提交。");
        }
        finish?.(true);
      }
      catch(e){finish?.(false);if(finish)draw();throw e}
      const queued=state.tasks.find(t=>t.id===task);
      if(held){
        const reason=edited?"选择、草稿或登记条件已变化。":"";
        tell(queueNotice(queued)||"已登记 "+task.slice(0,12)+"，未请求执行。"+reason+"请核对原模型详情和任务状态，勿重复提交。");
        return;
      }
      if(referenceOpen){
        if(pid!==id)return;
        tell(queueNotice(queued)||"追问已登记 · "+task.slice(0,12)+" · "+names[queued.state]+"。可在原回答下展开「直接追问」定位。");
      }else tell(queueNotice(queued)||"已登记，请在任务列表核对状态。");
    }
  }finally{sending=false;controls();if(catalogDue)updateModelMenu()}
}
bind($("queue"),()=>submit(false));bind($("submit"),()=>submit(true));
refresh().then(()=>state.mini_demo?undefined:scan(false,false)).catch(problem);

if(remote){
  // Remote imports must select an already admitted asset, never the server desktop picker.
  document.querySelector('[data-kind="import"]').hidden=true;
  bind($("remoteLogout"),async()=>{await api("remoteLogout");location.assign("/")});
}

function firstHandoff(status){
  const form=el("section","","handoffPanel");
  form.id="firstHandoff";
  const [hostRow,host]=remoteInput("受保护的 HTTPS 地址");
  const [teamRow,team]=remoteInput("Access 团队名或团队网址");
  const [audRow,aud]=remoteInput("Access 应用 AUD（64 位）");
  const [emailRow,email]=remoteInput("测试身份邮箱（固定公钥网关留空）","","email");
  const [passRow,pass]=remoteInput("独立测试密码（16 至 256 字符）","","password");
  const [hoursRow,hours]=remoteInput("有效小时数（最多 168）","8","number");
  pass.autocomplete="new-password";
  hours.min=1;hours.max=168;
  const consent=el("input");consent.type="checkbox";
  const consentRow=el("label","我已配置专用 HTTPS、外层认证与指定测试身份，并核对了源站。");
  consentRow.prepend(consent);
  function domain(raw){
    const m=/^(?:https:\/\/)?([a-z0-9.-]+)\/?$/i.exec(raw.trim());
    if(!m)throw Error("请输入域名或 HTTPS 根地址，不要包含账号、端口、参数或路径。");
    return m[1].toLowerCase();
  }
  const start=button("创建测试账号并启用入口",async()=>{
    const hostname=domain(host.value),slug=domain(team.value).replace(/\.cloudflareaccess\.com$/,"");
    if(!hostname.includes(".")||!/^[a-z0-9][a-z0-9-]{0,62}$/.test(slug))throw Error("请核对域名和团队名。");
    if(!/^[a-f0-9]{64}$/i.test(aud.value.trim()))throw Error("请核对 Access 应用 AUD。");
    const pinned=slug==="cognitive-local-gateway";
    if(!pinned&&(!email.value.trim()||!email.validity.valid))throw Error("请输入有效的独立测试邮箱。");
    if(!hours.value||!hours.validity.valid)throw Error("有效时间为 1 至 168 个整小时。");
    if(!consent.checked)throw Error("请先核对 HTTPS 和 Access 配置。");
    await api("remoteOwner",{operation:"firstTest",host:hostname,team:slug,audience:aud.value.trim().toLowerCase(),
      identity:pinned?"service:domainless-handoff":"email:"+email.value.trim(),hours:Number(hours.value),password:pass.value,protected_transport:true});
    pass.value="";
    await remoteSettings();
  },"primary");
  start.disabled=!status.auth_ready;
  form.append(el("h2","首次接手设置"),el("p","创建限时测试账号 handoff。默认不授权模型、自动恢复或共享引擎释放。已有配置请使用下方管理项。"),
    el("p","Tunnel 目标 http://127.0.0.1:"+status.port+"。请先配置外部身份策略，启用后在下方连接专用 Tunnel。"),
    hostRow,teamRow,audRow,emailRow,passRow,hoursRow,consentRow,start);
  return form;
}
function handoffPanel(status){
  const box=el("section","","handoffPanel"), now=Date.now()/1000;
  box.id="handoff";
  const active=status.accounts.some(a=>a.role==="test" && a.enabled && a.expires>now);
  const sessions=status.sessions.filter(s=>s.role==="test" && s.expires>now);
  const checks=el("ol"), controls=el("div","","assetRow");
  const checked=sessions.filter(s=>s.checked_at).sort((a,b)=>b.checked_at-a.checked_at);
  const add=(ok,msg)=>checks.append(el("li",msg,ok?"ok":"wait"));
  box.append(el("h2","远程接手 · 测试工作区"),checks);
  add(status.auth_ready,status.auth_ready?"认证组件已就绪":"先运行 start-remote-prerequisites.cmd，完成后重新启动本机程序。");
  add(active,active?"测试账号有效":"在下方创建测试账号，使用独立的 Access 身份。");
  add(status.listening,status.listening?"本机认证入口已开启":status.listener_error?"入口恢复失败，请核实依赖和端口后重新启用。":"确认 HTTPS 保护后启用独立远程入口。");
  const t=status.tunnel;
  add(t.edge_connected,t.edge_connected?"连接器已连接边缘":t.error?"连接器启动失败，请核实程序摘要和配置。":
    t.process_running?"连接器启动中，稍后刷新。":"本机连接器未运行。若另有专用连接器，请从外网检查。");
  add(checked.length>0,checked.length?`有效测试会话中 ${checked.length} / ${sessions.length} 已完成应用验收，请核对回执编号。`:
    sessions.length?"测试账号已登录，尚未在当前会话完成验收。":"等待测试账号登录并验收。");
  if(status.listening){
    const hints={
      host:"入口域名不符或已过期，核对隧道转发的 Host 和入口有效期。",
      missing:"未收到唯一的 Access 身份凭证，核对该域名和路径的 Access 保护。",
      identity:"Access 身份校验失败，核对团队域名、AUD、系统时间和公钥网络连接。",
      "identity-signature":"网关签名与本机固定公钥不匹配；不要删除或自动替换公钥。",
      "identity-audience":"网关签名的 AUD 与本机配置不匹配。",
      "identity-issuer":"网关签名的签发方与本机配置不匹配。",
      "identity-expired":"网关签名已过期；核对本机 UTC 时间和转发延迟。",
      "identity-future":"网关签发时间比本机时间超前超过 5 秒；核对本机 UTC 时间。",
      "identity-format":"网关身份凭证格式或有效期无效。",
      entry:"已通过 Access 到达接手页，等待测试登录或恢复会话。",
      account:"测试登录未通过，核对身份绑定、账号有效期和密码。多次失败请稍候。",
      login:"已通过测试登录，请以当前有效会话和回执为准。"
    };
    const c=status.last_contact;
    box.append(el("p",c?"最近入口事件 · "+new Date(c.stamp*1000).toLocaleTimeString()+" · "+hints[c.stage]:
      "暂无入口事件。若已访问接手地址，请核对 Access 策略、隧道路由和本机端口 "+status.port+"。"));
  }
  for(const s of checked)box.append(el("small",`回执 ${s.receipt} · ${s.name} · ${new Date(s.checked_at*1000).toLocaleString()}`));
  if(status.listening && active){
    const address=el("input");address.readOnly=true;address.value="https://"+status.host+"/handoff";
    address.setAttribute("aria-label","测试接手地址");
    const copied=el("span");copied.setAttribute("role","status");
    controls.append(address,button("复制接手地址",async()=>{
      try{await navigator.clipboard.writeText(address.value);copied.textContent="已复制，仅包含网址。"}
      catch{address.select();copied.textContent="已选中地址，请复制。"}
    },"primary"),copied);
    box.append(el("p","仅分享下方地址。本人在接收方浏览器完成 Access 和测试账号登录，再交还浏览器。接手方进入控制台运行自动验收。"));
  }
  const actions=el("div","","assetRow");
  actions.append(button("刷新接手状态",remoteSettings));
  if(active||sessions.length)actions.append(button("暂停全部测试访问",async()=>{
    if(!confirm("禁用所有测试账号并撤销测试会话。保留测试数据和私人访问。在途操作可能完成。再次接手需要本机重设测试账号。"))return;
    await api("remoteOwner",{operation:"pauseTest"});await remoteSettings();
  },"destroy"));
  box.append(controls,actions,el("small","回执仅说明本次会话的应用操作结果。请在独立外网环境验收实际线路。"));
  return box;
}
function remoteInput(label,value="",type="text"){
  const row=el("label",label),input=el("input");input.type=type;input.value=value;
  row.append(input);return [row,input];
}
// Always use the original local owner session. Never resubmit network settings.
async function personalModels(inline=false){
  if(remote||!state.remote_configurable)return;
  menu(false);
  const host=inline?$("modelCatalog"):null;
  const marker=host?el("p","正在读取模型和下载队列…"):null;
  if(host){host.hidden=false;host.replaceChildren(marker)}
  const pendingRecord=r=>r.other_pending||r.installation!==null&&
    !["verified","closed_unapproved","incomplete"].includes(r.installation);
  const list=async()=>{
    const records=await api("remoteOwner",{operation:"personalModelStatus"});
    if(!Array.isArray(records)||new Set(records.map(r=>r.name)).size!==records.length)
      throw Error("许可记录不唯一，请刷新本机目录后重新核对。");
    // A stopped engine or a completed download does not certify the old
    // device reading. Refresh the original task list without submitting it.
    const held=Boolean(state.install_hold);
    const conflict=records.some(r=>r.installation==="incomplete_pending");
    const pending=records.some(pendingRecord);
    if(pending){
      // The owner has already seen the hold. Keep it even if re-reading
      // the task list fails or a snapshot begun before this read arrives.
      state.install_hold ||= conflict?"state_unavailable":"model_install_pending";
      installSeenAt=syncSeq;
    }
    // An edit in another tab can also retire the original grant. Only
    // the scoped task snapshot decides whether the request is still valid.
    for(const t of state.tasks){
      if(!privateQueue(t)||t.run_hold)continue;
      const s=t.spec, r=records.find(row=>row.name===s.name);
      if(r&&grantReads.get(s.name)!==Infinity&&
         (r.current!==s.pin||(r.revision&&r.revision!==s.model_grant)))
        grantReads.set(s.name,syncSeq);
    }
    if(pending!==held||state.tasks.some(needsGrantRead)){
      try{await refreshBlock()}
      catch{draw();tell("安装记录已读，任务或设备状态未确认。请刷新原任务，勿重发。",true)}
    }
    return records;
  };
  let rows;
  try{rows=await list()}catch(e){if(host&&marker.isConnected)marker.textContent="无法读取模型目录，请点上方按钮重新核对。";throw e}
  if(host&&(!marker.isConnected||view!=="models"||modelTab!=="catalog"||locked))return;
  const intro=el("p","可连续选择多个官方模型，后台依次下载、核验并授权。建议空闲显存不是运行保证，下载不等于模型可用；实际执行前仍重新核对。失败时只复核原安装，不会自动重试或调用模型。");
  const note=el("p","");note.setAttribute("role","status");
  // A download or grant refusal describes this attempt. A later read describes
  // the current record, which may have changed in another window.
  const outcome=el("p","");outcome.hidden=true;outcome.setAttribute("role","status");
  const items=el("div","","catalog-grid");
  let saving=false,queueEpoch=0;
  const queueEnabled=rows.length>0&&rows.every(r=>r.queue_supported===true);
  const queueBox=el("div","","download-queue");
  const queueReadStatus=el("p","","queue-read-status");queueReadStatus.hidden=true;queueReadStatus.setAttribute("role","status");
  const livePanel=()=>host?view==="models"&&modelTab==="catalog"&&queueBox.isConnected&&!host.hidden&&!locked:$("panel").open;
  let queueItems=[],queuePaused=false,queueFingerprint="",queueRefreshing=false,currentQueueRecords=rows;
  let queuePresentation="",queueHistory=null,historyExpanded=false;
  const cleanupDisclosures=new Map();
  const queueAction=async(operation,args={})=>{
    const data=await api("remoteOwner",{operation,...args});
    if(!data||!Array.isArray(data.items)||typeof data.paused!=="boolean"||
       data.items.some(i=>!i||typeof i.id!=="string"||!i.id||typeof i.name!=="string"||!i.name||
         !["queued","running","needs_review","complete","failed","cancelled"].includes(i.state))||
       new Set(data.items.map(i=>i.id)).size!==data.items.length)throw Error("下载队列未确认，请刷新核对；不要重复提交。");
    return data;
  };
  const queuePending=name=>queueItems.some(i=>i.name===name&&["queued","running","needs_review"].includes(i.state));
  const queueStatus={
    queued:"排队等待",waiting_lane:"等待本机执行通道",waiting_engine:"引擎未就绪，暂停等待",starting_engine:"启动已安装的本机引擎",waiting_engine_ready:"核对引擎是否就绪",preflight:"核对安装条件",
    downloading:"下载（含本地缓存）",engine_verifying:"引擎核验清单和摘要",
    download_complete:"下载完成，准备核验",manifest_check:"核对官方与兼容清单",model_check:"核对模型能力和摘要",
    recovery_queued:"等待复核原文件",recovering:"复核原文件，不重新下载",
    verifying:"工作台逐项核验文件",authorizing:"核对并登记私人许可",
    verified:"安装核验完成",review:"结果待核对，暂停队列",
    interrupted:"上次运行中断，待核对",interrupted_not_replayed:"中断记录已核对，不自动重发",
    closed_unapproved:"已结束核对，未授权",clean_retry_replaced:"原尝试已保留，新尝试已登记",clean_retry_queued:"已核对清理，等待新的下载",grant_not_current:"原许可已变化",not_started:"安装未开始，核对条件后可重新排队",cancelled:"已取消"
  };
  function renderQueue(data){
    queueItems=data.items;queuePaused=data.paused===true;
    // A poll may update telemetry, but must not close an expanded history,
    // move keyboard focus to a different command, or rebuild unchanged rows.
    const timestamp=Date.now()/1000;
    const identity=JSON.stringify([queuePaused,queueItems,queueItems.map(i=>i.state==="running"&&timestamp-(i.progress?.last_progress||i.updated||timestamp)>30),
      currentQueueRecords.map(r=>[r.name,r.expected,r.installation,r.other_pending,r.cleanup?.id,r.cleanup?.queue_id,r.cleanup?.phase,r.cleanup_engine])]);
    if(identity===queuePresentation)return;
    queuePresentation=identity;
    for(const [key,node] of cleanupDisclosures)if(node?.isConnected)cleanupDisclosures.set(key,Boolean(node.open));
    if(queueHistory?.isConnected)historyExpanded=Boolean(queueHistory.open);
    const active=typeof document!=="undefined"?document.activeElement:null;
    const focusKey=queueBox.contains?.(active)?active?.getAttribute?.("data-queue-focus"):null;
    const focusTargets=new Map(), focusable=(node,key)=>{node.setAttribute("data-queue-focus",key);focusTargets.set(key,node);return node};
    queueBox.replaceChildren(el("h3","下载队列"),queueReadStatus);
    const past=el("details");past.open=historyExpanded;queueHistory=past;
    past.append(focusable(el("summary","已结束的下载记录"),"history"));
    let pastCount=0;
    const recoverable=i=>{
      const original=currentQueueRecords.find(r=>r.name===i.name&&r.expected===i.pin);
      return original&&["unconfirmed","closed_unapproved"].includes(original.installation)&&
        (i.state==="needs_review"||(i.state==="failed"&&i.phase==="closed_unapproved")||(i.state==="queued"&&i.recovery===true));
    };
    if(queuePaused){
      const recovery=queueItems.filter(recoverable);
      const blocked=currentQueueRecords.some(r=>r.other_pending||["unconfirmed","incomplete_pending","incomplete"].includes(r.installation))||
        queueItems.some(i=>i.recovery&&i.state==="queued");
      const waiting=queueItems.filter(i=>i.state==="queued"&&!i.recovery).length;
      const cleaned=recovery.some(i=>currentQueueRecords.some(r=>r.name===i.name&&r.expected===i.pin&&r.cleanup?.phase==="cleaned"));
      queueBox.append(el("p","队列暂停 · "+waiting+" 项等待。"+(cleaned?"原型号清理已核实；可以重新排队，或继续其余下载。":recovery.length?"先在下方原型号上选择复核或清理，核实后继续。":blocked?"原安装仍需核对，请查看下方模型状态；不要重复安装。":"原记录可进行恢复核对。")));
      // Never suggest a resume that the authoritative preflight will reject.
      // Closed-unapproved may explicitly be left unapproved, not silently retried.
      if(!blocked)queueBox.append(focusable(button(recovery.length?"保留未授权，继续其余下载":"核对后恢复队列",async()=>{
        if(saving||!confirm("确认恢复等待中的下载？未授权的原型号保持未授权，不会重新发送中断项目。"))return;
        ++queueEpoch;saving=true;
        try{renderQueue(await queueAction("personalModelQueueResume",{confirmed:true}));}
        catch(e){note.textContent=e.message}
        finally{saving=false}
      }),"resume"));
    }
    if(!queueItems.length)queueBox.append(el("p","尚无排队项目。可以连续添加多个型号，由后台依次处理。"));
    for(const i of queueItems){
      const card=el("article","","modelCard"),p=i.progress||{};
      card.append(el("strong",i.name),el("small",queueStatus[i.phase]||queueStatus[i.state]||"状态待核对"));
      const known=Number.isSafeInteger(p.completed)&&Number.isSafeInteger(p.total)&&p.total>0&&p.completed>=0&&p.completed<=p.total;
      if(i.state==="running"&&known){
        const bar=el("progress");bar.max=p.total;bar.value=p.completed;bar.setAttribute("aria-label",i.name+" · "+(queueStatus[i.phase]||"进度"));
        const bytes=n=>n>=1e9?(n/1e9).toFixed(2)+" GB":(n/1e6).toFixed(1)+" MB";
        let info=bytes(p.completed)+" / "+bytes(p.total)+" · "+(100*p.completed/p.total).toFixed(1)+"%";
        if(i.phase==="downloading"&&Number.isFinite(p.observed_bytes_per_second)&&p.observed_bytes_per_second>=0)info+=" · 观测进度 "+bytes(p.observed_bytes_per_second)+"/s";
        if(Number.isFinite(p.last_progress))info+=" · 最近进度 "+new Date(p.last_progress*1000).toLocaleTimeString();
        card.append(bar,el("small",info));
        const lastObserved=p.last_progress||i.updated;
        if(lastObserved&&Date.now()/1000-lastObserved>30)card.append(el("small","超过 30 秒未观察到字节进展，不代表下载失败。"));
      }else if(i.state==="running"){
        card.append(el("small","当前阶段未报告字节数；不会估算百分比。"));
        if(i.updated)card.append(el("small","最近状态更新 "+new Date(i.updated*1000).toLocaleTimeString()));
      }
      if(i.phase==="waiting_engine"){
        const reasons={missing:"未核实已安装的本机 Ollama。",external:"本机端口由外部引擎占用，工作台不会接管或终止。",unconfirmed:"原安装仍待核对，先确认结束原安装。",start_failed:"已安装的引擎启动或响应未确认。",stopping:"本机关闭中，保留原队列。",unknown:"本机引擎或端口状态未核实。"};
        card.append(el("small",(reasons[p.reason]||reasons.unknown)+" 尚未请求下载；核对后再恢复队列。"));
      }
      if(i.state==="needs_review"&&p.last_phase)card.append(el("small","暂停于："+(queueStatus[p.last_phase]||"结果核对")));
      const record=currentQueueRecords.find(r=>r.name===i.name&&r.expected===i.pin);
      if(record?.cleanup?.phase==="requesting"&&record.cleanup.queue_id===i.id){
        card.append(el("small",record.cleanup_engine==="stopped"?"原引擎已停止。仅核对这次删除，不会重复删除。":"删除结果待核对。先从设备控制确认无在途操作并停止原引擎。"));
        if(record.cleanup_engine==="stopped")card.append(focusable(button("核对删除结果",async()=>{
          if(saving||!confirm("确认原引擎已经停止？只核对原删除和目标文件，不再次删除或下载。"))return;
          ++queueEpoch;saving=true;note.textContent="正在核对原删除结果…";
          try{await api("remoteOwner",{operation:"personalModelDiscardCheck",id:record.cleanup.id,name:i.name,pin:i.pin,confirmed:true});note.textContent="原清理核对已结束，请查看目标状态。"}
          catch(e){note.textContent=e.message}
          finally{try{const fresh=await list();drawModels(fresh);renderQueue({items:queueItems,paused:queuePaused})}catch{}saving=false}
        },"primary"),"check-discard:"+i.id));
      }
      if(queuePaused&&recoverable(i)&&!["cleaned","named_removed_residue"].includes(record?.cleanup?.phase)){
        card.append(focusable(button("复核原文件并继续队列",async()=>{
          if(saving||!confirm("只复核原工作台安装的 "+i.name+" 及官方摘要、全部文件和许可。不重新下载此模型。核验成功才继续已排队的其他模型。"))return;
          ++queueEpoch;saving=true;
          try{renderQueue(await queueAction("personalModelQueueRecover",{id:i.id,name:i.name,pin:i.pin,confirmed:true}));}
          catch(e){note.textContent=e.message}
          finally{saving=false}
        },"primary"),"recover:"+i.id));
      }
      if(queuePaused&&recoverable(i)&&record?.installation==="closed_unapproved"){
        const alternatives=el("details","","cleanup-options");
        const needsCleanup=!["cleaned","named_removed_residue"].includes(record.cleanup?.phase);
        const prior=cleanupDisclosures.get(i.id);alternatives.open=typeof prior==="boolean"?prior:!needsCleanup;
        cleanupDisclosures.set(i.id,alternatives);alternatives.append(focusable(el("summary","需要清理或从头下载？"),"cleanup-options:"+i.id));
        if(needsCleanup)alternatives.append(focusable(button("删除已结束的原型号",async()=>{
          if(saving||!confirm("永久删除原失败型号 "+i.name+"？仅使用本机受管 Ollama 的官方命名删除，保留其他模型引用的数据。可能启动已安装引擎；不自动重新下载或获得许可。若结果不明，将暂停更新并要求核对。"))return;
          ++queueEpoch;saving=true;note.textContent="正在核对原型号并请求官方删除，勿重复操作。";
          try{await api("remoteOwner",{operation:"personalModelDiscardNamed",id:i.id,name:i.name,pin:i.pin,confirmed:true});note.textContent="已核对原删除回执；请查看该型号的清理状态。"}
          catch(e){note.textContent=e.message}
          finally{try{const fresh=await list();drawModels(fresh);renderQueue({items:queueItems,paused:queuePaused})}catch{}saving=false}
        }),"discard:"+i.id));
        if(record.cleanup?.phase!=="cleaned")alternatives.append(focusable(button("清理空库中的失败残留",async()=>{
          if(saving||!confirm("永久删除此次失败型号 "+i.name+" 的固定摘要残留？仅当本机引擎已停止、没有其他命名模型和许可时执行；不删除其他文件，不自动下载。"))return;
          ++queueEpoch;saving=true;note.textContent="正在核对空库和固定残留，勿重复提交。";
          try{await api("remoteOwner",{operation:"personalModelDiscardEmptyOrphans",id:i.id,name:i.name,pin:i.pin,confirmed:true});note.textContent="已核对清理回执，请查看原型号状态。"}
          catch(e){note.textContent=e.message}
          finally{try{const fresh=await list();drawModels(fresh);renderQueue({items:queueItems,paused:queuePaused})}catch{}saving=false}
        }),"discard-orphans:"+i.id));
        alternatives.append(focusable(button("确认清理后重新排队",async()=>{
          if(saving||!confirm("仅核对原安装已结束、引擎停止或受管空闲、目标文件无残留。不会删除任何文件。核验通过才登记一次新的下载并继续队列，原记录保留。确认？"))return;
          ++queueEpoch;saving=true;note.textContent="正在核对清理状态，不会删除文件；验证后才登记新的下载。";
          try{renderQueue(await queueAction("personalModelQueueRetryClean",{id:i.id,name:i.name,pin:i.pin,confirmed:true}));}
          catch(e){note.textContent=e.message}
          finally{saving=false}
        }),"retry-clean:"+i.id));
        card.append(alternatives);
      }
      if(i.state==="queued"&&!i.recovery)card.append(focusable(button("取消排队",async()=>{
        if(saving)return;
        ++queueEpoch;saving=true;
        try{renderQueue(await queueAction("personalModelQueueCancel",{id:i.id}));}
        catch(e){note.textContent=e.message}
        finally{saving=false}
      }),"cancel:"+i.id));
      if(inline&&["failed","cancelled","complete"].includes(i.state)&&!card.querySelector?.("button")){past.append(card);pastCount++}
      else queueBox.append(card);
    }
    if(pastCount)queueBox.append(past);
    const restore=focusKey&&focusTargets.get(focusKey);
    if(restore?.isConnected&&!restore.disabled)restore.focus?.({preventScroll:true});
  }
  async function pollQueue(){
    if(!queueBox.isConnected||!livePanel())return;
    if(queueRefreshing||saving){setTimeout(pollQueue,1500);return}
    queueRefreshing=true;
    const epoch=queueEpoch;
    const current=()=>queueBox.isConnected&&livePanel()&&!saving&&epoch===queueEpoch;
    try{
      const data=await queueAction("personalModelQueueStatus");
      if(!current())return;
      queueReadStatus.hidden=true;queueReadStatus.textContent="";
      const fingerprint=JSON.stringify([data.paused,data.items.map(i=>[i.id,i.state])]);
      const prior=queueFingerprint;
      renderQueue(data);
      // Only re-read full original records on state transitions, not every
      // telemetry poll. A finished job is rechecked against the real ledger.
      if(prior!==fingerprint&&!saving){
        if(data.items.some(i=>i.state==="complete"))await scan().catch(()=>{});
        if(!current())return;
        const records=await list();
        if(!current())return;
        drawModels(records);renderQueue(data);
        queueFingerprint=fingerprint;
      }
    }catch{if(current()){queueReadStatus.hidden=false;queueReadStatus.textContent="暂时无法刷新队列；下方是上次确认的记录，不代表当前状态。不会自动重发。"}}
    finally{
      queueRefreshing=false;
      if(queueBox.isConnected&&livePanel())setTimeout(pollQueue,1500)
    }
  }
  // A failed device refresh keeps the editor's selection and draft. It cannot
  // establish presence or absence for the owner's installation controls.
  const catalog=()=>!device.catalogStale&&Array.isArray(device.models)?device.models:null;
  const canCompose=()=>!remote&&state.remote_configurable===true&&project()?.closed===0&&!state.mini_demo;
  const stamped=r=>typeof r.revision==="string"&&/^[a-f0-9]{32}$/.test(r.revision);
  function installedModel({name,expected,installation,file_hold},matches){
    const m=matches.length===1?matches[0]:null;
    return m&&m.name===name&&m.official_minimum&&m.studio_origin==="verified"&&
      !(installation==="verified"&&(file_hold||m.file_hold))&&
      [expected,"sha256:"+expected].includes(m.digest)?m:null;
  }
  function selectionHold(record,m){
    if(!m||record.installation!=="verified"||record.conflict||record.file_hold||
       record.current!==m.digest||!/^[a-f0-9]{64}$/.test(record.expected)||
       !stamped(record)||
       m.file_hold||m.import_hold)return "请刷新本机目录，核对文件和许可记录。";
    if(!supports(m,"completion"))return Array.isArray(reported.get(m))?
      "该版本未报告文本生成能力，不能选入创作台。":"文本生成能力待核对，请在模型详情中确认。";
    return canCompose()?"":"请先打开未结项的项目，再选择创作台模型。";
  }
  // The button is a request to select, never permission to send or install.
  // A fresh status read follows the engine checks so even a revoke + regrant
  // of the same digest invalidates a choice made on the original card.
  async function pickText(row,record,original){
    if(saving)return;
    const {name}=record, start=visit, id=pid, epoch=revision, before=probeSeq;
    const live=()=>!locked&&visit===start&&livePanel()&&row.isConnected;
    const ready=()=>canCompose()&&pid===id&&revision===epoch&&!localChoice&&!sending&&
      !catalogBusy&&grantReads.get(name)!==Infinity;
    if(!live())return;
    if(!ready())throw Error("当前项目或操作状态有变，请重新打开模型许可。");
    ++queueEpoch;saving=true;
    note.textContent="正在核对原安装、文字能力和许可…";
    try{
      await scan();
      if(!live())return;
      const probe=appliedProbe;
      const current=()=>ready()&&!scanning&&probe>before&&probe===probeSeq&&probe===appliedProbe;
      const matches=()=>(catalog()||[]).filter(m=>m.name.trim().toLowerCase()===name.toLowerCase());
      const model=installedModel(record,matches());
      if(!current()||selectionHold(record,model)||registrationKey(model)!==registrationKey(original))
        throw Error("目录未确认");
      const meta=await api("describe",{kind:"text",name,pin:model.digest});
      if(!live())return;
      const abilities=capabilities(model,meta);
      const fresh=await list();
      if(!live())return;
      const rows=fresh.filter(r=>r.name===name), next=rows[0];
      if(!current()||rows.length!==1||next.revision!==record.revision||next.expected!==record.expected||
         next.current!==record.current||installedModel(next,matches())!==model||selectionHold(next,model)){
        drawModels(fresh);
        note.textContent="模型或许可已有变化，未切换。请核对当前记录后重新选择。";
        return;
      }
      reported.set(model,abilities);
      if(!abilities.includes("completion")){
        drawModels(fresh);
        note.textContent="该版本没有文字生成能力，未切换。";
        return;
      }
      if(!inline)$("panel").close();
      selectCatalogModel(model);
      tell("已选入 "+record.label+"，未发送内容。");
    }catch{
      if(!live())return;
      items.replaceChildren();
      note.textContent="未能核实模型或许可，未切换。请刷新本机目录，无需重复安装。";
    }finally{saving=false}
  }
  function drawModels(records){
    currentQueueRecords=records;
    items.replaceChildren();
    const models=catalog(), selectionNotes=new Map();
    const outside=records.some(r=>r.other_pending);
    if(outside)items.append(el("p","有未列出的历史下载待核对。当前目录无法处理这笔记录，保留现场，暂停下载和更新。"));
    const recorded=records.some(pendingRecord);
    // A prior snapshot can still hold the lane when the owner list has
    // changed. Only a later task snapshot can retire that observation.
    const unresolved=!recorded&&Boolean(state.install_hold);
    const pending=recorded||unresolved;
    if(unresolved)items.append(el("p","任务状态未核实，暂缓下载和重新授权。可刷新核对状态，不会自动重试。"));
    for(const record of records){
      const {name,label,current,conflict,expected,size,installation,revision,recheck,engine_check,file_hold}=record;
      const matches=(models||[]).filter(m=>m.name.trim().toLowerCase()===name.toLowerCase());
      // The visible list omits some raw entries. Only an explicit absence
      // from this same read can offer a new download. Never use it as a grant.
      const check=models&&device.install_checks?.[name];
      // A matching digest under another name rules out a fresh install.
      // It does not prove the origin of the copy or give it a new grant.
      const alias=!matches.length&&models?.some(m=>typeof m.digest==="string"&&
        m.digest.trim().toLowerCase().replace(/^sha256:/,"")===expected);
      const freshInstall=installation===null&&!current&&
        (queueEnabled?!queuePending(name)&&check!=="name"&&check!=="alias":!pending&&check==="absent")&&
        !matches.length&&!alias;
      const held=installation==="verified"&&(file_hold||matches.some(m=>m.file_hold));
      const installed=installedModel(record,matches);
      const pin=current||expected,approve=!current;
      const close=!current&&installation==="unconfirmed";
      const restore=!current&&!pending&&installation==="verified"&&recheck&&stamped(record)&&installed;
      const confirmed=!conflict&&current&&installation==="verified"&&stamped(record)&&installed?.digest===current;
      const row=el("article","","modelCard");
      const caption=record.cleanup?.phase==="requesting"?"删除结果待核对，暂缓下载和更新。":installation==="incomplete_pending"?"安装记录矛盾，保留现场。暂缓下载和更新。":
        installation==="incomplete"?
        "安装记录不完整，暂停使用和下载。"+(current?"已有私人许可，未自动更改。":"未授权，不会接管文件。"):
        conflict?"已登记其他版本，保留原许可":
        installation==="verified"&&!stamped(record)?"许可记录待核对，请刷新本机目录，勿重复安装。":
        held?"原模型文件或受管引擎尚未核实。"+(current?"私人许可保留，可撤销。":"许可已撤销，暂不能重授。")+"请刷新本机目录，勿重复下载。":current?
        (confirmed?"已允许私人使用，目录版本匹配":
          matches.length===1&&matches[0].name===name&&matches[0].digest===current&&matches[0].studio_origin==="existing"?
          "匹配原许可，未确认由工作台安装":"有私人许可，当前未确认该版本"):
        close?"下载中或结果未核实，暂缓更新，请勿重复安装":
        installation==="closed_unapproved"?"核对已结束，未授权，保留文件与记录":
        restore?"许可已撤销，可在本机复核原文件，无需下载":
        installation==="verified"?"许可已撤销，安装凭据或目录尚未核实，不会重新下载":installation!==null?"安装状态未知，暂停操作":
        matches.length||check==="name"?"已有同名模型，不接管或覆盖":
        alias||check==="alias"?"本机目录有同一版本的其他名称，不重复下载或接管":
        queueEnabled&&queuePending(name)?"已登记下载队列，等待后台处理":
        queueEnabled&&freshInstall?"可排队 · "+(size/1e9).toFixed(1)+" GB，执行前再核对本机目录":
        unresolved?"任务状态未核实，暂缓下载":
        pending?"另一项安装尚未核实，暂缓下载":
        !models?"请先刷新本机目录":!freshInstall?"目录未完整核实，暂缓下载。请刷新本机目录。":
        "全新安装 · "+(size/1e9).toFixed(1)+" GB";
      row.append(el("strong",label),el("small",name+" · "+caption));
      const cleanup=record.cleanup;
      if(cleanup?.phase==="requesting"){
        row.append(el("small",record.cleanup_engine==="stopped"?"已确认引擎停止，可以仅核对清理结果。":"请先在本机设备控制确认没有推理或安装任务，并停止原受管 Ollama。不会再次发送删除。"));
        if(record.cleanup_engine==="stopped"&&!queueItems.some(i=>i.id===cleanup.queue_id&&i.name===name))row.append(button("核对删除结果",async()=>{
          if(saving||!confirm("确认原引擎已经停止？只读取原删除记录和目标文件状态，不重复删除或下载。"))return;
          ++queueEpoch;saving=true;note.textContent="正在核对原删除结果…";
          try{await api("remoteOwner",{operation:"personalModelDiscardCheck",id:cleanup.id,name,pin:expected,confirmed:true});note.textContent="原清理核对已结束，请查看目标状态。"}
          catch(e){note.textContent=e.message}
          finally{try{const fresh=await list();drawModels(fresh);renderQueue({items:queueItems,paused:queuePaused})}catch{}saving=false}
        },"primary"));
      }else if(cleanup?.phase==="cleaned")row.append(el("small","已核实原命名清单及目标残留不存在。可明确重新排队。"));
      else if(cleanup?.phase==="named_removed_residue")row.append(el("small","原命名清单已消失；目标权重或分片仍存在或未核实。不会强删共享文件或自动重试。"));
      else if(cleanup?.phase==="named_still_present")row.append(el("small","核对时原型号仍存在；不会重复发送删除，所有者可重新明确操作。"));
      else if(cleanup?.phase==="cleanup_unverified")row.append(el("small","引擎已停止，已结束本次清理核对；剩余文件状态仍未确认，不会重复删除或自动下载。"));
      // Catalog advice, not an install check, grant or promise of GPU fit.
      const suggested=record.suggested_free_mib;
      if(Number.isSafeInteger(suggested)&&suggested>0){
        const readings=device.gpu?.devices,free=device.gpu?.status==="ok"&&readings?.length===1&&!device.catalogStale?readings[0]?.memory_free_mib:null;
        const measured=Number.isSafeInteger(free)&&free>=0;
        const info="建议启动前空闲显存 "+(suggested/1024).toFixed(1)+" GiB"+
          (measured?" · 最近检测 "+(free/1024).toFixed(1)+" GiB · "+(free<suggested?"低于建议值":"达到建议值"):" · 当前显存未核实");
        const fit=el("small",info,"catalog-fit "+(measured?(free<suggested?"fit-low":"fit-advised"):"fit-unknown"));
        row.append(fit);
      }
      if(confirmed){
        const hold=selectionHold(record,installed);
        selectionNotes.set(name,hold||"可在创作台选择此模型。");
        if(hold){row.append(el("small",hold));
          if(inline&&(!project()||project().closed))row.append(button("新建对话项目",()=>$("newProject").click(),"primary"));
        }else row.append(button("选入创作台",()=>pickText(row,record,installed),"primary"));
      }
      if(close){
        const reason={
          busy:"工作台仍有操作在进行，稍后可刷新核对状态。",
          managed:"受管引擎仍在运行。确认下载及推理均已结束后，可从原控制台单独停止 Ollama。请保留控制台。",
          occupied:"本机端口仍被占用，无法确认原引擎已停止。工作台不会接管或停止外部程序。",
          stopped:"引擎已停止，端口未占用。仅在确认下载已结束后选择结束核对。"
        };
        row.append(el("p",Object.hasOwn(reason,engine_check)?reason[engine_check]:"无法确认引擎已停止，保留记录。可稍后刷新核对状态。"));
      }
      if(pin&&!conflict&&(!approve||(close&&engine_check==="stopped")||restore||freshInstall)){
        const terms=record.license_name||"该版本的官方";
        row.append(details("核对模型来源和摘要",{来源:"https://ollama.com/library/"+name,许可:terms,摘要:pin}));
        const op=close?"结束核对并保持未授权":restore?"复核原文件并重新授权":approve?(queueEnabled?"排队下载并允许私人使用":"下载并允许私人使用"):"撤销私人许可";
        const explanation=close?"仅在确认原引擎已停止且下载已结束时继续。这会解除本次安装对更新的暂缓，保留文件与记录，不重发、不授权，也不代表安装成功。":
          restore?"仅在本机核对原清单、文件及文本能力。确认已核对 "+terms+" 许可，允许所有私人账号和现有会话发起新任务。不会下载或恢复旧任务。":
          "适用于所有私人账号及已登录会话。"+(approve?"从 Ollama 官方库下载约 "+(size/1e9).toFixed(1)+" GB，确认已核对 "+terms+" 许可。":"不会删除模型或已有成果。");
        row.append(button(op,async()=>{
          if(saving||!row.isConnected||grantReads.get(name)===Infinity)return;
          if(approve&&!close&&state.install_hold&&!(queueEnabled&&freshInstall)){
            note.textContent="安装状态有变，未下载或重新授权。请刷新本机目录并核对原记录。";
            return;
          }
          if(approve&&!close&&!restore&&!queueEnabled&&(catalogBusy||scanning||catalog()!==models||device.install_checks?.[name]!=="absent")){
            note.textContent="目录状态有变，未下载。请刷新本机目录后重新核对。";
            return;
          }
          if(!confirm(op+" · "+label+"？\n"+explanation))return;
          if(queueEnabled&&freshInstall){
            if(queuePending(name))return;
            ++queueEpoch;saving=true;note.textContent="正在登记排队，不占用下载通道…";
            try{
              renderQueue(await queueAction("personalModelEnqueue",{name,pin,confirmed:true}));
              drawModels(records);
              note.textContent=label+" · 已排队，执行前会重新核对全部安装条件。";
            }catch(e){
              note.textContent="排队结果未确认，请查看队列后核对。"+e.message;
            }finally{saving=false}
            return;
          }
          ++queueEpoch;saving=true;
          outcome.hidden=true;outcome.textContent="";
          note.textContent=close?"正在核对原引擎状态。":restore?"正在逐项读取并核对原安装文件，不会下载。请勿重复提交。":
            approve?"正在核对安装条件、下载和验证文件，请勿重复操作。":"正在撤销许可。";
          let message="",declined=false;
          try{
            const request=close?{operation:"personalModelClose",name,pin,confirmed:true}:
              restore?{operation:"personalModelReapprove",name,pin,revision,confirmed:true}:
              {operation:"personalModel",name,pin,revision,approve};
            // Keep old buttons inert even if the panel is closed mid-write.
            // A read started before the reply (including a lost reply) is stale.
            if(!close)grantReads.set(name,Infinity);
            try{
              if(!close&&state.tasks.some(needsGrantRead))draw();
              await api("remoteOwner",request);
            }
            catch(e){
              declined=approve&&((freshInstall&&e.installNotStarted===true)||
                ((freshInstall||restore)&&e.grantNotIssued===true));
              if(declined){
                outcome.hidden=false;
                outcome.textContent=label+" · "+e.message;
                if(freshInstall){
                  state.install_hold ||= "model_install_pending";
                  installSeenAt=syncSeq;
                  draw();
                }
              }else message=e.message;
            }
            finally{if(!close)grantReads.set(name,syncSeq)}
            const fresh=await list();
            const r=fresh.find(row=>row.name===name);
            const incomplete=!r||r.installation==="verified"&&!stamped(r);
            const verified=!declined&&!incomplete&&(!restore||r.revision!==revision)&&
              (close?r.installation==="closed_unapproved"&&r.current===null:approve?r.installation==="verified"&&
              r.expected===expected&&!r.conflict&&[pin,"sha256:"+pin].includes(r.current):r.current===null);
            // Repaint only after the new catalog has replaced the pre-install
            // snapshot. The receipt remains authoritative if diagnostics fail.
            if(verified&&!close)await scan().catch(()=>{});
            const selection=drawModels(fresh).get(name);
            note.textContent=declined?"已刷新当前安装记录，未自动重试。":
              incomplete?"许可记录未确认，请刷新本机目录，勿重复提交。":
              verified?label+" · "+(close?"核对已结束，未授权。请核对原任务和设备，任务不会自动执行。":
              restore?"已回读新许可，仅适用于新任务。未下载或推理。":
              approve?"已核对安装和许可。尚未推理。":"已核对撤销结果。原模型文件保留。"):(message||"当前记录与预期不符，未自动重试。");
            if(verified&&approve&&!close)note.textContent+=selection??
              "本机目录尚未确认该版本。请刷新本机目录，无需重复下载。";
          }catch{
            if(state.tasks.some(needsGrantRead))draw();
            note.textContent=declined?"当前记录未核实。请刷新本机目录，勿重复提交。":
              "修改结果未确认。请先重新打开私人模型许可核对原记录，勿重复提交。";
            items.replaceChildren();
          }
          finally{saving=false}
        },approve&&!close?"primary":""));
      }
      items.append(row);
    }
    if(pending)items.append(button("刷新核对状态",async()=>{
      if(saving)return;
      ++queueEpoch;saving=true;
      try{
        const fresh=await list();
        drawModels(fresh);
        note.textContent=state.install_hold&&!fresh.some(pendingRecord)?
          "任务状态未核实，暂缓下载和重新授权。":"已刷新安装记录，未重新下载。";
      }
      catch{items.replaceChildren();note.textContent="未能刷新，请重新打开私人模型许可核对原记录。"}
      finally{saving=false}
    }));
    return selectionNotes;
  }
  if(queueEnabled){
    try{renderQueue(await queueAction("personalModelQueueStatus"));}
    catch{queueBox.append(el("p","队列状态未确认，请刷新核对。"))}
  }
  drawModels(rows);
  const refreshButton=button("刷新本机目录",async()=>{
    if(saving)return;
    ++queueEpoch;saving=true;
    try{
      await scan().catch(()=>{});
      drawModels(await list());
      note.textContent=catalog()?"已刷新本机目录和许可记录。":"已刷新许可记录，本机目录未确认。未重新下载。";
    }
    catch{items.replaceChildren();note.textContent="许可记录未确认，请重新打开私人模型许可。"}
    finally{saving=false}
  });
  if(host){
    if(!marker.isConnected||view!=="models"||modelTab!=="catalog"||locked)return;
    refreshButton.classList.add("catalog-refresh");
    host.replaceChildren(intro,note,outcome,...(queueEnabled?[queueBox]:[]),el("h3","可安装与已安装的模型"),items,refreshButton);
  }else modal("私人模型许可",intro,note,outcome,...(queueEnabled?[queueBox]:[]),items,refreshButton);
  if(queueEnabled)pollQueue();
}
bind($("personalModels"),()=>{if(view==="models"&&modelTab==="catalog")return personalModels(true);navigate("models");});
$("reviewChoices").onclick=()=>{
  if(!remote&&state.remote_configurable===true&&canReviewChoices())$("personalModels").click();
};
// Share the owner dialog and its busy guard with the original sidebar entry.
$("managePersonal").onclick=()=>{
  if(!remote&&state.remote_configurable===true&&view==="models"){
    const live=$("modelCatalog").querySelector?.(".catalog-refresh");
    if(live)live.click();else $("personalModels").click();
  }
};
async function remoteSettings(){
  const status=await api("remoteOwner",{operation:"status"});
  const [hostRow,host]=remoteInput("HTTPS 主机名（先在 Tunnel / Access 中配置）",status.host);
  const [hoursRow,hours]=remoteInput("入口有效小时数",String(status.expires>Date.now()/1000?Math.ceil((status.expires-Date.now()/1000)/3600):168),"number");
  const [nameRow,name]=remoteInput("远程账号");
  const [identityRow,identity]=remoteInput("Access 身份（email:邮箱 或 service:客户端 ID）");
  const [passRow,pass]=remoteInput("新密码（至少 16 字符）","","password");
  const [expiryRow,expiry]=remoteInput("账号有效小时数","168","number");
  const role=el("select");role.append(new Option("公司测试（只读写测试范围）","test"),new Option("本人私人访问","personal"));
  const pins=el("textarea");pins.rows=5;pins.value=JSON.stringify(status.models,null,2);pins.setAttribute("aria-label","按角色批准的模型名称与摘要 JSON");
  const picker=el("div");
  const managedNames=new Set(Object.keys(status.managed_models||{}).map(s=>s.toLowerCase()));
  const managedPins=new Set(Object.values(status.managed_models||{}));
  const pickModels=button("从本机模型目录选择",async()=>{
    const d=await api("diagnostics",{legacy:true});picker.replaceChildren();
    for(const m of [...(d.models||[]),...(d.comfy||[]),...(d.images||[]),...(d.loras||[])]){
      if(!m.digest)continue;
      const row=el("div",m.label||m.name,"assetRow");
      const managed=managedNames.has(m.name.trim().split("/").pop().toLowerCase())||
        managedPins.has(m.digest.toLowerCase().replace(/^sha256:/,""));
      if(managed)row.append(el("small","新授权请到本机「私人模型许可」核对，不能在此接管已有文件。"));
      for(const [r,label] of [["personal","本人"],["test","公司测试"]]){
        const check=el("input");check.type="checkbox";check.checked=JSON.parse(pins.value)[r][m.name]===m.digest;
        if(managed&&status.models[r][m.name]!==m.digest)check.disabled=true;
        const wrap=el("label",label);wrap.prepend(check);row.append(wrap);
        check.onchange=()=>{const p=JSON.parse(pins.value);if(check.checked)p[r][m.name]=m.digest;else delete p[r][m.name];pins.value=JSON.stringify(p,null,2)};
      }picker.append(row);
    }
  });
  const resume=el("input");resume.type="checkbox";resume.checked=status.resume;
  const [teamRow,team]=remoteInput("Cloudflare Access 团队名",status.team);
  const [audRow,audience]=remoteInput("Access 应用 AUD",status.audience);
  const resumeRow=el("label","重启后在授权期限内恢复入口");resumeRow.prepend(resume);
  const protectedTransport=el("input");protectedTransport.type="checkbox";
  const selfModels=el("input");selfModels.type="checkbox";selfModels.checked=status.self_models;
  const selfModelsRow=el("label","允许测试账号使用其自行上传并核实的模型。GGUF 须有托管引擎的权重核验回执，仅有目录记录不授予使用权。");selfModelsRow.prepend(selfModels);
  const sharedRelease=el("input");sharedRelease.type="checkbox";sharedRelease.checked=status.shared_release;
  const sharedReleaseRow=el("label","允许公司测试释放共享图片引擎显存（空白测试阶段）");sharedReleaseRow.prepend(sharedRelease);
  const protection=el("label","我已配置 HTTPS、外层身份策略与源站 token 校验（不得裸露本机端口）");protection.prepend(protectedTransport);
  const accountList=el("div");
  for(const a of status.accounts){
    const row=el("div",`${a.name} · ${a.role} · ${a.identity} · ${a.enabled?"启用":"禁用"} · ${new Date(a.expires*1000).toLocaleString()}`,"assetRow");
    for(const [op,label] of [["revoke","撤销会话"],["disable-account","禁用"],["delete","删除账号"]]){
      row.append(button(label,async()=>{await api("remoteOwner",{operation:op,name:a.name});await remoteSettings()}));
    }accountList.append(row);
  }
  const actions=el("div","","assetRow");
  actions.append(button("创建或重置账号",async()=>{await api("remoteOwner",{operation:"account",name:name.value,identity:identity.value,password:pass.value,hours:Number(expiry.value),role:role.value});pass.value="";await remoteSettings()},"primary"));
  const network=el("div","","assetRow");
  network.append(button("启用独立远程入口",async()=>{
    await api("remoteOwner",{operation:"enable",host:host.value,hours:Number(hours.value),
      models:JSON.parse(pins.value),models_revision:status.models_revision,
      protected_transport:protectedTransport.checked,resume:resume.checked,team:team.value,
      audience:audience.value,self_models:selfModels.checked,shared_release:sharedRelease.checked});
    await remoteSettings();
  },"primary"),button("关闭入口并撤销所有会话",async()=>{await api("remoteOwner",{operation:"disable"});await remoteSettings()}));
  const [tokenRow,token]=remoteInput("专用 Cloudflare Tunnel token（仅本机）","","password");
  const [shaRow,sha]=remoteInput("已核实的 cloudflared SHA-256");
  const saved=el("input");saved.type="checkbox";saved.checked=status.tunnel.saved;
  const saveRow=el("label","Windows DPAPI 加密保存并允许重启恢复");saveRow.prepend(saved);
  const tunnelControls=el("div","","assetRow");
  tunnelControls.append(button("检查已安装连接器",async()=>{const c=await api("remoteOwner",{operation:"connectorCheck"});sha.value=c.sha||"";if(!c.sha)throw Error("未找到 cloudflared；请先运行远程依赖安装入口")}),
    button("连接专用 Tunnel",async()=>{await api("remoteOwner",{operation:"connectorStart",token:token.value,sha:sha.value,resume:saved.checked});token.value="";await remoteSettings()},"primary"),
    button("关闭连接器并删除保存的 token",async()=>{await api("remoteOwner",{operation:"connectorStop"});await remoteSettings()}),
    button("刷新连接状态",remoteSettings));
  const retire=button("结束公司测试并清理测试范围",async()=>{
    if(!confirm("撤销全部公司测试账号，删除其独占且已停止的项目，撤回测试 Vault 资料并清理未完成上传；保留个人账号及私人资料。资产和引擎残留需按回执核对。继续？"))return;
    const r=await api("remoteOwner",{operation:"retireTest",confirm:"RETIRE_TEST_SCOPE"});
    modal("测试环境退出回执",details("实际清理及待处理项",r));
  },"destroy");
  const [publicRow,publicKey]=remoteInput("发布签名公钥（64 位十六进制）");
  const autoUpdate=el("input");autoUpdate.type="checkbox";autoUpdate.checked=status.automatic;
  const autoRow=el("label","允许受信签名版本自动试运行、排空任务和切换");autoRow.prepend(autoUpdate);
  const setTrust=button("设置本机版本信任",async()=>{
    if(!confirm("只信任本人控制且已审核的签名密钥。签名发布将运行新版应用代码；不得使用远程测试账号可任意签名的密钥。继续？"))return;
    const r=await api("remoteOwner",{operation:"releaseTrust",public_key:publicKey.value,automatic:autoUpdate.checked});
    modal("已设置发布信任",details("版本状态",r));
  });
  const first=!status.host&&!status.accounts.length&&Object.values(status.models).every(p=>!Object.keys(p).length);
  const connector=[el("h3","公网连接器"),el("p",status.tunnel.edge_connected?"连接器已连接边缘；仍需从外网实际登录验证":status.tunnel.process_running?"连接器启动中":"连接器未运行"),tokenRow,shaRow,saveRow,tunnelControls];
  modal("远程访问设置",handoffPanel(status),...(first?[firstHandoff(status)]:[]),
    el("p",status.listening?`本机认证入口已启用 · Tunnel 目标 127.0.0.1:${status.port} · https://${status.host}`:`远程入口关闭 · Tunnel 目标 127.0.0.1:${status.port}`),
    ...(status.listening?connector:[]),
    el("p","私人和公司测试账号相互独立。公网入口需实际配置 Cloudflare Access / Tunnel；此处不会自动开通外网。模型名称和摘要仅留本机。"),
    el("h3","账号管理"),nameRow,identityRow,passRow,expiryRow,role,actions,accountList,
    el("h3","访问入口"),hostRow,teamRow,audRow,hoursRow,resumeRow,el("label","角色模型许可（名称 → 精确摘要）"),pickModels,picker,pins,selfModelsRow,sharedReleaseRow,protection,network,
    ...(status.listening?[]:connector),
    el("h3","受控版本更新"),el("p",status.trusted?"已设置本机签名信任":"尚未设置签名信任，暂不能接收签名更新。"),publicRow,autoRow,setTrust,retire,details("当前会话",status.sessions),details("最近访问记录",status.audit));
}
bind($("remoteSettings"),remoteSettings);

let lastBinding="", assetReviewToken="", assetOffset=0, assetBin=false, assetSeq=0, assetTimer, assetToken, assetSearch;
const assetBytes=n=>n<1024?n+" B":n<1048576?(n/1024).toFixed(1)+" KiB":
  n<1073741824?(n/1048576).toFixed(1)+" MiB":(n/1073741824).toFixed(2)+" GiB";
const assetLabels={retry:"重新核对剩余文件",deploy:"部署到 ComfyUI",detach:"移除部署",detect:"重新识别",cleanup:"重试清理",files:"选择文件",folder:"扫描目录",import:"批量导入",trash:"移入回收站",
  restore:"校验并恢复",verify:"校验副本",purge:"永久删除"};
async function assetPreview(token,offset=0){
  const page=await api("assetPreview",{token,offset});
  const list=el("div","","assetRow");
  if(offset)list.append(button("上一页",()=>assetPreview(token,offset-40)));
  if(offset+40<page.count)list.append(button("下一页",()=>assetPreview(token,offset+40)));
  modal("待导入清单 · "+(offset+1)+"–"+(offset+page.files.length)+" / "+page.count,
    ...page.files.map(f=>el("p",f.name+" · "+assetBytes(f.size))),list);
}
function importProgress(box,j){
  const phase={hash:"核对原文件",reuse:"校验已有副本",copy:"暂存新副本",sync:"正在写入磁盘",register:"登记资产"}[j.phase];
  if(!phase)return;
  const bar=el("progress");
  bar.setAttribute("aria-label",phase);
  const info=[phase];
  if(j.phase_total){
    bar.max=j.phase_total;bar.value=j.phase_bytes;
    info.push(assetBytes(j.phase_bytes)+" / "+assetBytes(j.phase_total));
    if(j.bytes_per_second){
      const t=j.eta_seconds;
      info.push(assetBytes(j.bytes_per_second)+"/秒","本步骤预计还需 "+(t<60?t+" 秒":Math.floor(t/60)+" 分 "+t%60+" 秒"));
    }
  }
  if(j.wait_seconds)info.push("已连续 "+j.wait_seconds+" 秒没有新的进度");
  box.append(bar,el("small",info.join(" · ")));
}
function assetProgress(j){
  const box=$("assetJob"), busy=j.state==="busy", ready=j.state==="ready";
  assetToken=j.token;
  box.replaceChildren();
  $("assetStop").hidden=!ready&&!(busy&&!j.cancelling&&["import","folder","verify","restore","deploy"].includes(j.action));
  $("assetReview").hidden=!ready||Boolean(remote);
  $("assetFiles").disabled=$("assetFolder").disabled=busy||ready;
  if(!j.state)return;
  if(ready&&j.token!==assetReviewToken){
    assetReviewToken=j.token;
    $("assetSource").value=j.source||"";
    $("assetLicense").value=j.license||"";
  }
  const label={busy:"进行中",ready:"待确认",done:"完成",partial:"部分完成",failed:"失败",
    empty:"未选择可导入文件",cancelled:"已取消，已提交的副本保留",interrupted:"上次中断，请核对已登记项"}[j.state];
  box.append(el("strong",[assetLabels[j.action],label].filter(Boolean).join(" · ")));
  if(j.count)box.append(el("p",j.count+" 个文件 · "+assetBytes(j.total)));
  if(j.cancelling)box.append(el("p","正在取消，等待当前读写结束…"));
  if(j.action==="deploy"&&j.state==="done")box.append(el("p","在创作台的图片页选择已部署的检查点。LoRA 需搭配 SDXL 底模。"));
  if(ready&&j.new_copy_budget<j.total)box.append(el("p","可用空间 "+assetBytes(j.space)+"，安全余量外可用于新副本 "+assetBytes(j.new_copy_budget)+"；内容校验后会复用相同副本。"));
  if(ready)box.append(el("p",j.preview.join("、")+(j.count>10?" 等，仅显示前 10 项":"")));
  if(ready&&j.count>10)box.append(button("查看完整清单",()=>assetPreview(j.token)));
  if(j.action==="import")box.append(el("p","已处理 "+j.done+" / "+j.count+" · 新增 "+j.added+" · 已登记 "+j.duplicates));
  if(j.action==="import"){
    box.append(el("p","实际暂存逻辑量 "+assetBytes(j.staged_bytes||0)+" · 原样复用 "+assetBytes(j.reused_bytes||0)));
  }
  if(busy&&j.current)box.append(el("p",j.current));
  if(busy&&j.action==="import")importProgress(box,j);
  else if(busy&&j.total&&j.action!=="folder"&&j.action!=="files"){
    const bar=el("progress");bar.max=j.total;bar.value=j.bytes;
    box.append(bar,el("small",assetBytes(j.bytes)+" / "+assetBytes(j.total)));
  }
  if(j.skipped||j.failed)box.append(el("p","跳过 "+j.skipped+" · 失败 "+j.failed));
  for(const msg of j.errors||[])box.append(el("div",msg,"error"));
  if(!remote&&j.retry_count){
    box.append(el("p","已登记的文件会保留。未完成的文件会从头校验。原件改动、开始其他资产操作或重启后需重新选择。"),
      button("重新核对未完成的 "+j.retry_count+" 项",()=>assetStart({action:"retry",token:j.token})),
      button("清除重试清单",async()=>{await api("assetCancel",{token:j.token});await assetList()}));
  }
}
async function assetList(poll=false){
  clearTimeout(assetTimer);
  const seq=++assetSeq;
  if(poll){
    const job=await api("assetStatus");
    if(seq!==assetSeq)return;
    if(job.state==="busy"){
      assetProgress(job);scheduleAsset();return;
    }
  }
  const d=await api("assetPage",{trash:assetBin,offset:assetOffset,query:$("assetQuery").value});
  if(seq!==assetSeq)return;
  if(assetOffset&&assetOffset>=d.total){assetOffset=0;return assetList()}
  assetProgress(d.job);
  if(d.job.state==="busy")scheduleAsset();
  if(d.job.state==="done"&&["deploy","detach"].includes(d.job.action)&&lastBinding!==d.job.token){
    lastBinding=d.job.token;
    scan().catch(problem);
  }
  $("assetSize").textContent="去重后 "+assetBytes(d.size)+"（含回收站）";
  $("assetCount").textContent=(assetBin?"回收站":"在库")+" · "+d.total+" 项";
  $("assetTrash").textContent=assetBin?"返回资产库":"回收站";
  const rows=$("assetRows");rows.replaceChildren();
  if(d.cleanup&&d.job.state!=="busy")rows.append(el("p","有未完成的文件清理，空间尚未确认释放。"),button("重试清理",()=>assetStart({action:"cleanup"})));
  if(d.items.length){
    const batch=el("div","","assetRow"), all=el("input");
    all.type="checkbox";all.setAttribute("aria-label","全选本页");
    const checks=()=>[...rows.querySelectorAll("article input")];
    all.onchange=()=>checks().forEach(c=>c.checked=all.checked&&!c.disabled);
    batch.append(all,el("small","本页"));
    for(const action of assetBin?["restore","purge"]:["trash"]){
      batch.append(button("批量"+assetLabels[action],async()=>{
        const ident=checks().filter(c=>c.checked).map(c=>c.value);
        if(!ident.length)throw Error("请先勾选资产");
        if(!confirm(assetLabels[action]+" "+ident.length+" 项？"+(action==="purge"?"将清除最后引用的托管副本，无法撤销。原件、引擎缓存及备份不受影响。":"")))return;
        await assetStart({action,ident,confirm:action==="purge"?ident:""});
      }));
    }
    rows.append(batch);
  }
  const log=$("assetHistory");log.replaceChildren(el("summary","最近操作（本机时间以 UTC 记录）"));
  for(const h of d.history){
    const stateLabel={ready:"扫描完成",done:"完成",partial:"部分完成",failed:"失败",
      empty:"空",busy:"进行中",cancelled:"取消",interrupted:"中断"}[h.state]||h.state;
    const unfinished=["busy","interrupted"].includes(h.state);
    let summary=unfinished?"完成数量待核实":"处理 "+h.done+" / 失败 "+h.failed;
    if(h.action==="import"&&Number.isInteger(h.planned)){
      summary="已确认 "+(h.added+h.duplicates)+" / "+h.planned+" 项 · 新增 "+h.added+
        " · 原有登记 "+h.duplicates+" · 复用副本 "+assetBytes(h.reused_bytes);
      if(!unfinished&&h.failed)summary+=" · 失败 "+h.failed;
      if(h.state==="interrupted")summary+=" · 请先核对资产库，未自动重试";
    }
    log.append(el("p",h.started+" · "+assetLabels[h.action]+" · "+stateLabel+" · "+summary));
  }
  if(!d.total)rows.append(el("p",$("assetQuery").value?"没有匹配项":assetBin?"回收站为空":remote?"尚未登记模型，可上传单个模型文件并校验；分片请逐个登记。":"尚未登记模型，可多选文件或导入整个模型目录。"));
  for(const r of d.items){
    const card=el("article"), head=el("div","","assetRow"), details=el("details");
    const check=el("input");check.type="checkbox";check.value=r.id;check.setAttribute("aria-label",r.name);
    check.disabled=r.remote_writable===false;
    head.append(check,el("strong",r.name),el("span",r.format,"tag"),el("small",assetBytes(r.size)+" · "+r.refs+" 条引用"));
    details.append(el("summary","来源和 SHA-256"),el("p",(r.source||"来源未填")+" · "+(r.license||"许可未核实")+" · "+r.created+" UTC"),el("code",r.sha));
    const actions=el("div","","assetRow");
    for(const action of assetBin?["restore","purge"]:["verify","trash"]){
      if(r.remote_writable===false&&action!=="verify")continue;
      actions.append(button(assetLabels[action],async()=>{
        const args={action,ident:r.id};
        if(action==="purge"){
          if(!confirm("永久删除「"+r.name+"」？最后一条引用移除后将清除托管副本，无法撤销。原件、引擎缓存及备份不受影响。"))return;
          args.confirm=r.id;
        }
        await assetStart(args);
      },action==="purge"?"destroy":""));
    }
    if(!assetBin&&r.format==="SafeTensors"&&r.remote_writable!==false){
      if(r.binding!=null){
        actions.append(el("span",r.binding?"已部署":"部署未完成","tag"));
        if(r.binding&&r.role==="xl")actions.append(button("用于创作",async()=>{
          if(!project()||project().closed)throw Error("请先打开项目");
          await scan();
          const model=device.comfy?.find(m=>m.name==="cos-"+r.id&&m.digest===r.sha);
          if(!model)throw Error("未确认部署。请启动 start-image-local.cmd 或检查引擎副本。");
          navigate("studio","comfy");$("model").value=model.name;choose(model);$("input").focus();
        },"primary"));
        actions.append(button("移除部署",async()=>{
          if(confirm("仅删除该模型的 ComfyUI 部署副本？资产库和原件保留。请先释放驻留模型。"))
            await assetStart({action:"detach",ident:r.id});
        }));
      }else if(["xl","lora"].includes(r.role)){
        actions.append(button("部署到 ComfyUI",async()=>{
          if(confirm("将「"+r.name+"」复制到独立引擎，额外需要 "+assetBytes(r.size)+"。仅部署可信权重，继续？"))
            await assetStart({action:"deploy",ident:r.id});
        },"primary"));
      }else actions.append(button("重新识别",()=>assetStart({action:"detect",ident:r.id})));
    }
    const gguf=!assetBin&&r.format==="GGUF"&&r.note.includes("Ollama");
    const held=gguf&&(r.import_hold||(r.verification&&r.verification.valid!==1));
    if(held){
      const reason=r.import_hold==="unavailable"?"托管副本缺失或文件状态异常":
        r.import_hold==="changed"?"托管副本在本次打开后发生变化":"托管副本未通过校验";
      actions.append(el("span",reason+"。暂停导入，请先核对副本并重新校验。","error"));
    }else if(gguf){
      actions.append(button("用于 Ollama 导入",()=>{
        if(!project()||project().closed)throw Error("请先打开项目");
        navigate("models","import");
        $("managedName").textContent="托管副本 · "+r.name;
        $("managedName").dataset.asset=r.id;
        $("pin").value=/^[a-f0-9]{64}$/.test(r.sha)?r.sha:"";fill({source:r.source,license_note:r.license});
        $("reuse").textContent=ready(fields())?"资产登记 · 请核对许可和用途":"请补全来源和许可";
        $("grant").open=true;$("pin").focus();
      }));
    }
    card.append(head);
    if(!held)card.append(el("p",r.note));
    if(r.missing)card.append(el("p","缺少 "+r.missing+" 个分片","error"));
    if(r.versions>1)card.append(el("small","同名同来源共 "+r.versions+" 个版本（含回收站） · "+r.sha.slice(0,12)));
    if(r.verification)card.append(el("p",(r.verification.valid===1?"上次校验一致":"上次校验未通过")+" · "+r.verification.checked+" UTC"));
    card.append(details,actions);rows.append(card);
  }
  const pages=$("assetPages");pages.replaceChildren();
  if(assetOffset)pages.append(button("上一页",()=>{assetOffset-=40;return assetList()}));
  if(d.total>40)pages.append(el("small",1+assetOffset/40+" / "+Math.ceil(d.total/40)));
  if(assetOffset+40<d.total)pages.append(button("下一页",()=>{assetOffset+=40;return assetList()}));
}
function scheduleAsset(){
  if(view==="models"&&modelTab==="assets")assetTimer=setTimeout(()=>assetList(true).catch(problem),450);
}
async function assetStart(args){
  await api("assetStart",args);
  if(args.action==="import"){
    assetBin=false;assetOffset=0;
    $("assetSource").value=$("assetLicense").value=$("assetQuery").value="";
  }
  await assetList();
}
$("assetFiles").onclick=()=>assetStart({action:"files"}).catch(problem);
$("assetFolder").onclick=()=>assetStart({action:"folder"}).catch(problem);
bind($("assetCommit"),()=>assetStart({action:"import",token:assetToken,source:$("assetSource").value,license:$("assetLicense").value}));
bind($("assetStop"),async()=>{await api("assetCancel",{token:assetToken});await assetList()});
bind($("assetTrash"),()=>{assetBin=!assetBin;assetOffset=0;return assetList()});

const remoteUploadLabels={receiving:"等待续传",importing:"正在校验与登记",done:"已校验并登记",failed:"校验或登记失败",interrupted:"中断，待恢复",cancelled:"已取消"};
function canFinishUpload(row){
  return ["receiving","failed","interrupted"].includes(row.state)&&row.received===row.size;
}
function uploadProvenance(row){
  return Boolean(typeof row.source==="string"&&row.source.trim()&&typeof row.license==="string"&&row.license.trim());
}
function resumableUpload(rows,file,sha,source,license){
  const matches=rows.filter(r=>r.name===file.name&&r.sha===sha&&r.size===file.size&&
    (["receiving","importing"].includes(r.state)||canFinishUpload(r)));
  if(!matches.length)return;
  const exact=matches.filter(r=>uploadProvenance(r)&&r.source===source&&r.license===license);
  if(exact.length>1)throw Error("存在多个相同登记，请先按上传编号核对暂存列表。");
  if(!exact.length)throw Error("暂存记录的来源或许可不符或无法核实。请核对原记录，未续传或新建。");
  return exact[0];
}
function uploadStatus(row){
  return (remoteUploadLabels[row.state]||"状态待核实")+" · "+assetBytes(row.received)+" / "+assetBytes(row.size);
}
async function remotePending(){
  if(!remote)return [];
  clearTimeout(remoteUploadTimer);
  const seq=++remoteUploadSeq,rows=await api("assetUploads");
  if(seq!==remoteUploadSeq)return rows;
  const box=$("remoteAssetPending");box.replaceChildren();
  const pending=rows.filter(r=>!["done","cancelled"].includes(r.state));
  if(!pending.length)box.append(el("p","暂无未完成的上传"));
  for(const r of [...pending,...rows.filter(r=>r.state==="done").slice(0,5)]){
    const line=el("div","","assetRow");
    line.append(el("strong",r.name),el("span",uploadStatus(r)),el("small","上传编号 "+r.id));
    if(r.state!=="done"){
      line.append(el("small","SHA-256 "+r.sha));
      if(uploadProvenance(r))line.append(el("small","来源 "+r.source),el("small","许可 "+r.license));
      else line.append(el("small","原来源或许可待核对，暂缓登记。"));
    }
    if(!remoteUploadBusy){
      if(canFinishUpload(r)&&uploadProvenance(r))line.append(button(r.state==="receiving"?"校验并登记":"重新校验并登记",()=>remoteUploadOperation(async()=>{
        await finishRemoteUpload(r);
      })));
      else if(r.state==="receiving"&&uploadProvenance(r))line.append(el("small","重新选择原文件，核对摘要、来源和许可后点击上传 / 续传。"));
      if(!["importing","done"].includes(r.state))line.append(button("取消暂存",()=>remoteUploadOperation(async()=>{
        if(confirm("取消此上传暂存？已登记模型不受影响。"))await api("assetUploadCancel",{id:r.id});
      })));
    }
    box.append(line);
  }
  if(!remoteUploadBusy&&view==="models"&&modelTab==="assets"&&pending.some(r=>r.state==="importing")){
    remoteUploadTimer=setTimeout(()=>remotePending().then(()=>assetList()).catch(problem),2500);
  }
  return rows;
}
async function remoteUploadOperation(fn){
  if(remoteUploadBusy)throw Error("已有模型上传操作，请先等待当前回执。");
  const start=visit;
  remoteUploadBusy=true;clearTimeout(remoteUploadTimer);
  $("remoteAssetStart").disabled=true;
  $("remoteAssetRefresh").disabled=true;
  try{await fn()}
  catch(e){
    $("remoteAssetStatus").textContent="操作未确认：请刷新暂存列表，按服务器记录继续，不要重复创建上传。";
    throw e;
  }finally{
    remoteUploadBusy=false;$("remoteAssetStart").disabled=false;$("remoteAssetRefresh").disabled=false;
    if(start===visit)try{await remotePending();await assetList()}catch(e){problem(e)}
  }
}
async function finishRemoteUpload(row){
  if(canFinishUpload(row)){
    if(!uploadProvenance(row))throw Error("原来源或许可待核对，未请求登记。");
    const result=await api("assetUploadFinish",{id:row.id});
    const archived=result.state==="done"&&result.source===undefined&&result.license===undefined;
    if(result.id!==row.id||result.sha!==row.sha||result.name!==row.name||result.size!==row.size||
       result.received!==row.size||(!archived&&(result.source!==row.source||result.license!==row.license)))
      throw Error("登记回执不符，请刷新上传记录。");
    row=result;
  }
  $("remoteAssetStatus").textContent=uploadStatus(row)+(row.state==="importing"?"；服务器继续校验，无需保持此页面。":"");
  return row;
}
bind($("remoteAssetRefresh"),async()=>{await remotePending();await assetList()});
bind($("remoteAssetStart"),()=>remoteUploadOperation(async()=>{
  const start=visit;
  const f=$("remoteAssetFile").files[0],sha=$("remoteAssetSha").value.trim().toLowerCase(),
    source=$("remoteAssetSource").value.trim(),license=$("remoteAssetLicense").value.trim();
  if(!f||!(/^[a-f0-9]{64}$/.test(sha))||!source||!license)throw Error("请选择文件并填写可信发布方摘要、来源和许可");
  let row=resumableUpload(await remotePending(),f,sha,source,license);
  const id=row?.id||crypto.randomUUID().replaceAll("-","");
  const checkReceipt=r=>{
    if(r.id!==id||r.name!==f.name||r.sha!==sha||r.size!==f.size||r.source!==source||r.license!==license||
       !Number.isSafeInteger(r.received)||r.received<0||r.received>f.size)
      throw Error("上传登记回执不符，请刷新后核对原记录。");
  };
  if(!row)row=await api("assetUploadStart",{id,name:f.name,sha,size:f.size,source,license});
  else $("remoteAssetStatus").textContent="已恢复原上传记录 · "+uploadStatus(row);
  checkReceipt(row);
  while(row.state==="receiving"&&row.received<f.size){
    const offset=row.received,bytes=new Uint8Array(await f.slice(offset,offset+4*1024*1024).arrayBuffer());
    requireVisit(start);
    let raw="";for(let i=0;i<bytes.length;i+=32768)raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
    row=await api("assetUploadChunk",{id:row.id,offset,data:btoa(raw)});
    checkReceipt(row);
    if(row.received!==offset+bytes.length)throw Error("上传回执偏移不一致，请核对服务器暂存记录。");
    $("remoteAssetStatus").textContent=uploadStatus(row);
  }
  await finishRemoteUpload(row);
}));
$("assetQuery").oninput=()=>{
  clearTimeout(assetSearch);
  clearTimeout(assetTimer);
  ++assetSeq;
  assetOffset=0;
  $("assetRows").replaceChildren();
  $("assetPages").replaceChildren();
  $("assetCount").textContent="正在筛选…";
  assetSearch=setTimeout(()=>assetList().catch(problem),200);
};
