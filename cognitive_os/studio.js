"use strict";
const $=id=>document.getElementById(id), key=location.hash.slice(1)||sessionStorage.session;
history.replaceState(null,"","/");
if(key)sessionStorage.session=key;
let state, device={}, url, serial=0;
const tell=text=>$("status").textContent=text;
async function api(action,args={}) {
  const res=await fetch("/api",{method:"POST",headers:{"X-Session":key,"Content-Type":"application/json"},
    body:JSON.stringify({action,args})});
  const value=await res.json();
  if(!res.ok)throw Error(value.error||"会话无效，请使用启动窗口的链接");
  return value;
}
function bind(button,fn){
  button.onclick=async()=>{
    button.disabled=true;
    try{await fn()}catch(e){tell("未完成 · "+e.message)}
    finally{button.disabled=false}
  }
}
function reset(){
  if(url)URL.revokeObjectURL(url);
  $("preview").replaceChildren();
}
function form(){
  const k=$("kind").value, local=["video","report"].includes(k);
  $("models").hidden=local;
  $("textHint").hidden=k!=="text";
  $("existing").hidden=$("budget").hidden=k==="import";
  $("importBox").hidden=k!=="import";
  $("pin").value="";
  $("grant").hidden=k==="unload";
  $("files").hidden=!local;
  $("file").value="";
  $("input").hidden=!["report","text","image"].includes(k);
  $("input").value=k==="report"?"id,amount\n001,12\n001,\n002,7":"";
  $("hint").textContent=k==="report"?"可直接用下方示例，或选择 UTF-8 CSV 替代。空金额单列为缺失。":"选择 8 MiB 以内的 RGB/RGBA PNG，输出两秒短片。";
  $("model").replaceChildren(...((k==="image"?device.images:device.models)||[]).map(m=>new Option(m.name,m.name)));
  clearMeta();
}
function clearMeta(){ $("meta").textContent=""; $("source").value=$("license").value="" }
$("model").onchange=clearMeta;
$("kind").onchange=form;
$("project").onchange=()=>{form();reset();draw()};
const names={queued:"等待手动执行",running:"执行中",unknown:"停止情况待核实",review:"待本人验收",
 accepted:"已验收",abandoned:"已核实停止",failed:"失败",cancelled:"已撤销"};
