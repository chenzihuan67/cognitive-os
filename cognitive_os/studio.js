"use strict";
const $ = id => document.getElementById(id);
const remote = document.querySelector('meta[name="remote-role"]')?.content;
const key = remote ? document.querySelector('meta[name="remote-csrf"]').content : location.hash.slice(1) || sessionStorage.session;
history.replaceState(null, "", "/");
if (key&&!remote) sessionStorage.session = key;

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
const views={studio:"创作台",tasks:"任务中心",library:"成果库",models:"模型管理"};
const calls={comfy:"生成图片",text:"生成文本",image:"生成图片",report:"计算合计",video:"制作短片",load:"加载",unload:"卸载",import:"导入"};
let state={projects:[],tasks:[],events:[]}, device={}, pid="", view="studio", kind="text";
let limit=30, currentURL, toast, scanning, sending=false, showing="", lastScan="", selected=null;
let revision=0, change=0, syncSeq=0;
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
async function api(action,args={},keepalive=false,signal=undefined) {
  if(remote)return remoteTasks.api(action,args);
  let res;
  try{
    res=await fetch("/api",{method:"POST",keepalive,signal,headers:{"X-Session":key,"Content-Type":"application/json"},body:JSON.stringify({action,args})});
  }catch{
    $("connection").textContent="连接中断";
    throw Error("工作台连接中断，请重新打开启动窗口提供的页面。先核对任务状态，避免重复提交。");
  }
  if(res.status===403)throw Error("会话已失效，请从当前启动窗口重新打开工作台。");
  const data=await res.json();
  if(!res.ok)throw Error(data.error||"请求未完成，请查看任务详情");
  return data;
}
function problem(e){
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
let receiptWatch=null, receiptEpoch=0;
function stopReceipt(){
  receiptEpoch++;
  if(receiptWatch)clearTimeout(receiptWatch.timer);
  receiptWatch=null;
}
window.addEventListener("pagehide",()=>{
  if(receiptWatch)$("panel").close();
  stopReceipt();
});
function receiptNumber(t){
  let size=8;
  const peers=state.tasks.filter(x=>x.local_receipt&&x.project===t.project&&x.id!==t.id);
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
  stopReceipt();
  $("panelTitle").textContent=title;
  $("preview").replaceChildren(...contents);$("decisions").replaceChildren();
  if(!$("panel").open)$("panel").showModal();
  $("preview").scrollTop=0;
}
$("hidePanel").onclick=()=>$("panel").close();
$("panel").onclose=()=>{
  if($("panel").open)return;
  stopReceipt();
  if(currentURL)URL.revokeObjectURL(currentURL);
  currentURL=null;showing="";$("preview").replaceChildren();$("decisions").replaceChildren();
};
function menu(open){
  $("sidebar").classList.toggle("open",open);$("shade").hidden=!open;
  document.querySelector(".workspace").inert=open;
  if(open)$("dismiss").focus();
}
$("menu").onclick=()=>menu(true);
$("dismiss").onclick=$("shade").onclick=()=>{menu(false);$("menu").focus()};
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!$("shade").hidden)menu(false)});
window.matchMedia("(min-width:851px)").onchange=()=>menu(false);

