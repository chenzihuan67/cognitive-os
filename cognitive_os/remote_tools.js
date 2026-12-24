"use strict";
const $=id=>document.getElementById(id),mode=location.pathname.slice(8),
  key=document.querySelector('meta[name="remote-csrf"]').content;
const label={chat:"本地 AI 对话",lab:"多模型实验室",control:"控制台与资源"};
$("heading").textContent=label[mode];$("embedding").hidden=mode!=="lab";
$("compose").hidden=mode==="control";$("resources").hidden=mode!=="control";
$("updates").hidden=mode!=="control";
if(mode==="lab")$("text").textContent="文本样本实测";
function node(tag,text){const e=document.createElement(tag);e.textContent=text;return e}
const api=remoteTasks.api;
function bind(b,fn){b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){$("status").textContent=e.message}finally{b.disabled=false}}}
let models=[],state;
const engineLabels={unavailable:"本机服务管理未连接",missing:"配置的本机目录中未发现 Ollama，尚未启动引擎。",stopped:"已安装，尚未启动。",exited:"上次启动已退出，可重新启动。",starting:"本机引擎启动中或尚未通过 API 检查，请稍后刷新。",port_busy:"本机端口已被其他服务占用，未确认 Ollama；不会接管或终止它。",ready:"本机托管引擎已连接。",external_ready:"已有本地引擎响应；不会接管其进程。"};
function enginePanel(engine){
  $("enginePanel").hidden=!engine||testAccount;
  if(!engine||testAccount)return;
  let message=engineLabels[engine.state]||"本机服务状态未确认。";
  if(engine.available!==null)message+=` 可识别本地模型 ${engine.available} 个，当前账号已批准 ${engine.approved} 个。`;
  if(engine.available===0)message+=" 请在模型管理导入已核实来源与许可的模型。";
  else if(engine.available>0&&engine.approved===0)message+=" 已安装的模型尚未获得当前远程账号许可。";
  $("engineState").textContent=message;
  $("engineStart").hidden=!engine.can_start;
}
async function updateStatus(){
  const s=await api("updateStatus");
  const hold={origin_resume_disabled:"远程入口未启用重启恢复",connector_resume_disabled:"连接器无法自动恢复",
    vault_verifying:"资料库仍在验收",unresolved_tasks:"仍有运行中或待核实的任务",state_unavailable:"状态暂不可读"};
  const lines=["当前版本  "+(s.active||"本机基础版本"),"上个版本  "+(s.previous||"无"),
    "待切换  "+(s.pending||"无"),"签名信任  "+(s.trusted?"已配置":"需本机所有者配置"),"本机自动更新  "+(s.automatic?"已允许":"未允许"),
    "受控启动器最近状态  "+s.last_supervised_start.state];
  if(s.restart_hold)lines.push("自动重启暂缓 · "+(hold[s.restart_hold]||"请在本机核对"));
  if(s.trial)lines.push("新版本正在等待启动确认");
  $("releaseStatus").textContent=lines.join("\n");
}
async function refresh(){
  if(mode==="control" && testAccount){
    const s=await api("handoffStatus");
    $("check").hidden=Boolean(s.checked_at);
    $("handoffState").textContent=(s.checked_at ? "本次会话验收通过 · 回执 "+s.receipt+" · "+new Date(s.checked_at*1000).toLocaleString() : "已登录 · 本次会话尚未验收")+
      "。会话最晚于 "+new Date(s.expires*1000).toLocaleString()+" 结束。";
  }
  const diagnostics=await api("diagnostics");state=await api("snapshot");
  models=diagnostics.models||[];
  enginePanel(diagnostics.engine);
  for(const [id,rows] of [["model",models.map(m=>[m.name,m.name])],["project",state.projects.filter(p=>!p.closed).map(p=>[p.id,p.title])]]){
    const old=$(id).value;$(id).replaceChildren(...rows.map(([v,n])=>new Option(n,v)));if(rows.some(r=>r[0]===old))$(id).value=old;
  }
  $("resources").textContent=JSON.stringify({build:state.build,gpu:diagnostics.gpu,loaded:diagnostics.loaded,models:diagnostics.models===null?null:models.map(m=>m.name)},null,2);
  if(mode==="control")await updateStatus();
  const box=$("tasks");box.replaceChildren();
  for(const t of state.tasks.filter(t=>mode==="control"||["text","embedding"].includes(JSON.parse(t.spec).kind)).slice(0,50)){
    const spec=JSON.parse(t.spec),card=node("article","");
    card.append(node("h3",spec.kind+" · "+spec.name),node("p",t.state+" · "+t.id));
    if(t.state==="queued"){
      const run=node("button","执行");bind(run,async()=>{await api("run",{ident:t.id});await refresh()});card.append(run);
    }
    if(["review","accepted"].includes(t.state)){
      const read=node("button","查看成果"),accept=node("button","保留成果");
      bind(read,async()=>{const r=await api("result",{ident:t.id,preview:true});if(["txt","json"].includes(r.suffix)){card.append(node("pre",new TextDecoder().decode(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)))))}
        else{const a=node("a","下载成果");a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(r.data),c=>c.charCodeAt(0))]));a.download=t.id+"."+r.suffix;card.append(a)}});
      bind(accept,async()=>{await api("decide",{ident:t.id,action:"accept",note:t.hash});await refresh()});
      card.append(read);if(t.state==="review")card.append(accept);
    }box.append(card);
  }
  $("status").textContent="已更新";
}
bind($("refresh"),refresh);
bind($("engineStart"),async()=>{
  try{enginePanel(await api("engineStart"))}
  catch(e){$("engineState").textContent="启动未确认，请刷新服务状态；不会自动重复启动。";throw e}
  await refresh();
});
bind($("create"),async()=>{const id=await api("project",{title:$("newProject").value});await refresh();$("project").value=id});
async function submit(kind){
  const model=models.find(m=>m.name===$("model").value),project=$("project").value;
  if(!model||!project||!$("source").value.trim()||!$("license").value.trim())throw Error("请选择项目和已批准模型，核实来源与许可。");
  const prompt=kind==="embedding"?"":mode==="lab"?"请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？":$("prompt").value;
  const raw=new TextEncoder().encode(prompt);let binary="";for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
  const id=await api("submit",{project,request:crypto.randomUUID().replaceAll("-",""),kind,data:btoa(binary),name:model.name,pin:model.digest,minimum:Number($("memory").value),source:$("source").value,license_note:$("license").value});
  $("status").textContent="登记任务 "+id+"，等待实际引擎；请勿重复提交。";
  await api("run",{ident:id});await refresh();
}
bind($("text"),()=>submit("text"));bind($("embedding"),()=>submit("embedding"));
bind($("stage"),async()=>{
  const files=["manifest","signature","archive"].map(id=>$(id).files[0]);
  if(files.some(f=>!f)||files[0].size>16384||files[1].size!==64||files[2].size>8*1024*1024)throw Error("请选择完整的小型签名发布包");
  async function encoded(f){const raw=new Uint8Array(await f.arrayBuffer());let s="";for(let i=0;i<raw.length;i+=32768)s+=String.fromCharCode(...raw.subarray(i,i+32768));return btoa(s)}
  await api("updateStage",{manifest:JSON.parse(await files[0].text()),signature:await encoded(files[1]),archive:await encoded(files[2])});
  await updateStatus();$("status").textContent="已核对签名，请查看待切换版本及启动条件。";
});
const testAccount = document.querySelector('meta[name="remote-role"]').content === "test";
$("acceptance").hidden = mode !== "control" || !testAccount;
bind($("disconnect"),async()=>{
  await api("remoteLogout");
  location.replace("/handoff");
});
async function digest(raw) {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", raw));
  return Array.from(bytes, b=>b.toString(16).padStart(2,"0")).join("");
}
bind($("check"), async () => {
  const receipt = $("checkResult");
  receipt.textContent = "";
  function check(condition, text) {
    if (!condition) throw Error("未通过 · "+text);
    receipt.textContent += "✓ "+text+"\n";
  }
  try {
    check(testAccount && isSecureContext && location.protocol==="https:", "当前 HTTPS 测试会话");
    const snap = await api("snapshot");
    check(!("companion_port" in snap) && !("remote_configurable" in snap), "测试界面无本机管理入口");
    const block = await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},
      body:JSON.stringify({action:"remoteOwner",args:{operation:"status"}})});
    check(block.status===403,"本机管理请求被拒绝");
    const {task:tag} = await api("handoffStart");
    $("handoffState").textContent="正在验证本次会话，请勿重复提交。";
    const project = await api("project",{title:"自动验收 "+tag.slice(0,8)});
    const ident = await api("submit",{project,request:tag,kind:"report",data:btoa("id,amount\na,9\na,\na,-2\n")});
    await api("run",{ident});
    const data = await api("result",{ident,preview:true});
    const raw = Uint8Array.from(atob(data.data), c=>c.charCodeAt(0));
    const result = JSON.parse(new TextDecoder().decode(raw));
    const hash = await digest(raw);
    const task = (await api("snapshot")).tasks.find(t=>t.id===ident);
    check(result.a.known_sum===7 && result.a.missing===1 && result.a.rows===3 &&
      task?.state==="review" && task.hash===hash, "CPU 报表计算与成果摘要");
    await api("decide",{ident,action:"accept",note:hash});
    await api("close",{project});
    check((await api("result",{ident})).data===data.data, "结项后成果回读");
    const name = "check-"+tag+".txt";
    const text = "Cognitive OS test "+tag;
    const file = await api("vaultUpload",{name,data:btoa(text)});
    const rows = await api("vaultList",{query:name});
    const item = rows.find(r=>r.batch===file.batch);
    const search = await api("vaultSearchContent",{query:tag,selection:[[file.batch,item.occurrence]]});
    check(search.hits[0]?.manifest_sha256===file.receipt && search.hits[0].source_sha256===file.sha &&
      search.hits[0].location.line===1, "资料归档、来源及定位");
    const response = await fetch("/vault-content/"+file.batch+"/"+item.occurrence.split(":")[1],
      {headers:{Range:"bytes=0-"}});
    check(response.status===206 && await digest(await response.arrayBuffer())===file.sha &&
      file.sha===await digest(new TextEncoder().encode(text)), "分段下载及原始内容核对");
    const {confirmed}=await api("handoffConfirm",{task:ident,batch:file.batch});
    receipt.textContent += "应用验收通过 · "+new Date(confirmed*1000).toLocaleString()+"\n任务 "+ident+"\n归档 "+file.batch;
    await refresh().catch(()=>{receipt.textContent+="\n已确认。状态刷新失败，请稍后刷新，勿重复验收。"});
  } catch (e) {
    try{
      const s=await api("handoffStatus");
      if(s.checked_at){
        $("check").hidden=true;
        $("handoffState").textContent="本次会话验收通过 · 回执 "+s.receipt;
        receipt.textContent+="已从服务器核对本次回执，请勿重复验收。";
        return;
      }
    }catch{}
    $("handoffState").textContent="请刷新状态核对本次会话的回执。";
    receipt.textContent += "未完成 · "+e.message+"\n已登记的测试记录可由本机统一清理。";
  }
});
refresh().catch(e=>{$("status").textContent=e.message});