async function refresh(id){
  const seq=++serial, data=await api("snapshot");
  if(seq!==serial)return;
  state=data;
  const old=id||$("project").value||sessionStorage.project;
  $("project").replaceChildren(...state.projects.map(p=>new Option(p.title+" · "+p.id.slice(0,6)+(p.closed?"（已结项）":""),p.id)));
  if(state.projects.some(p=>p.id===old))$("project").value=old;
  draw();
}
async function show(t,preview){
  const value=await api("result",{ident:t.id,preview});
  if(t.project!==$("project").value)return;
  reset();
  const bytes=Uint8Array.from(atob(value.data),c=>c.charCodeAt(0)), ext=value.suffix;
  url=URL.createObjectURL(new Blob([bytes],{type:({png:"image/png",mp4:"video/mp4"})[ext]||"text/plain"}));
  if(!preview){
    const a=document.createElement("a");a.href=url;a.download=t.id+"."+ext;a.click();return;
  }
  const node=document.createElement(({png:"img",mp4:"video"})[ext]||"pre");
  if(node.tagName==="PRE")node.textContent=new TextDecoder().decode(bytes);
  else{node.src=url;node.controls=true}
  const accept=document.createElement("button");accept.textContent="确认验收并保留";
  bind(accept,()=>decide(t,"accept",t.hash));
  $("preview").append(t.id+" · SHA-256 "+t.hash,node,accept);
  $("preview").scrollIntoView();
}
async function decide(t,action,note=""){
  await api("decide",{ident:t.id,action,note});reset();await refresh();tell("已登记本次决定");
}
function draw(){
  sessionStorage.project=$("project").value;
  const pid=$("project").value, tasks=state.tasks.filter(t=>t.project===pid);
  $("tasks").replaceChildren();
  if(!tasks.length)$("tasks").textContent="还没有任务";
  for(const t of tasks){
    const box=document.createElement("article"), row=document.createElement("div"), spec=JSON.parse(t.spec);
    row.className="row";
    box.textContent=t.id.slice(0,8)+" · "+spec.kind+" "+spec.name+" · "+names[t.state]+(t.revoked?"（已撤权）":"");
    const info=document.createElement("details"), title=document.createElement("summary"), detail=document.createElement("pre");
    title.textContent="任务回执和授权";detail.textContent=JSON.stringify({...t,spec},null,2);info.append(title,detail);
    box.append(row,info);$("tasks").append(box);
    function add(label,fn){const b=document.createElement("button");b.textContent=label;bind(b,fn);row.append(b)}
    if(t.state==="queued")add("执行",async()=>{
      tell("正在核对授权与资源。执行中可刷新或撤权。");
      const poll=setInterval(()=>refresh().catch(()=>{}),1200);
      try{await api("run",{ident:t.id});tell("执行已返回，请核对任务状态")}
      finally{clearInterval(poll);await refresh()}
    });
    if(t.state==="failed"){
      const event=state.events.find(e=>e.task===t.id&&e.action==="failed");
      if(event)box.append(document.createTextNode(event.note));
    }
    if(spec.kind==="text"&&["abandoned","failed"].includes(t.state)&&!state.projects.find(p=>p.id===pid).closed)
      add("恢复为文本草稿",async()=>{
        if(!confirm("将原输入填入表单并替换当前草稿。不会自动发送，需重新授权。"))return;
        const draft=await api("draft",{ident:t.id,project:pid});
        const current=await api("diagnostics");
        if($("project").value!==pid)return;
        if(!current.models?.some(m=>m.name===spec.name&&m.digest===spec.pin))
          throw Error("原模型未发现或版本已变化，未恢复草稿");
        device=current;
        $("devices").textContent=JSON.stringify(device,null,2);
        $("kind").value="text";form();$("model").value=spec.name;
        $("input").value=draft;$("source").value=spec.source;$("license").value=spec.license_note;
        $("minimum").value=spec.minimum;$("input").focus();
        tell("草稿已恢复。核对后重新授权并执行，旧任务保持原状。");
      });
    if(t.state==="review")add("预览并验收",()=>show(t,true));
    if(t.state==="accepted")add("下载成果",()=>show(t,false));
    if(!t.revoked&&["queued","running","review","unknown"].includes(t.state))
      add("撤权",()=>{if(confirm("禁止发布并丢弃待验成果。已发出的请求可能继续运行，确认撤权？"))return decide(t,"revoke")});
    if(t.state==="unknown")add("登记停止依据",()=>{
      const note=prompt("独立核实本次请求已结束或相关进程已停止后，填写依据（至少 8 字）。未核实时请取消。");
      if(note)return decide(t,"stopped",note);
    });
  }
  $("history").textContent=state.events.filter(e=>tasks.some(t=>t.id===e.task)).map(e=>[e.stamp,e.task.slice(0,8),e.action,e.note].join(" ")).join("\n");
}
bind($("refresh"),()=>refresh());
bind($("create"),async()=>{
  const id=await api("project",{title:$("title").value});$("title").value="";reset();form();await refresh(id);tell("已建立独立项目");
});
bind($("close"),async()=>{
  if(confirm("结项会删除本项目暂存输入，保留回执和已验收成果。独立备份及引擎缓存不受影响。确认？")){
    await api("close",{project:$("project").value});reset();form();await refresh();tell("已结项");
  }
});
bind($("scan"),async()=>{
  tell("检测中…");const next=await api("diagnostics");
  const before=($("kind").value==="image"?device.images:device.models)?.find(m=>m.name===$("model").value);
  device=next;$("devices").textContent=JSON.stringify(device,null,2);
  $("hardware").open=true;
  const k=$("kind").value;
  $("model").replaceChildren(...((k==="image"?device.images:device.models)||[]).map(m=>new Option(m.name,m.name)));
  if(before&&(k==="image"?device.images:device.models)?.some(m=>m.name===before.name&&m.digest===before.digest))
    $("model").value=before.name;
  else if(["load","unload","text","image"].includes(k))clearMeta();
  tell("检测完成。null 表示未知，空列表表示没有确认可用的模型。");
});
bind($("inspect"),async()=>{
  $("meta").textContent=JSON.stringify(await api("describe",{kind:$("kind").value,name:$("model").value}),null,2);
});
bind($("submit"),async()=>{
  const kind=$("kind").value,project=$("project").value,local=["report","video"].includes(kind);
  if(!project)throw Error("请先新建项目");
  const name=local?"":$("model").value, file=$("file").files[0];
  const chosen=((kind==="image"?device.images:device.models)||[]).find(m=>m.name===name);
  if(!local&&kind!=="import"&&!chosen)throw Error("请先检测并选择模型");
  const args={project,request:crypto.randomUUID().replaceAll("-",""),kind,name,pin:kind==="import"?$("pin").value.trim():chosen?.digest||"",
    source:$("source").value,license_note:$("license").value,minimum:Number($("minimum").value)};
  if(file&&file.size>8388608)throw Error("副本超过 8 MiB");
  if(kind==="video"&&!file)throw Error("请选择 PNG");
  const raw=local&&file?new Uint8Array(await file.arrayBuffer()):new TextEncoder().encode($("input").hidden?"":$("input").value);
  let binary="";
  for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
  args.data=btoa(binary);await api("submit",args);await refresh();tell("已加入队列，请在任务中点击执行");
});
form();refresh().then(()=>tell("本机已连接 · 先建项目，可直接试跑示例表格")).catch(e=>tell(e.message));
