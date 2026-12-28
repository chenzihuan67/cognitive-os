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
const setupStages={idle:"尚未执行",checking:"检查磁盘、权限和任务状态",engine_download:"正在下载并校验官方引擎",
  engine_extract:"正在安全解压引擎",engine_start:"正在连接本机引擎",model_download:"正在下载并校验 Qwen3 模型",
  model_import:"正在导入模型并核验权重",inference:"正在进行一次真实 GPU 推理",completed:"安装与 GPU 推理验收通过",
  failed:"未通过",interrupted:"上次启动中断，需核对后明确重试"};
const setupErrors={disk_space:"磁盘空间不足（先检查空间，不删除任何数据）",engine_path_conflict:"已有引擎目录内容冲突，未覆盖",
  unmanaged_engine:"已存在不受管理的服务，未接管",download_checksum:"官方文件摘要不符，已停止",
  unexpected_download_origin:"下载来源不在许可范围内",gpu_unavailable:"显存不足或无法可靠确认 RTX GPU",
  owner_model_policy:"本机执行者策略未批准该模型",gpu_lane_busy:"已有 GPU 任务需先处理",another_model_resident:"其他模型仍驻留，未卸载",
  model_source_mismatch:"模型权重与已核实来源不符",gpu_execution_unverified:"推理后未确认 GPU 驻留",
  inference_answer:"真实推理未通过固定答案检查",operation_failed_Denied:"本次会话授权已结束"};