function profilesKey(){return JSON.stringify([pid,kind,selected?.name,selected?.digest])}
function fields(){
  return {source:$("source").value,license_note:$("license").value,minimum:$("minimum").value};
}
function ready(f){return Boolean(f.source.trim()&&f.license_note.trim()&&(kind==="import"||Number(f.minimum)>0))}
function fill(f={}){
  $("source").value=f.source||"";$("license").value=f.license_note||"";$("minimum").value=f.minimum||"";
}
function remember(){
  if(!pid||project()?.closed||$("compose").hidden)return;
  drafts.set(pid+kind,{selected,negative:$("xlNegative").value,lora:$("xlLora").value,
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
  revision++;change++;kind=k;
  $("managedName").textContent="执行时在系统弹窗选择单文件 GGUF";
  $("managedName").dataset.asset="";
  const draft=drafts.get(pid+k);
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
  $("engine").textContent=k==="comfy"?"ComfyUI":k==="image"?"WebUI":"Ollama";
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
}
function choices(){
  const list=(kind==="comfy"?device.comfy:kind==="image"?device.images:device.models)||[];
  return kind==="unload"?list.filter(m=>device.loaded?.[m.name]?.digest===m.digest):list;
}
function populate(preferred=selected){
  const previous=selected;
  const items=needsModel(kind)?choices():[];
  const prior=own().find(t=>["accepted","review"].includes(t.state)&&
    (["comfy","image"].includes(kind)?t.spec.kind===kind:["text","load"].includes(t.spec.kind))&&
    items.some(m=>m.name===t.spec.name&&m.digest===t.spec.pin));
  const keep=items.find(m=>m.name===preferred?.name&&m.digest===preferred?.digest);
  const chosen=keep||(kind==="comfy"&&!preferred&&items.length===1&&items[0])||(!preferred&&prior&&items.find(m=>m.name===prior.spec.name))||
    (!preferred&&kind==="text"&&items.length===1&&items[0].official_source&&items[0])||null;
  const select=$("model");
  select.replaceChildren(new Option(items.length?"选择模型":"暂无可选模型",""),
    ...items.map(m=>new Option((m.label||m.name)+(m.bytes?"  ·  "+memory(m.bytes/1048576):""),m.name)));
  select.value=chosen?.name||"";
  choose(chosen,Boolean(keep&&previous));
}
function updateLora(){
  const addon=device.loras?.find(a=>a.name===$("xlLora").value);
  $("xlStrength").disabled=!addon;
  $("xlLicense").textContent=addon?
    "LoRA 来源 "+(addon.source||"未登记")+" · "+(addon.license||"许可未核对")+" · 请一并核对授权":"";
}
$("xlLora").onchange=()=>{change++;updateLora()};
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
    const recent=m&&own().find(t=>["review","accepted"].includes(t.state)&&!t.revoked&&
      t.spec.name===m.name&&t.spec.pin===m.digest&&
      (["comfy","image"].includes(k)?t.spec.kind===k:["text","load"].includes(t.spec.kind)));
    const preset=xl?{source:m.source,license_note:m.license,minimum:12288}:k==="comfy"&&m?{source:m.source,license_note:"Apache-2.0 · 个人本机试用",minimum:16384}:m?.official_source&&m?.official_license?{source:m.official_source,license_note:m.official_license,minimum:4096}:null;
    const info=edited||recent?.spec||preset||{};
    fill(info);$("grant").open=!ready(fields())||k==="import"||Boolean(preset&&!edited&&!recent);
    $("reuse").textContent=edited?"本次编辑":recent?"沿用本项目登记 · 请核对用途":xl?"资产登记 · 请核对底模及 LoRA 许可":preset?"官方预设 · 请核对许可和用途":"首次使用请填写";
  }
  const live=m&&device.loaded?.[m.name];
  $("loaded").textContent=!m?"":k==="comfy"?"已连接":k==="image"?"当前检查点":live?.digest===m.digest?"已加载":device.loaded?"未加载":"状态未知";
  $("loaded").className="tag "+(m&&(live?.digest===m.digest||k==="image"||k==="comfy")?"green":"");
  controls();
}
function modelCards(){
  const grid=$("inventory");grid.replaceChildren();
  if(!device.models?.length)return;
  grid.append(el("h2","本机模型 · "+device.models.length));
  for(const m of device.models){
    const card=el("div","","modelCard");
    const name=el("strong",m.name);
    const live=device.loaded?.[m.name]?.digest===m.digest;
    const embedding=/embedding/i.test(m.name);
    card.append(name,el("small","文件 "+memory(m.bytes/1048576)+"　·　"+m.digest.slice(0,10)));
    const row=el("div","","row spread");
    row.append(el("span",live?"驻留 "+memory(device.loaded[m.name].bytes/1048576):embedding?"可能为嵌入模型":device.loaded?"未加载":"状态未知","tag "+(live?"green":"")));
    if(!embedding||live)row.append(button(live?"准备卸载":"用于文本",()=>{
      const target=live?"unload":"text";
      navigate(live?"models":"studio",target);
      $("model").value=m.name;choose(m);$("model").focus();
    },"link"));
    card.append(row);grid.append(card);
  }
}
function laneBlock(){
  return state.tasks.find(t=>["running","unknown"].includes(t.state)&&t.spec.lane===(["video","report"].includes(kind)?"cpu":"gpu"));
}
function engineHint(engine){
  if(!engine)return "尚未确认本地语言模型服务。";
  const messages={missing:"配置的本机目录中未发现 Ollama。",stopped:"Ollama 已安装，尚未启动。",exited:"Ollama 上次启动已退出。",starting:"Ollama 正在启动或尚未通过 API 检查，请稍后刷新。",port_busy:"本机端口已占用，暂不能确认 Ollama；不会接管其他进程。",unavailable:"本机服务管理未连接。",ready:"本机托管引擎已连接。",external_ready:"已有本地引擎响应。"};
  let hint=messages[engine.state]||"本机服务状态未确认。";
  if(engine.available===0)hint+=" 尚无可识别的本地模型，可导入已核实的 GGUF。";
  else if(engine.available>0)hint+=` 本地模型 ${engine.available} 个，当前账号已批准 ${engine.approved} 个。`;
  return hint;
}
async function startEngine(){
  try{await api("engineStart")}
  catch(e){await scan().catch(()=>{});throw Error("启动未确认，请查看刷新后的服务状态，勿重复启动。")}
  await scan(true);
  tell(engineHint(device.engine));
}
function controls(){
  const block=laneBlock(), modelRequired=needsModel(kind);
  const missing=modelRequired&&!choices().length;
  const other=["text","load"].includes(kind)&&selected&&Object.keys(device.loaded||{}).some(n=>n!==selected.name);
  let hint="";
  if(missing) hint=!lastScan?"正在检测本机服务…":kind==="comfy"?(device.comfy_note||"请双击 start-image.cmd，启动后刷新设备。"):kind==="image"?"没有可用的图片模型。请检查本机 WebUI 的 API 和当前 safetensors 模型。":
    !device.models?"未连接到本机 Ollama。请启动服务后刷新设备。":kind==="unload"?"没有确认可卸载的驻留模型。":"未发现文本模型。请检查模型目录或导入 GGUF。";
  if(remote&&missing&&lastScan&&["text","load"].includes(kind))
    hint=remote==="personal"&&device.engine?engineHint(device.engine):"当前工作区没有可用的已授权文本模型。请核对本机模型服务、资产登记和模型许可。";
  if(remote==="personal"&&lastScan&&kind==="import"&&device.engine?.available===null)
    hint=engineHint(device.engine);
  if(other)hint="已有其他模型驻留。切换前请先核对并卸载。";
  const gpu=device.gpu?.devices?.[0];
  if(!hint&&selected&&kind!=="unload"&&needsModel(kind)&&Number.isFinite(gpu?.memory_free_mib)&&
      Number($("minimum").value)>gpu.memory_free_mib)
    hint="最近检测可用 "+gpu.memory_free_mib+" MiB，低于选定门槛。可先排队，执行前会复查。";
  $("availability").hidden=!hint;$("availability").textContent=hint;
  if(other)$("availability").append(button("查看驻留模型",()=>navigate("models","unload")));
  if(missing&&lastScan)$("availability").append(button("重新检测",()=>scan(true)));
  if(remote==="personal"&&device.engine?.can_start&&["text","load","import"].includes(kind))
    $("availability").append(button("启动已安装引擎",startEngine));
  if(remote==="personal"&&lastScan&&device.engine&&
      (device.engine.state==="missing"||device.engine.available===0)&&["text","load","import"].includes(kind)){
    const link=el("a","初始化官方模型");link.href="/remote-control";link.target="_blank";link.rel="noreferrer";
    $("availability").append(link);
  }
  if(remote&&missing&&lastScan&&["text","load"].includes(kind)&&view!=="models")
    $("availability").append(button("打开模型资产库",()=>navigate("models")));
  $("inspect").disabled=!selected;
  $("inventory").hidden=!managed(kind);
  if(managed(kind))modelCards();
  const noEncoder=kind==="video"&&device.ffmpeg===false;
  $("fileNotice").hidden=!noEncoder;
  $("fileNotice").textContent=noEncoder?"当前未找到 FFmpeg，需将可信的 FFmpeg 加入 PATH 后重启工作台。":"";
  const blocked=sending||!project()||project().closed||missing||noEncoder;
  $("submit").disabled=Boolean(blocked||block||other||(remote==="personal"&&kind==="import"&&device.engine?.available===null));
  $("queue").disabled=Boolean(blocked);
  const box=$("blocker");box.hidden=!block||$("compose").hidden;
  if(!box.hidden){
    const p=state.projects.find(p=>p.id===block.project);
    box.replaceChildren("「"+p.title+"」的"+labels[block.spec.kind]+(block.state==="unknown"?"尚未确认停止":"正在执行")+"，可先排队。",button("查看任务",()=>switchTo(block.project,"tasks")));
  }
}
$("renderer").onchange=()=>{remember();form($("renderer").value);if(kind==="image")scan(true).catch(problem)};
$("model").onchange=()=>{change++;choose(choices().find(m=>m.name===$("model").value)||null)};
$("grant").oninput=()=>{change++;edits.set(profilesKey(),fields());$("reuse").textContent="本次编辑";controls()};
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
  $("resident").textContent=device.loaded?Object.keys(device.loaded).join("、")||"暂无驻留模型":"驻留状态未知";
  $("resident").title=$("resident").textContent;
}
async function scan(notify=false,fresh=true){
  // An earlier probe may predate a newly started service or a completed job.
  if(fresh&&scanning)await scanning.catch(()=>{});
  if(!scanning){
    scanning=api("diagnostics",{legacy:kind==="image"}).then(data=>{
      device=data;lastScan=new Date().toLocaleTimeString();deviceInfo();
      if(remote==="test")$("freeComfy").hidden=!device.shared_release;
      if(needsModel(kind))populate();
      else controls();
    }).finally(()=>{scanning=null});
  }
  await scanning;
  if(notify)tell("设备已刷新 · "+lastScan);
}
bind($("scan"),()=>scan(true));
function details(label,value){
  const box=el("details");box.append(el("summary",label),el("pre",typeof value==="string"?value:JSON.stringify(value,null,2)));return box;
}
function devices(){
  menu(false);
  const gpu=device.gpu?.devices?.[0],live=Object.entries(device.loaded||{});
  modal("设备与服务",el("h3",gpu?.name||"未确认可用显卡"),
    el("p","可用 "+memory(gpu?.memory_free_mib)+" / "+memory(gpu?.memory_total_mib)+" · 快照 "+(lastScan||"尚未完成")),
    el("h3","Ollama · "+(device.models?device.models.length+(remote?" 个已授权模型":" 个模型"):"未连接")),
    ...(remote==="personal"&&device.engine?[el("p",engineHint(device.engine))]:[]),
    el("p",device.loaded?live.map(([n,m])=>n+"　"+memory(m.bytes/1048576)).join("\n")||"暂无驻留模型":"驻留状态未知"),
    el("h3","图片与短片"),el("p","ComfyUI "+(device.comfy?.length?"已连接":"未就绪")+"　·　旧版 WebUI "+(device.images?.length?"已连接":"未确认")+"　·　FFmpeg "+(device.ffmpeg?"可用":"未检测到")),
    details("原始检测数据",device));
  $("decisions").append(button("刷新设备",async()=>{await scan();if($("panel").open)devices()},"primary"));
  if(remote==="personal"&&device.engine?.can_start)
    $("decisions").append(button("启动已安装引擎",async()=>{await startEngine();if($("panel").open)devices()}));
}
$("topDevice").onclick=$("system").onclick=devices;
bind($("inspect"),async()=>{
  const m=selected, id=revision;
  const meta=await api("describe",{kind,name:m.name,...(m.workflow==="sdxl-v1"?{lora:$("xlLora").value}:{})});
  if(revision!==id||selected?.name!==m.name)return;
  if(m.digest!==meta.digest)throw Error("模型摘要已改变，请刷新设备并重新核对");
  modal(m.label||m.name,el("p","SHA-256　"+meta.digest),el("h3","许可信息"),el("pre",meta.license||"暂无许可信息，请核对发布方。"),details("模型与工作流",meta));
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
window.addEventListener("pagehide",()=>{leaveReview();watchOffer(null);});
window.addEventListener("pageshow",event=>{if(event.persisted)drawReview();});

function navigate(next,k,switching=false){
  miniEpoch++;
  leaveReview();
  menu(false);if(!switching)remember();view=next;limit=30;tell();
  $("heading").textContent=$("breadcrumb").textContent=views[view];
  document.querySelectorAll("[data-view]").forEach(b=>b.setAttribute("aria-current",b.dataset.view===view?"page":"false"));
  $("filter").value="";$("search").value="";
  $("assetPane").hidden=view!=="models";
  if(view==="models"){assetList().catch(problem);if(remote)remotePending().catch(problem);}
  else clearTimeout(remoteUploadTimer);
  $("welcome").hidden=Boolean(project())||view==="models";
  $("cancelCreate").hidden=!project();
  $("compose").hidden=!project()||project().closed||!["studio","models"].includes(view);
  if(!$("compose").hidden)form(k||(view==="models"?"load":"text"));
  else {revision++;change++}
  $("filters").hidden=!["tasks","library"].includes(view);
  $("filter").hidden=view==="library";$("all").hidden=!$("filters").hidden;
  draw();window.scrollTo(0,0);
}
function switchTo(id,next){
  if(receiptWatch)$("panel").close();
  stopReceipt();
  remember();pid=id;revision++;change++;sessionStorage.project=id;
  navigate(next||(project()?.closed?"library":"studio"),undefined,true);
}
function projectList(){
  $("projects").replaceChildren();
  for(const p of state.projects){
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
document.querySelectorAll("[data-kind]").forEach(b=>b.onclick=()=>{
  if(kind!==b.dataset.kind){remember();tell();form(b.dataset.kind)}
});
$("all").onclick=()=>navigate("tasks");
$("newProject").onclick=()=>{
  leaveReview();menu(false);$("welcome").hidden=false;$("cancelCreate").hidden=!project();$("title").focus();
};
$("cancelCreate").onclick=()=>$("welcome").hidden=true;
$("projectForm").onsubmit=async e=>{
  e.preventDefault();if($("create").disabled)return;
  $("create").disabled=true;
  try{
    const id=await api("project",{title:$("title").value});
    await refresh(id);$("title").value="";tell("项目已创建");
  }catch(e){problem(e)}finally{$("create").disabled=false}
};
bind($("close"),async()=>{
  const id=pid;
  if(!confirm("结项「"+project().title+"」将删除本项目的暂存输入与草稿。保留已验收成果和回执，不清理独立备份或引擎缓存。确认结项？"))return;
  leaveReview();
  await api("close",{project:id});
  for(const k of drafts.keys())if(k.startsWith(id))drafts.delete(k);
  for(const k of edits.keys())if(JSON.parse(k)[0]===id)edits.delete(k);
  await refresh();
  if(pid===id){$("input").value="";$("file").value="";$("pin").value="";navigate("library");tell("已结项，已保留成果仍可下载")}
});
async function refresh(go){
  const seq=++syncSeq, data=await api("snapshot");
  if(seq!==syncSeq&&!go)return;
  state=data;
  const port=data.companion_port;
  const links=Boolean(remote)||Number.isInteger(port)&&port>=1&&port<=65535;
  $("companionNav").hidden=!links;
  if(links){
    for(const [id,path] of Object.entries({vaultLink:"/vault",chatLink:"/chat",labLink:"/model-lab",controlLink:"/"})){
      $(id).href=remote ? ({vaultLink:"/remote-vault",chatLink:"/remote-chat",labLink:"/remote-lab",controlLink:"/remote-control"}[id]) : `http://127.0.0.1:${port}${path}`;
    }
  }
  $("remoteSettings").hidden=Boolean(remote)||!data.remote_configurable;
  $("remoteLogout").hidden=!remote;
  $("assetFiles").hidden=$("assetFolder").hidden=Boolean(remote);
  $("remoteAssetUpload").hidden=!remote;
  if(remote==="test")$("freeComfy").hidden=!device.shared_release;
  for(const t of state.tasks)t.spec=JSON.parse(t.spec);
  $("connection").replaceChildren(el("i","","dot on"),remote==="test"?"远程测试已连接":remote?"私人远程已连接":"本机已连接");
  if(go||!project()){
    const prev=sessionStorage.project;
    const latest=state.tasks.find(t=>state.projects.some(p=>p.id===t.project&&!p.closed));
    const target=go||state.projects.find(p=>p.id===prev)?.id||latest?.project||state.projects[0]?.id||"";
    switchTo(target);
  }else{draw()}
}
bind($("refresh"),()=>refresh());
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
async function show(t,download=false){
  const epoch=t.local_receipt&&!download?++receiptEpoch:receiptEpoch;
  let data;
  try{data=await api("result",{ident:t.id,preview:t.state==="review"});}
  catch(error){
    if(!t.local_receipt||download)throw error;
    if(epoch===receiptEpoch&&pid===t.project&&!$("panel").open){
      tell("回执暂不可用，请核对任务状态。");
      refresh().catch(problem);
    }
    return;
  }
  if(pid!==t.project)return;
  if(t.local_receipt&&!download&&!await canShowReceipt(t,epoch))return;
  const bytes=Uint8Array.from(atob(data.data),c=>c.charCodeAt(0)),ext=data.suffix;
  const blob=new Blob([bytes],{type:({png:"image/png",mp4:"video/mp4"})[ext]||"text/plain"});
  if(download){
    const a=el("a");a.href=URL.createObjectURL(blob);a.download=t.id+"."+ext;a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);return;
  }
  const text=["txt","json"].includes(ext)?new TextDecoder().decode(bytes):"";
  let body;
  if(ext==="txt")body=renderText(text);
  else if(t.spec.kind==="report")body=reportTable(text);
  else if(ext==="json")body=el("pre",JSON.stringify(JSON.parse(text),null,2));
  else{
    body=el(ext==="png"?"img":"video");currentURL=URL.createObjectURL(blob);body.src=currentURL;
    body.controls=true;body.alt="图片成果";
  }
  showing=t.id;
  modal(t.local_receipt?"本机复核回执 · "+receiptNumber(t):
    labels[t.spec.kind]+" · "+(t.spec.model?.base?.label||t.spec.name||t.id.slice(0,8)),body);
  watchReceipt(t);
  if(ext==="txt"){
    $("preview").append(details("查看原文",text));
    if(t.state==="accepted")$("decisions").append(button("复制原文",async()=>{
      await navigator.clipboard.writeText(text);$("decisions").firstChild.textContent="已复制";
    }));
  }
  if(t.local_receipt)$("preview").prepend(el("p","这里只显示固定回执。保留回执不会确认本机报告，也不会写入记忆。"));
  $("preview").append(receipt(t));
  if(t.state==="review")$("decisions").append(button("稍后验收",()=>$("panel").close()),button(t.local_receipt?"仅保留回执":"确认验收并保留",()=>decide(t,"accept",t.hash),"primary"));
  else $("decisions").append(button("下载成果",()=>show(t,true),"primary"));
}
async function restore(t){
  if(!confirm("恢复该任务的输入到文本草稿？现有文本草稿将被替换，执行前仍须重新授权。"))return;
  const token=change;
  const [draft]=await Promise.all([api("draft",{ident:t.id,project:pid}),scan()]);
  if(t.project!==pid||token!==change)throw Error("页面已切换，未覆盖当前输入");
  const m=device.models?.find(m=>m.name===t.spec.name&&m.digest===t.spec.pin);
  if(!m)throw Error("原模型未发现或摘要变化，未覆盖草稿");
  navigate("studio","text");$("model").value=m.name;choose(m);
  $("input").value=draft;fill(t.spec);edits.set(profilesKey(),fields());
  $("reuse").textContent="已恢复登记 · 请核对用途";$("grant").open=false;
  updateCounter();$("input").focus();tell("已恢复原问题和模型资料，确认后即可生成。");
}
function revoke(t){
  if(confirm("撤权后丢弃待验成果。已经发出的请求可能仍会继续，确认撤权？"))return decide(t,"revoke");
}
function taskRow(t){
  const box=el("article"),row=el("div","","row"),spec=t.spec;
  box.dataset.task=t.id;
  const mark=el("div","","kind "+spec.kind);mark.append(icon(icons[spec.kind],20));
  const item=el("div","","item");
  item.append(el("strong",labels[spec.kind]+(spec.name?" · "+(spec.model?.base?.label||spec.name):"")),el("small",localTime(t.created)+"　"+(t.local_receipt?receiptNumber(t):t.id.slice(0,8))));
  const buttons=el("div","","row buttons");
  const badge=el("span",names[t.state]+(t.revoked&&["running","unknown"].includes(t.state)?" · 已撤权":""),"tag "+(colors[t.state]||""));
  row.append(mark,item,badge,buttons);box.append(row);
  if(t.state==="queued"&&!running.has(t.id))buttons.append(button("执行",()=>run(t.id,t.project)));
  if(t.local_receipt){
    box.append(el("small",t.state==="review"?
      "本机复核回执 · 请在终端确认报告。若终端已中断，可撤权后重新申请。":
      "本机复核回执 · 任务状态不能证明报告已确认。"));
  }
  if(t.state==="review")buttons.append(button(t.local_receipt?"查看回执":"预览并验收",()=>show(t),"link"));
  if(t.state==="accepted")buttons.append(button("查看",()=>show(t),"link"),button("下载成果",()=>show(t,true)));
  if(spec.kind==="text"&&["abandoned","failed"].includes(t.state)&&!project().closed)
    buttons.append(button("恢复为文本草稿",()=>restore(t),"link"));
  if(t.state==="unknown")buttons.append(button("登记停止依据",()=>{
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
    modal(t.local_receipt?"本机复核回执 · "+receiptNumber(t):labels[spec.kind]+" · "+t.id.slice(0,8),data);
    watchReceipt(t);
  },"icon");
  more.title="任务回执和授权";more.setAttribute("aria-label",more.title);more.append(icon("more"));
  buttons.append(more);return box;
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
function draw(){
  drawMini();
  if(receiptWatch&&!receiptMatches(receiptWatch.task,state.tasks)){
    stopReceipt();$("panel").close();tell("回执状态已变化，已关闭旧详情。");
  }
  if(!project()||project().closed)leaveReview();
  drawReview();
  projectList();controls();
  $("projectName").textContent=project()?.title||"未选择项目";
  $("close").hidden=!project()||project().closed;
  $("compose").hidden=!project()||project().closed||!["studio","models"].includes(view);
  $("version").textContent=state.build?"Git · "+state.build:"Studio 02";
  $("taskPanel").hidden=!project();
  $("closedMessage").hidden=!project()?.closed||!["studio","models"].includes(view);
  const list=own(), filter=$("filter").value,term=$("search").value.toLowerCase().trim();
  const pending=list.filter(t=>["unknown","review","running","queued"].includes(t.state)).length;
  $("pending").textContent=pending||"";
  const filtered=list.filter(t=>{
    if(view==="library"&&t.state!=="accepted")return false;
    if(view==="tasks"&&filter){
      const group=({issue:["unknown","failed"],past:["abandoned","cancelled"]})[filter]||[filter];
      if(!group.includes(t.state))return false;
    }
    return (labels[t.spec.kind]+t.id+t.spec.name).toLowerCase().includes(term);
  });
  const compact=$("filters").hidden;
  $("taskTitle").textContent=compact?"最近任务":(view==="library"?"已保留成果":"项目任务")+" · "+filtered.length;
  $("tasks").replaceChildren(...filtered.slice(0,compact?5:limit).map(taskRow));
  if(!filtered.length){
    const empty=el("div",term||filter?"没有匹配的任务":view==="library"?"验收并保留后，成果会在这里出现。":"还没有任务。选择上方工具开始创作。","empty");
    empty.prepend(icon(view==="library"?"folder":"tasks",26));$("tasks").append(empty);
  }
  $("more").hidden=compact||filtered.length<=limit;
  const ids=new Set(list.map(t=>t.id));
  $("history").textContent=state.events.filter(e=>ids.has(e.task)).map(e=>[localTime(e.stamp),e.task.slice(0,8),names[e.action]||e.action,e.note].join("  ")).join("\n")||"暂无记录";
  if(showing&&!list.some(t=>t.id===showing&&["accepted","review"].includes(t.state)))$("panel").close();
}
$("filter").onchange=$("search").oninput=()=>{limit=30;draw()};
$("more").onclick=()=>{limit+=30;draw()};
async function run(id,projectId){
  if(running.has(id))return;
  running.add(id);const scope=revision;
  const tick=()=>refresh().catch(problem);
  const poll=setInterval(tick,2000);
  try{
    tell("正在核对授权与资源，可以继续编辑草稿。");
    const call=api("run",{ident:id});
    setTimeout(()=>{if(running.has(id))tick()},180);
    await call;
  }finally{
    clearInterval(poll);running.delete(id);await refresh();
    scan().catch(problem);
  }
  const t=state.tasks.find(t=>t.id===id);
  tell();
  if(t?.state==="review"&&scope===revision&&projectId===pid&&!$("panel").open)await show(t);
  else if(t?.state==="review")tell("任务已完成，可在原项目验收");
}
async function submit(now){
  if(sending)return;
  const k=kind, file=$("file").files[0],m=selected,id=pid;
  if(!id||project()?.closed)throw Error("请先创建一个开放项目");
  if(needsModel(k)&&!m){$("model").focus();throw Error("请选择要使用的本地模型")}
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
  if(!$("grant").hidden)Object.assign(args,fields(),{minimum:k==="import"?0:Number($("minimum").value)});
  const prompt=$("editor").hidden?"":$("input").value;
  if(now&&["import","unload"].includes(k)&&!confirm(k==="import"?"确认导入到本机 Ollama 模型库？结项不会移除模型。":"确认卸载 "+m.name+"？请先核实其他程序不在使用。"))return;
  sending=true;controls();tell(k==="comfy"&&m.workflow==="sdxl-v1"?"正在核对 SDXL 权重和图片引擎…":k==="comfy"?"正在校验三份模型文件，首次读取约 20.7 GB，请稍候…":"正在登记"+labels[k]+"…");
  try{
    const raw=file?new Uint8Array(await file.arrayBuffer()):new TextEncoder().encode(prompt);
    let binary="";
    for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
    args.data=btoa(binary);
    const task=await api("submit",args);
    if(now){
      try{await run(task,id)}
      catch(e){
        if(state.tasks.find(t=>t.id===task)?.state==="queued")
          throw Error(e.message+"。任务已排队，处理后直接点击该任务的「执行」，无需重新提交。");
        throw e;
      }
    }
    else{await refresh();tell("已排队，点击任务旁的执行按钮即可开始。")}
  }finally{sending=false;controls()}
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
  const pickModels=button("从本机模型目录选择",async()=>{
    const d=await api("diagnostics",{legacy:true});picker.replaceChildren();
    for(const m of [...(d.models||[]),...(d.comfy||[]),...(d.images||[]),...(d.loras||[])]){
      if(!m.digest)continue;
      const row=el("div",m.label||m.name,"assetRow");
      for(const [r,label] of [["personal","本人"],["test","公司测试"]]){
        const check=el("input");check.type="checkbox";check.checked=JSON.parse(pins.value)[r][m.name]===m.digest;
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
  const selfModelsRow=el("label","允许公司测试账号使用其自行上传、校验并实际导入的模型（不开放其他模型）");selfModelsRow.prepend(selfModels);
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
  network.append(button("启用独立远程入口",async()=>{await api("remoteOwner",{operation:"enable",host:host.value,hours:Number(hours.value),models:JSON.parse(pins.value),protected_transport:protectedTransport.checked,resume:resume.checked,team:team.value,audience:audience.value,self_models:selfModels.checked,shared_release:sharedRelease.checked});await remoteSettings()},"primary"),button("关闭入口并撤销所有会话",async()=>{await api("remoteOwner",{operation:"disable"});await remoteSettings()}));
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
  const first=!status.host&&!status.accounts.length;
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
  for(const h of d.history)log.append(el("p",h.started+" · "+assetLabels[h.action]+" · "+({
    ready:"扫描完成",done:"完成",partial:"部分完成",failed:"失败",empty:"空",busy:"进行中",cancelled:"取消",interrupted:"中断"
  }[h.state]||h.state)+" · 处理 "+h.done+" / 失败 "+h.failed));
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
    if(!assetBin&&r.format==="GGUF"&&r.note.includes("Ollama")){
      actions.append(button("用于 Ollama 导入",()=>{
        if(!project()||project().closed)throw Error("请先打开项目");
        navigate("models","import");
        $("managedName").textContent="托管副本 · "+r.name;
        $("managedName").dataset.asset=r.id;
        $("pin").value=/^[a-f0-9]{64}$/.test(r.sha)?r.sha:"";fill({source:r.source,license_note:r.license});
        $("grant").open=true;$("pin").focus();
      }));
    }
    card.append(head,el("p",r.note));
    if(r.missing)card.append(el("p","缺少 "+r.missing+" 个分片","error"));
    if(r.versions>1)card.append(el("small","同名同来源共 "+r.versions+" 个版本（含回收站） · "+r.sha.slice(0,12)));
    if(r.verification)card.append(el("p",(r.verification.valid?"上次校验一致":"上次校验失败")+" · "+r.verification.checked+" UTC"));
    card.append(details,actions);rows.append(card);
  }
  const pages=$("assetPages");pages.replaceChildren();
  if(assetOffset)pages.append(button("上一页",()=>{assetOffset-=40;return assetList()}));
  if(d.total>40)pages.append(el("small",1+assetOffset/40+" / "+Math.ceil(d.total/40)));
  if(assetOffset+40<d.total)pages.append(button("下一页",()=>{assetOffset+=40;return assetList()}));
}
function scheduleAsset(){
  if(view==="models")assetTimer=setTimeout(()=>assetList(true).catch(problem),450);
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
function resumableUpload(rows,file,sha){
  const matches=rows.filter(r=>r.name===file.name&&r.sha===sha&&r.size===file.size&&
    (["receiving","importing"].includes(r.state)||canFinishUpload(r)));
  if(matches.length>1)throw Error("存在多个同名同摘要暂存记录，请先核对上传列表。");
  return matches[0];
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
    line.append(el("strong",r.name),el("span",uploadStatus(r)));
    if(!remoteUploadBusy){
      if(canFinishUpload(r))line.append(button(r.state==="receiving"?"校验并登记":"重新校验并登记",()=>remoteUploadOperation(async()=>{
        await finishRemoteUpload(r);
      })));
      else if(r.state==="receiving")line.append(el("small","重新选择原文件、填写相同摘要，点击上传 / 续传；沿用原记录来源和许可。"));
      if(!["importing","done"].includes(r.state))line.append(button("取消暂存",()=>remoteUploadOperation(async()=>{
        if(confirm("取消此上传暂存？已登记模型不受影响。"))await api("assetUploadCancel",{id:r.id});
      })));
    }
    box.append(line);
  }
  if(!remoteUploadBusy&&view==="models"&&pending.some(r=>r.state==="importing")){
    remoteUploadTimer=setTimeout(()=>remotePending().then(()=>assetList()).catch(problem),2500);
  }
  return rows;
}
async function remoteUploadOperation(fn){
  if(remoteUploadBusy)throw Error("已有模型上传操作，请先等待当前回执。");
  remoteUploadBusy=true;clearTimeout(remoteUploadTimer);
  $("remoteAssetStart").disabled=true;
  $("remoteAssetRefresh").disabled=true;
  try{await fn()}
  catch(e){
    $("remoteAssetStatus").textContent="操作未确认：请刷新暂存列表，按服务器记录继续，不要重复创建上传。";
    throw e;
  }finally{
    remoteUploadBusy=false;$("remoteAssetStart").disabled=false;$("remoteAssetRefresh").disabled=false;
    try{await remotePending();await assetList()}catch(e){problem(e)}
  }
}
async function finishRemoteUpload(row){
  if(canFinishUpload(row))row=await api("assetUploadFinish",{id:row.id});
  $("remoteAssetStatus").textContent=uploadStatus(row)+(row.state==="importing"?"；服务器继续校验，无需保持此页面。":"");
  return row;
}
bind($("remoteAssetRefresh"),async()=>{await remotePending();await assetList()});
bind($("remoteAssetStart"),()=>remoteUploadOperation(async()=>{
  const f=$("remoteAssetFile").files[0],sha=$("remoteAssetSha").value.trim().toLowerCase(),
    source=$("remoteAssetSource").value.trim(),license=$("remoteAssetLicense").value.trim();
  if(!f||!(/^[a-f0-9]{64}$/.test(sha))||!source||!license)throw Error("请选择文件并填写可信发布方摘要、来源和许可");
  let row=resumableUpload(await remotePending(),f,sha);
  if(!row)row=await api("assetUploadStart",{id:crypto.randomUUID().replaceAll("-",""),name:f.name,sha,size:f.size,source,license});
  else $("remoteAssetStatus").textContent="已恢复原上传记录 · "+uploadStatus(row);
  while(row.state==="receiving"&&row.received<f.size){
    const offset=row.received,bytes=new Uint8Array(await f.slice(offset,offset+4*1024*1024).arrayBuffer());
    let raw="";for(let i=0;i<bytes.length;i+=32768)raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
    row=await api("assetUploadChunk",{id:row.id,offset,data:btoa(raw)});
    if(row.received!==offset+bytes.length)throw Error("上传回执偏移不一致，请核对服务器暂存记录。");
    $("remoteAssetStatus").textContent=uploadStatus(row);
  }
  await finishRemoteUpload(row);
}));
$("assetQuery").oninput=()=>{
  clearTimeout(assetSearch);
  assetSearch=setTimeout(()=>{assetOffset=0;assetList().catch(problem)},200);
};