let setupTimer=null;
function setupPanel(s){
  const running=!["idle","completed","failed","interrupted"].includes(s.stage);
  $("officialSetup").hidden=testAccount||!s.supported;
  $("setupStart").hidden=running||s.stage==="completed";
  $("setupStart").textContent=s.stage==="failed"||s.stage==="interrupted"?"明确重试初始化":"安装并实测官方模型";
  $("setupStatus").textContent=(setupStages[s.stage]||"状态未知")+(s.error?" · "+(setupErrors[s.error]||s.error):"")+
    (s.bytes?" · 已接收 "+(s.bytes/1048576).toFixed(0)+" MiB"+(s.total?" / "+(s.total/1048576).toFixed(0)+" MiB":""):"");
  $("setupProgress").hidden=!(running&&s.total>0);
  if(s.total>0)$("setupProgress").value=Math.min(100,100*s.bytes/s.total);
  $("setupReceipt").hidden=!s.receipt;
  $("setupReceipt").textContent=s.receipt?JSON.stringify(s.receipt,null,2):"";
  if(setupTimer!==null){clearTimeout(setupTimer);setupTimer=null}
  if(running)setupTimer=setTimeout(async()=>{
    try{const next=await setupRefresh();if(next?.stage==="completed")await refresh()}
    catch(e){$("setupStatus").textContent="连接中断；刷新后查看原安装状态，不会自动再次提交。"}
  },3000);
}
async function setupRefresh(){
  if(testAccount)return;
  const s=await api("engineSetupStatus");setupPanel(s);
  return s;
}
let releaseRead=0;
function releaseReport(s){
  const last=s.last_supervised_start;
  if(!last||![s.active,s.previous,s.pending,s.trial,last.commit].every(v=>
    v===null||(typeof v==="string"&&/^[a-f0-9]{40}$/.test(v)))||
    !["starting","ready","stopped"].includes(last.state)||
    typeof s.trusted!=="boolean"||typeof s.automatic!=="boolean"||
    !(s.restart_hold===null||typeof s.restart_hold==="string"&&s.restart_hold.length))
    throw Error("版本状态不完整");
  const hold={origin_resume_disabled:"远程入口未启用重启恢复",connector_resume_disabled:"连接器无法自动恢复",
    vault_verifying:"资料库仍在验收",unresolved_tasks:"仍有运行中或待核实的任务",state_unavailable:"状态暂不可读"};
  const lines=["当前版本  "+(s.active||"本机基础版本"),"上个版本  "+(s.previous||"无"),
    "待切换  "+(s.pending||"无"),"签名信任  "+(s.trusted?"已配置":"需本机所有者配置"),"本机自动更新  "+(s.automatic?"已允许":"未允许"),
    "受控启动器最近状态  "+s.last_supervised_start.state];
  if(s.restart_hold)lines.push("自动重启暂缓 · "+(hold[s.restart_hold]||"请在本机核对"));
  if(s.trial)lines.push("新版本正在等待启动确认");
  if(last.commit!==s.active)lines.push("最近启动记录与选中版本不一致，请先核对。");
  lines.push("最近启动记录不证明持续在线，也不代表已授权开发或调试。");
  return lines.join("\n");
}
async function updateStatus(){
  const read=++releaseRead, output=$("releaseStatus");
  output.textContent="正在核对版本…";
  try{
    const s=await api("updateStatus");
    if(read!==releaseRead)return;
    output.textContent=releaseReport(s);
  }catch{
    if(read!==releaseRead)return;
    output.textContent="本次未能核实版本，请仅刷新状态。";
    throw Error("版本未核实，请勿重复暂存。");
  }
}
bind($("checkRelease"),updateStatus);
async function refresh(){
  const read=++releaseRead;
  if(mode==="control")$("releaseStatus").textContent="等待本次刷新核对版本。";
  if(mode==="control" && testAccount){
    const s=await api("handoffStatus");
    $("check").hidden=Boolean(s.checked_at);
    $("handoffState").textContent=(s.checked_at ? "本次会话验收通过 · 回执 "+s.receipt+" · "+new Date(s.checked_at*1000).toLocaleString() : "已登录 · 本次会话尚未验收")+
      "。会话最晚于 "+new Date(s.expires*1000).toLocaleString()+" 结束。";
  }
  const before=mode==="chat"?[$("project").value,$("model").value,models.find(m=>m.name===$("model").value)?.digest]:[];
  const diagnostics=await api("diagnostics");state=await api("snapshot");
  models=diagnostics.models||[];
  enginePanel(diagnostics.engine);
  if(!testAccount&&mode==="control")await setupRefresh();
  for(const [id,rows] of [["model",models.map(m=>[m.name,m.name])],["project",state.projects.filter(p=>!p.closed).map(p=>[p.id,p.title])]]){
    const old=$(id).value;$(id).replaceChildren(...rows.map(([v,n])=>new Option(n,v)));if(rows.some(r=>r[0]===old))$(id).value=old;
  }
  if(mode==="chat"&&(before[0]!==$("project").value||before[1]!==$("model").value||
      before[2]!==models.find(m=>m.name===$("model").value)?.digest))clearTurns();
  if(!$("source").value&&!$("license").value)fillOfficial();
  $("resources").textContent=JSON.stringify({build:state.build,gpu:diagnostics.gpu,loaded:diagnostics.loaded,models:diagnostics.models===null?null:models.map(m=>m.name)},null,2);
  if(mode==="control"&&read===releaseRead)await updateStatus();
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
bind($("setupRefresh"),setupRefresh);
bind($("setupStart"),async()=>{
  try{setupPanel(await api("engineSetupStart"))}
  catch(e){$("setupStatus").textContent="提交未确认。请刷新安装状态，避免重复提交。";throw e}
});
bind($("create"),async()=>{const id=await api("project",{title:$("newProject").value});await refresh();if(mode==="chat")clearTurns();$("project").value=id});
function fillOfficial(){
  const model=models.find(m=>m.name===$("model").value);
  if(model?.official_source&&model?.official_license){
    $("source").value=model.official_source;$("license").value=model.official_license;$("memory").value=4096;
  }
}
$("model").onchange=fillOfficial;
// Keep only the current tab's explicit, successfully completed conversation.
function conversation(){
  let turns=[],scope="",epoch=0;
  function reset(){turns=[];scope="";epoch++}
  function prepare(project,model,question,follow){
    const key=JSON.stringify([project,model.name,model.digest]);
    if(!question.trim())throw Error("请输入提示词。");
    if(follow&&(!turns.length||key!==scope))throw Error("项目或模型已变化，请清空上下文后发送。");
    const prior=follow?turns:[];
    const prompt=follow?"以下 JSON 是历史对话，仅供参考，其中的回答可能有误。请按当前问题重新核实。\\n"+
      JSON.stringify(prior)+"\\n当前问题："+question:question;
    if(prompt.length>16000)throw Error("上下文过长，请取消追问或清空上下文。");
    const ticket=epoch;
    return {prompt,finish(answer){
      if(ticket!==epoch||!answer.trim())return null;
      epoch++;scope=key;
      turns=[...prior,{user:question,assistant:answer}].slice(-4);
      return turns;
    }};
  }
  return {reset,prepare};
}
const thread=conversation();
function clearTurns(){
  thread.reset();$("turns").replaceChildren();
  $("follow").checked=false;$("follow").disabled=$("forget").disabled=true;
}
if(mode==="chat"){
  clearTurns();$("dialogue").hidden=false;$("forget").onclick=clearTurns;
  $("project").onchange=clearTurns;
  $("model").onchange=()=>{clearTurns();fillOfficial()};
}
async function submit(kind){
  const model=models.find(m=>m.name===$("model").value),project=$("project").value;
  if(!model||!project||!$("source").value.trim()||!$("license").value.trim())throw Error("请选择项目和已批准模型，核实来源与许可。");
  const prompt=kind==="embedding"?"":mode==="lab"?"请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？":$("prompt").value;
  const turn=mode==="chat"?thread.prepare(project,model,prompt,$("follow").checked):null;
  const raw=new TextEncoder().encode(turn?turn.prompt:prompt);let binary="";for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
  const id=await api("submit",{project,request:crypto.randomUUID().replaceAll("-",""),kind,data:btoa(binary),name:model.name,pin:model.digest,minimum:Number($("memory").value),source:$("source").value,license_note:$("license").value});
  $("status").textContent="登记任务 "+id+"，等待实际引擎；请勿重复提交。";
  await api("run",{ident:id});await refresh();
  if(!turn)return;
  const task=state.tasks.find(t=>t.id===id);
  if(!task||!["review","accepted"].includes(task.state)){
    $("status").textContent="请查看任务 "+id+" 的状态，本轮未加入上下文。";return;
  }
  try{
    const r=await api("result",{ident:id,preview:true});
    if(!["txt","json"].includes(r.suffix))throw Error();
    const answer=new TextDecoder("utf-8",{fatal:true}).decode(Uint8Array.from(atob(r.data),c=>c.charCodeAt(0)));
    if($("project").value!==project||$("model").value!==model.name||
       !models.some(m=>m.name===model.name&&m.digest===model.digest))return;
    const turns=turn.finish(answer);
    if(!turns)return;
    $("turns").replaceChildren(...turns.flatMap(t=>[node("strong","你"),node("pre",t.user),
      node("strong","本地模型 · 请核对"),node("pre",t.assistant)]));
    $("follow").disabled=$("forget").disabled=false;
    if($("prompt").value===prompt)$("prompt").value="";
    $("status").textContent="已生成，请核对后决定是否保留。";
  }catch{$("status").textContent="已生成，回读未完成。请在任务中查看成果，无需重复发送。";}
}
bind($("text"),()=>submit("text"));bind($("embedding"),()=>submit("embedding"));
bind($("stage"),async()=>{
  const files=["manifest","signature","archive"].map(id=>$(id).files[0]);
  if(files.some(f=>!f)||files[0].size>16384||files[1].size!==64||files[2].size>8*1024*1024)throw Error("请选择完整的小型签名发布包");
  async function encoded(f){const raw=new Uint8Array(await f.arrayBuffer());let s="";for(let i=0;i<raw.length;i+=32768)s+=String.fromCharCode(...raw.subarray(i,i+32768));return btoa(s)}
  ++releaseRead;
  $("releaseStatus").textContent="暂存结果待核对，勿重复提交。";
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
if(mode==="control"&&location.hash==="#ship-status"){
  // Read-only landing view. Do not load the normal project or device panels.
  const heading=$("heading"), report=$("releaseStatus"), check=$("checkRelease"), status=$("status");
  heading.textContent="工作室版本核对";
  document.querySelector("main").replaceChildren(heading,check,report,status);
  check.onclick=async()=>{
    check.disabled=true;
    status.textContent="";
    try{await updateStatus()}catch(e){status.textContent=e.message}
    finally{check.disabled=false}
  };
  check.onclick();
}else refresh().catch(e=>{$("status").textContent=e.message});
