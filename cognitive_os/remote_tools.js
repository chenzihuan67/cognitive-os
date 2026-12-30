"use strict";
const $=id=>document.getElementById(id),mode=location.pathname.slice(8),
  key=document.querySelector('meta[name="remote-csrf"]').content;
const label={chat:"本地 AI 对话",lab:"多模型实验室",control:"控制台与资源"};
$("heading").textContent=label[mode];$("embedding").hidden=mode!=="lab";
$("compose").hidden=mode==="control";$("resources").hidden=mode!=="control";
$("updates").hidden=mode!=="control";
const sample="请用中文简洁解释：个人知识库为什么应该保留原始资料和独立的推导结果？";
if(mode==="lab"){
  $("text").textContent="文本样本实测";
  $("sampleNote").hidden=false;
  $("prompt").readOnly=true;
  $("prompt").value=sample;
}
function node(tag,text){const e=document.createElement(tag);e.textContent=text;return e}
const api=remoteTasks.api;
function bind(b,fn){b.onclick=async()=>{
  const page=remoteTasks.epoch;
  b.disabled=true;
  try{await fn()}catch(e){if(page===remoteTasks.epoch)$("status").textContent=e.message}
  finally{b.disabled=false}
}}
let models=[],state;
const engineLabels={unavailable:"本机服务管理未连接",missing:"配置的本机目录中未发现 Ollama，尚未启动引擎。",stopped:"已安装，尚未启动。",exited:"上次启动已退出，可重新启动。",starting:"本机引擎启动中或尚未通过 API 检查，请稍后刷新。",port_busy:"本机端口已被其他服务占用，未确认 Ollama；不会接管或终止它。",ready:"本机托管引擎已连接。",external_ready:"已有本地引擎响应；不会接管其进程。"};
const inventoryHold="模型目录有重名或版本信息不完整。已排除无法确认的模型，请刷新模型列表，勿重复安装。";
function enginePanel(engine){
  if(deviceRead?.models?.some(m=>!remoteTasks.currentGrant(m)))engine=null;
  $("enginePanel").hidden=!engine||testAccount;
  if(!engine||testAccount)return;
  let message=engineLabels[engine.state]||"本机服务状态未确认。";
  if(engine.unconfirmed)message+=` 已有许可的模型中，${engine.unconfirmed} 个尚未核实安装记录、文件或受管引擎。请刷新模型列表，无需重新授权。`;
  else if(engine.available!==null)message+=` 可识别本地模型 ${engine.available} 个，当前账号已批准 ${engine.approved} 个。`;
  if(engine.catalog_incomplete)message+=" "+inventoryHold;
  else if(engine.available===0&&!engine.unconfirmed)message+=" 请在本机核对模型目录和许可。";
  else if(engine.available>0&&engine.approved===0&&!engine.unconfirmed)message+=" 已安装的模型尚未获得当前远程账号许可。";
  $("engineState").textContent=installationNotice()||message;
  $("engineStart").hidden=!engine.can_start||Boolean(installationNotice());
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
  observeInstall(s.install_hold);
  const running=!["idle","completed","failed","interrupted"].includes(s.stage);
  $("officialSetup").hidden=testAccount||!s.supported;
  $("setupStart").hidden=running||s.stage==="completed"||Boolean(installationNotice());
  $("setupStart").textContent=s.stage==="failed"||s.stage==="interrupted"?"明确重试初始化":"安装并实测官方模型";
  $("setupStatus").textContent=(setupStages[s.stage]||"状态未知")+(s.error?" · "+(setupErrors[s.error]||s.error):"")+
    (s.bytes?" · 已接收 "+(s.bytes/1048576).toFixed(0)+" MiB"+(s.total?" / "+(s.total/1048576).toFixed(0)+" MiB":""):"");
  $("setupProgress").hidden=!(running&&s.total>0);
  if(installationNotice())$("setupStatus").textContent+=" · "+installationNotice();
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
let releaseRead=0,stageView=null,releaseHidden=false;
const releaseId=v=>typeof v==="string"&&/^[a-f0-9]{40}$/.test(v);
const holds=new Map([
  ["origin_resume_disabled","远程入口未启用重启恢复"],
  ["connector_resume_disabled","连接器无法自动恢复"],
  ["vault_verifying","资料库仍在验收"],
  ["model_install_pending","模型下载中或结果未核实，请在本机私人模型许可页核对，勿重复安装"],
  ["unresolved_tasks","仍有运行中或待核实的任务，请先核对原任务"],
  ["state_unavailable","无法核对本机状态，请先检查工作室和任务记录"]
]);
function registrationReport(s){
  const pair=s.selection_records, exact=Object.hasOwn(s,"selection_records");
  const fields=(v,a,b)=>v&&typeof v==="object"&&!Array.isArray(v)&&Object.keys(v).length===2&&
    Object.hasOwn(v,a)&&Object.hasOwn(v,b);
  const inconsistent=()=>{throw Error("版本登记不一致")};
  if(exact&&(!fields(pair,"active","previous")||!Array.isArray(s.releases)||s.releases.length>20))inconsistent();
  const labels={qualified:"有合格记录",not_qualified:"未登记为合格",missing:"缺少登记",
    not_selected:"无选定版本",unconfirmed:"最近记录未列出，尚未核实"};
  const result={issue:false};
  for(const name of ["active","previous"]){
    const id=s[name];
    let state=id?"unconfirmed":"not_selected";
    if(exact){
      const row=pair[name],allowed=id?["qualified","not_qualified","missing"]:["not_selected"];
      if(!fields(row,"commit","state")||row.commit!==id||!allowed.includes(row.state))inconsistent();
      state=row.state;
    }
    const rows=id&&Array.isArray(s.releases)?s.releases.filter(r=>r?.commit===id):[];
    if(rows.length){
      if(rows.length!==1||typeof rows[0].state!=="string")inconsistent();
      const observed=rows[0].state==="qualified"?"qualified":"not_qualified";
      if(observed!==(exact?state:"qualified"))inconsistent();
      state=observed;
    }
    result[name]=labels[state];
    if(state==="not_qualified"||state==="missing")result.issue=true;
  }
  return result;
}
function releaseReport(s){
  const last=s.last_supervised_start;
  const responding=s.responding_slot===undefined?"unconfirmed":s.responding_slot;
  const feed=s.feed_at_launch===undefined?"unconfirmed":s.feed_at_launch;
  const checks=s.entry_checks_at_launch===undefined?"unconfirmed":s.entry_checks_at_launch;
  if(!last||![s.active,s.previous,s.pending,s.trial,last.commit].every(v=>v===null||releaseId(v))||
    !["selected","different","unconfirmed"].includes(responding)||
    !["requested","not_requested","pinned","unconfirmed"].includes(feed)||
    (feed!=="unconfirmed"&&responding!=="selected")||
    !["unconfirmed","matching_v1"].includes(checks)||
    (checks==="matching_v1"&&(feed==="unconfirmed"||s.trial!==null||last.state!=="ready"||last.commit!==s.active))||
    (feed==="pinned"&&s.trial!==null)||
    (responding==="selected"&&!s.active)||
    (s.trial!==null&&s.trial!==s.active)||
    (s.previous!==null&&(!s.active||s.previous===s.active))||
    (s.pending!==null&&[s.active,s.previous].includes(s.pending))||
    !["starting","ready","stopped"].includes(last.state)||
    typeof s.trusted!=="boolean"||typeof s.automatic!=="boolean"||
    !(s.restart_hold===null||holds.has(s.restart_hold)))
    throw Error("版本状态不完整");
  const reasons=[],records=registrationReport(s);
  if(records.issue)reasons.push("版本登记异常，请在本机核对，勿重复提交");
  // A bounded history may omit an older selection. An explicit conflict
  // must never clear an outstanding upload receipt in this tab.
  const rows=s.pending&&Array.isArray(s.releases)?s.releases.filter(item=>item?.commit===s.pending):[];
  if(rows.length){
    const valid=["staged","deferred","probing","qualified"];
    if(rows.length!==1||!valid.includes(rows[0].state))throw Error("版本记录不一致");
    if(rows[0].state==="deferred")reasons.push(rows[0].reason==="windows_python_313_required"?
      "候选版本已暂存。上次核验时，Windows 管理程序使用的 Python 版本低于 3.13，无法确认工作室目录隔离。保留当前版本，勿重复提交":
      "候选版本已暂存，请先在本机核对回退条件，勿重复提交");
  }
  if(s.restart_hold)reasons.push(holds.get(s.restart_hold));
  if(!s.trusted)reasons.push("未找到本机签名信任文件");
  if(!s.automatic)reasons.push("本机未允许自动更新");
  if(feed==="pinned")reasons.push("本次启动固定使用已选版本");
  if(s.trial)reasons.push("新版本正在等待启动确认");
  if(last.commit!==s.active)reasons.push("最近启动记录与选中版本不一致");
  if(last.state!=="ready")reasons.push("上次启动未确认就绪");
  const conflict=responding==="different"||records.issue;
  const lines=[responding==="different"?"本次响应的工作台与已选版本不一致，请仅刷新状态，勿重复提交。"+reasons.join("。"):
    records.issue?reasons.join("。"):
    reasons.length?"自动切换暂缓 · "+reasons.join("。"):
    s.pending?"候选版本待本机管理程序核验，尚未确认切换。":"没有待切换版本。",
    "已选版本  "+(s.active||"本机基础版本"),"上个版本  "+(s.previous||"无"),
    "已选登记  "+records.active,"上一版登记  "+records.previous,
    "仅核对版本登记。本次未核验签名、备份是否可用或能否安全回退。",
    "待切换  "+(s.pending||"无"),"信任文件  "+(s.trusted?"存在，未核验本次签名":"未配置"),
    "本机自动更新  "+(s.automatic?"已允许":"未允许"),
    "本次启动的签名订阅  "+(feed==="requested"?"已选择":feed==="unconfirmed"?"未核实":"未选择"),
    "上次受控启动记录  "+last.state];
  if(feed==="requested")lines.push(s.automatic?"尚未核实实际轮询或取版结果。":"本机许可已关闭，不会新发起自动取版。");
  else if(feed==="pinned")lines.push("本次启动不取版，也不自动切换后来暂存的版本。");
  else if(feed==="not_requested")lines.push("本次启动不从签名订阅取版。已暂存版本仍需管理程序核验。");
  else lines.push("仅凭自动更新许可无法判断是否订阅。");
  if(!conflict)lines.push(responding==="selected"?"本次响应来自已选版本目录。":"本次响应的工作台版本未核实。");
  lines.push(checks==="matching_v1"?
    "管理程序在本次启动时声明使用相同的入口保护清单。尚未核实候选版本或回退条件。":
    "未确认管理程序是否按本版清单保护原入口。");
  lines.push("管理程序版本未核实。最近启动记录不证明持续在线，也不代表已授权开发或调试。");
  return {text:lines.join("\n"),held:conflict||reasons.length>0,conflict};
}
// Compare only the current status reply. The bounded release history cannot
// prove that a missing commit was never received. Never display raw row text.
function releaseOutcome(s,commit){
  const uncertain={uncertain:true,text:"记录不一致，结果未确认，请核对原版本"};
  if(s.responding_slot==="different"||registrationReport(s).issue)return uncertain;
  const rows=s.releases===undefined?[]:s.releases;
  if(!Array.isArray(rows)||rows.length>20||rows.some(row=>!releaseId(row?.commit)))return uncertain;
  const matched=rows.filter(row=>row.commit===commit);
  if(matched.length>1)return uncertain;
  const row=matched[0];
  // releaseReport already checks the four selection fields and their rows.
  if(s.trial===commit)return {text:"已选中，正在等待启动确认"};
  if(s.active===commit){
    const ready=s.last_supervised_start.commit===commit&&s.last_supervised_start.state==="ready";
    if(!ready)return {text:"已选中，未核实该版本的启动就绪记录"};
    if(s.responding_slot!=="selected")return {text:"有该版本的启动就绪记录，本次响应版本未核实"};
    return {text:"本次响应来自该版本，上次受控启动已就绪",matched:true};
  }
  if(s.previous===commit)return {text:"已列为上一版本，回退条件仍需单独核验"};
  if(s.pending===commit){
    switch(row?.state){
      case "deferred":return {text:row.reason==="windows_python_313_required"?
        "已暂存，集成工作室需 Windows Python 3.13 或更高版本，尚未切换":
        "已暂存，切换暂缓，请核对回退条件"};
      case "probing":return {text:"已开始检查，尚未收到检查结果"};
      case "qualified":return {text:"候选检查已通过，尚未切换"};
      default:return {text:"已列入待切换版本，尚未确认启动"};
    }
  }
  if(!row)return null;
  switch(row.state){
    case "rejected":return {text:"本机检查未通过或版本已回退，具体原因未核实"};
    case "superseded":return {text:"切换请求已撤下或被替代"};
    case "interrupted":return {text:"上次检查中断，未确认切换"};
    case "timed_out":return {text:"上次检查超时，未确认切换"};
    case "qualified":return {text:"曾通过候选检查，当前未选中"};
    default:return uncertain;
  }
}
const unseenRelease="当前选择和最近记录中查不到该版本，无法确认处理结果";
async function updateStatus(target=null){
  if(releaseHidden)return;
  const read=++releaseRead, output=$("releaseStatus");
  output.className="";
  output.textContent="正在核对版本…";
  stageView?.show(null);
  try{
    const s=await api("updateStatus");
    if(read!==releaseRead)return;
    const report=releaseReport(s);
    if(stageView&&s.restart_hold==="model_install_pending")observeInstall(s.restart_hold);
    if(target){
      const outcome=releaseOutcome(s,target);
      report.held=report.held||!outcome?.matched;
      report.text="目标版本  "+target+"\n"+(outcome?.text||unseenRelease)+"。请勿重复提交。\n\n"+report.text;
    }
    output.textContent=report.text;
    output.className=report.held?"held":"";
    stageView?.show(report.conflict?null:s);
  }catch{
    if(read!==releaseRead)return;
    output.className="held";
    output.textContent="本次未能核实版本，请仅刷新状态。";
    throw Error("版本未核实，请勿重复暂存。");
  }
}
bind($("checkRelease"),()=>stageView?updateStatus().catch(()=>{}):updateStatus());
let refreshSeq=0,checking=0,pendingReply=null,replyBusy=false,replyError="";
let catalogHidden=false,catalogDue=false;
const cardRuns=new Set();
function specOf(row){
  try{return JSON.parse(row.spec)}catch{return null}
}
function modelIdentity(t,spec,kind){
  return spec?.kind===kind&&spec.request===t.id&&spec.project===t.project&&
    typeof spec.name==="string"&&spec.name.length>0&&spec.model?.name===spec.name&&
    typeof spec.pin==="string"&&/^(?:sha256:)?[a-f0-9]{64}$/i.test(spec.pin)&&spec.model.digest===spec.pin;
}
function versionLabel(pin){
  return "登记版本 "+pin.replace(/^sha256:/i,"").slice(0,12);
}
async function verifiedAnswer(t,suffix="txt"){
  const r=await api("result",{ident:t.id,preview:true});
  if(r?.suffix!==suffix||typeof r.data!=="string")throw Error();
  const bytes=Uint8Array.from(atob(r.data),c=>c.charCodeAt(0));
  if(await digest(bytes)!==t.hash)throw Error();
  const answer=new TextDecoder("utf-8",{fatal:true}).decode(bytes);
  if(!answer.trim())throw Error();
  return answer;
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
function releaseNote(spec){
  return spec.release_after_text===true?" 该任务已请求用完卸载，当前显存请在工作台刷新设备核对。":"";
}
// Reuse the role-filtered diagnostics from this page. A visible conflict
// can rule out an immediate run, but a quiet snapshot never authorizes one.
let deviceRead=null, queuedChecks=[], gpuNotice="", needGpuRead=false;
// A narrower read can discover a hold. Only a full refresh begun after
// that observation can clear it, even if replies arrive out of order.
let observedInstall="", installEpoch=0;
function observeInstall(hold){
  if(!hold||testAccount)return;
  observedInstall=hold;
  ++installEpoch;
  const note=installationNotice();
  gpuNotice=gpuNotice||note;
  $("engineStart").hidden=$("setupStart").hidden=true;
  $("engineState").textContent=note;
  resourceHints();
}
function installationNotice(){
  const hold=observedInstall||taskSnapshot?.install_hold;
  if(testAccount||!hold)return "";
  return hold==="model_install_pending"?
    "模型下载中或结果待核实。请在本机「私人模型许可」核对，勿重复安装。处理后在「任务与成果」点「刷新」。":
    "暂时无法核实模型安装记录。请刷新任务状态，勿重复安装或发送。";
}
function usesGpu(spec){
  // Older task descriptions may omit the lane. Import also reserves it.
  return spec?.lane==="gpu"||["text","embedding","load","unload","image","comfy","import"].includes(spec?.kind);
}
function registeredMinimum(spec){
  return Number.isSafeInteger(spec.minimum)&&spec.minimum>0;
}
function queueVersion(entry){
  const {snap,id,model,spec}=entry;
  if(!model||snap.tasks.filter(t=>t.id===id).length!==1)return "当前无法核对原任务及模型。";
  if(spec.kind!=="unload"&&!registeredMinimum(spec))return "原单最低空闲显存未核实，请核对任务记录。";
  if(!deviceRead)return "模型目录尚未核实。";
  const row=snap.tasks.find(t=>t.id===id);
  if(spec.kind==="unload"){
    // The inference picker excludes held files. Release still requires
    // the original role-scoped grant, exact tag and resident digest.
    const rows=deviceRead.models.filter(m=>m?.name===model.name),m=rows[0];
    if(rows.length!==1||m.digest!==model.digest||!remoteTasks.currentGrant(m))
      return "无法核对原任务的模型版本，不能卸载同名替代版本。";
    if(row.approval_version&&row.approval_version!==(m.approval_version??m.release_version))
      return "原任务的模型许可已变化，请刷新原任务。";
    const live=deviceRead.loaded;
    if(!live||!Object.hasOwn(live,m.name)||live[m.name]?.digest!==model.digest)
      return "未确认原版本以原名称驻留，请刷新设备。不会卸载其他版本。";
    return "";
  }
  if(deviceRead.models?.some(m=>m.name===model.name&&m.digest===model.digest&&m.file_hold))
    return "原模型文件或受管引擎尚未核实。请刷新，保留原任务。";
  const m=models.find(row=>row.name===model.name&&row.digest===model.digest);
  if(!m)return "原任务的模型版本不在当前可用目录中，不能用同名版本替代。";
  if(row.approval_version&&row.approval_version!==m.approval_version)
    return "原任务的模型许可已变化，请刷新原任务。";
  return supports(m,spec.kind==="embedding"?"embedding":"completion")?"":"原版本能力未核实，请选择原模型并核对模型能力。";
}
function constraints(model,minimum,kind){
  if(gpuNotice)return {hold:true,verified:false,message:gpuNotice};
  if(needGpuRead)return {hold:true,verified:false,message:"任务状态已变化，请重新核对设备。"};
  if(kind==="unload")return {hold:false,verified:true,message:"仅卸载原登记版本。"};
  const {gpu,loaded}=deviceRead||{}, parts=[];
  const free=gpu?.status==="ok"&&Array.isArray(gpu.devices)&&gpu.devices.length===1?
    gpu.devices[0]?.memory_free_mib:null;
  const known=Number.isSafeInteger(free)&&free>=0;
  const low=known&&Number.isSafeInteger(minimum)&&minimum>free;
  parts.push(known?"上次刷新空闲 "+free+" MiB"+(low?"，低于 "+minimum+" MiB 门槛。":"。"):
    "单卡可用显存未核实。");
  const entries=loaded&&typeof loaded==="object"&&!Array.isArray(loaded)?Object.entries(loaded):null;
  const usable=entries?.filter(([name,row])=>name.trim()&&typeof row?.digest==="string"&&
    /^(?:sha256:)?[a-f0-9]{64}$/i.test(row.digest));
  const conflict=model&&usable?.some(([name,row])=>name!==model.name||row.digest!==model.digest);
  if(!model)parts.push("原任务版本未核实。");
  else if(conflict)parts.push("另有模型或不同版本驻留，请在工作台核对。不会自动卸载。");
  else if(!entries||entries.length!==usable.length)parts.push("驻留状态未知。");
  else if(entries.length){
    parts.push("可见范围内该版本仍驻留。");
    const bytes=entries[0][1].bytes;
    if(low&&Number.isSafeInteger(bytes)&&bytes>0)
      parts.push("该版本仍占用显存。可等释放后刷新，或在工作台核对卸载。请保留原单。");
  }
  else parts.push("可见范围未见驻留，无法据此确认资源已释放。");
  const verified=known&&!!entries&&entries.length===usable.length;
  // Prewarming also requires a device check at execution.
  // A missing reading after a refresh cannot release a previous hold.
  const needsReading=["text","embedding","load"].includes(kind);
  const pressure=Boolean(low||conflict);
  return {hold:pressure||(needsReading&&!verified),verified,review:verified&&pressure,message:parts.join("")};
}
function conflictHold(id,status){
  const check=remoteTasks.deviceCheck(id,deviceRead);
  if(check==="stale")return "上次遇到资源冲突，请刷新任务和设备后再核对原单。";
  if(check&&!status.verified)return "上次遇到资源冲突，显存或驻留状态未核实。请刷新设备。";
  return "";
}
function memoryReview(box,reading){
  // The original page keeps the draft. Never hand the new tab a question,
  // task ID, project, model, sessionStorage copy or reference to this window.
  const show=reading?.review&&privateComposer&&!checking&&!replyBusy&&!gpuNotice&&!installationNotice();
  box.hidden=!show;
  if(!show){box.replaceChildren();return}
  if(box.childElementCount)return;
  const link=node("a","在新标签页打开工作台");
  link.href="/";
  link.target="_blank";
  link.rel="noopener noreferrer";
  box.append(link,node("small","在「模型管理」核对显存和驻留模型，再回到本页。不会自动卸载或发送。"));
}
function resourceHints(){
  for(const entry of queuedChecks){
    const {spec,model,notice,run,recheck,snap,id}=entry;
    const status=constraints(model,spec.minimum,spec.kind);
    const uncertain=!remoteTasks.canRun(snap,id);
    const reason=queueVersion(entry), conflict=conflictHold(id,status);
    if(entry.review)memoryReview(entry.review,!uncertain&&!reason&&!conflict&&status);
    run.hidden=uncertain||Boolean(reason||conflict)||status.hold;
    recheck.hidden=!run.hidden;
    notice.textContent=uncertain?"执行结果尚未核对，请刷新原任务，勿重复执行。":
      gpuNotice?reason+gpuNotice:
      conflict?(reason+" "+conflict+" 未重发。").trim():
      status.message+reason+(run.hidden?" 请先刷新核对，保留原单，勿重复发送。":" 执行前仍会复查。");
  }
  if(mode==="control")return;
  const m=selectedModel(),info=m&&constraints(m,Number($("memory").value),"text");
  memoryReview($("memoryReview"),m&&!m.file_hold&&info);
  const note=$("resourceNote");
  note.hidden=!info&&!installationNotice();
  note.textContent=info?info.message+(gpuNotice?" 可仅排队，稍后核对原单。":info.hold?
    " 可刷新设备状态，或仅登记任务，稍后从原任务执行。":" 执行前仍会复查。"):installationNotice();
  $("text").textContent=info?.hold?"仅排队 · 文本":mode==="lab"?"文本样本实测":"发送";
  if(mode==="lab")$("embedding").textContent=info?.hold?"仅排队 · 向量":"向量样本对照";
}
const pageSize=50;
let taskView=0,taskPage=0,taskSnapshot=null;
const downloads=new Set();
function clearCards(){
  ++taskView;
  queuedChecks=[];
  $("tasks").replaceChildren();
  for(const url of downloads)URL.revokeObjectURL(url);
  downloads.clear();
}
// Page over the last scoped snapshot. Do not fetch results, refresh the
// engine, search prompt bodies or persist the query when paging.
function changeTaskPage(page){
  if(!taskSnapshot)return;
  taskPage=Math.max(0,page);
  renderTasks(taskSnapshot);
}
function leaveHistory(){
  forgetQuestion();
  catalogHidden=catalogDue=false;
  cardRuns.clear();
  remoteTasks.leave();
  ++refreshSeq;checking=0;replyBusy=false;
  clearCards();
  state=taskSnapshot=null;taskPage=0;needGpuRead=false;
  gpuNotice="";
  $("historyQuery").value="";$("historyTools").hidden=true;
  $("project").replaceChildren();$("model").replaceChildren();
  $("newProject").value="";
  $("enginePanel").hidden=$("officialSetup").hidden=$("replyPanel").hidden=true;
  for(const id of ["historyCount","resources","engineState","setupReceipt","setupStatus",
                    "modelNote","replyStatus","handoffState","checkResult","status"])$(id).textContent="";
  if(setupTimer!==null){clearTimeout(setupTimer);setupTimer=null}
  deviceRead=null;models=[];catalogKnown=false;priorChecks.clear();
  if(mode!=="control"){
    changeScope();drafts.clear();activeProject="";
    if(mode==="chat")$("prompt").value="";
    $("prompt").disabled=true;
    showChoice();
  }
}
function restoreHistory(){
  catalogHidden=catalogDue=false;
  remoteTasks.resume();
  if(mode==="control"){
    // This page resumes the version read only. Let the user request tasks.
    $("status").textContent="原页面已清空，点击刷新重新核对资源和任务。";
    return;
  }
  restoreReceipt();
  refresh().catch(err=>{$("status").textContent=err.message});
}
function renderTasks(snap){
  taskSnapshot=snap;
  if(remoteTasks.observeGrants(snap,models)){
    if(mode==="control")readCatalog(deviceRead);
    else if(deviceRead)readModels(deviceRead);
    else if(selectedModel()&&!remoteTasks.currentGrant(selectedModel()))changeScope();
    enginePanel(null);
  }
  if(mode==="chat"&&!thread.valid(snap))clearTurns("原回答已撤回或无法核实，已清空追问上下文。未发送的内容仍在输入框内。");
  if(recoverable&&!sameQuestion(recoverable))clearQuestion();
  const wasBusy=Boolean(gpuNotice);
  gpuNotice="";
  clearCards();
  const view=taskView,box=$("tasks");
  const query=$("historyQuery").value.trim().toLowerCase();
  const visible=[],tracked=[];
  for(const t of snap.tasks){
    const spec=specOf(t);
    // Use the whole role-filtered snapshot, before search, pagination
    // or kind filtering. Revocation does not establish a stopped engine.
    if(usesGpu(spec)){
      if(t.state==="unknown")gpuNotice="显卡任务尚未确认停止。请在本机核实后刷新任务状态，勿重复发送。";
      else if(t.state==="running"&&!gpuNotice)gpuNotice="显卡正在执行任务。请等待完成后刷新任务状态。";
    }
    if(!spec||(mode!=="control"&&!["text","embedding"].includes(spec.kind)))continue;
    const entry={t,spec};
    if(t.id===pendingReply?.id)tracked.push(entry);
    if(!query||[t.id,spec.name,registeredPin(t,spec)].some(value=>
      typeof value==="string"&&value.toLowerCase().includes(query)))visible.push(entry);
  }
  const installation=installationNotice();
  if(installation){
    gpuNotice=gpuNotice||installation;
    $("engineStart").hidden=$("setupStart").hidden=true;
    $("engineState").textContent=installation;
  }
  if(wasBusy&&!gpuNotice){
    needGpuRead=true;
    deviceRead=null;
  }
  const count=visible.length;
  taskPage=Math.min(taskPage,Math.max(0,Math.ceil(count/pageSize)-1));
  const start=taskPage*pageSize;
  const rows=visible.slice(start,start+pageSize);
  const pinned=tracked.length===1&&!rows.includes(tracked[0])?tracked[0]:null;
  $("historyTools").hidden=false;
  $("historyNewer").disabled=taskPage===0;
  $("historyOlder").disabled=start+pageSize>=count;
  $("historyCount").textContent=(count?"第 "+(start+1)+"–"+(start+rows.length)+" 条，共 "+count+" 条":
    query?"没有匹配的任务":"暂无任务")+(pinned?"，另列正在跟踪的任务":"");
  if(pinned)rows.unshift(pinned);
  for(const entry of rows){
    const {t,spec}=entry,card=node("article","");
    if(entry===pinned)card.append(node("small","正在跟踪的原任务"));
    const engineTask=["text","embedding","load","unload"].includes(spec.kind);
    const model=engineTask&&modelIdentity(t,spec,spec.kind)?spec.model:null;
    card.append(node("h3",spec.kind+" · "+spec.name),
      node("p",t.state+" · "+t.id+(model?" · "+versionLabel(spec.pin):"")));
    if(t.state==="queued"&&!t.revoked&&model&&spec.kind!=="unload"&&registeredMinimum(spec)&&
       snap.tasks.filter(row=>row.id===t.id).length===1)
      card.append(node("p","原单最低空闲显存 "+spec.minimum+" MiB。修改表单不会改变原单。"));
    const hold=remoteTasks.queueNotice(t);
    if(hold)card.append(node("p",hold));
    else if(t.state==="queued"&&!t.revoked&&gpuNotice&&usesGpu(spec)&&!engineTask){
      const recheck=node("button","核对原单与设备");
      bind(recheck,refresh);
      card.append(node("small",gpuNotice),recheck);
    }
    else if(t.state==="queued"&&!t.revoked){
      const run=node("button","执行");
      let entry;
      if(engineTask){
        const notice=node("small",""),recheck=node("button","核对原单与设备");
        bind(recheck,refresh);
        card.append(notice,recheck);
        const review=privateComposer?node("div",""):null;
        if(review){review.className="row memoryReview";review.hidden=true;card.append(review)}
        entry={spec,model,notice,run,recheck,snap,id:t.id,review};
        queuedChecks.push(entry);
      }
      bind(run,async()=>{
        if(!remoteTasks.canRun(snap,t.id))throw Error("请先刷新核对原任务，勿重复执行。");
        if(gpuNotice&&usesGpu(spec))throw Error(gpuNotice);
        const reason=entry&&queueVersion(entry);
        if(reason)throw Error(reason+"未请求执行。");
        const status=entry&&constraints(model,spec.minimum,spec.kind);
        const conflict=entry&&conflictHold(t.id,status);
        if(conflict)throw Error(conflict);
        if(run.hidden||status?.hold)throw Error("请先刷新核对显存和驻留模型，未请求执行。");
        if(view!==taskView||checking)throw Error("任务状态已变化或正在刷新，请核对后再执行。");
        if(pendingReply?.id===t.id){
          if(replyBusy)return;
          if(snap.tasks.filter(row=>row.id===t.id).length!==1||!matchesReceipt(t,spec,pendingReply))
            throw Error("当前无法核对原任务及模型，未请求执行。");
          pendingReply.queueOnly=false;
        }
        const seq=++refreshSeq,page=remoteTasks.epoch;
        let recovered,completed=false;
        cardRuns.add(seq);
        try{
          await api("run",{ident:t.id},snap=>{recovered=snap});
          completed=true;
        }
        catch(error){
          resourceHints();
          if(!recovered||seq!==refreshSeq)throw error;
          state=recovered;renderTasks(recovered);
          if(replyBusy||pendingReply?.id!==t.id)throw error;
          pendingReply.resourceConflict=error.resourceConflict===true;
          await checkPending(recovered,false);
          $("status").textContent=$("replyStatus").textContent;
          return;
        }finally{
          cardRuns.delete(seq);
          // Success gets a full refresh below. On failure let the original
          // receipt finish reconciling before a catalog read advances the view.
          if(!completed&&page===remoteTasks.epoch)checkReturn();
        }
        if(page===remoteTasks.epoch)await refresh();
      });card.append(run);
    }
    if(!t.revoked&&["review","accepted"].includes(t.state)){
      const read=node("button","查看成果"),accept=node("button","保留成果");
      if(engineTask){
        // A re-opened answer belongs to this task alone. The currently
        // selected model, its availability and chat context are unrelated.
        const answer=node("div","");
        const vector=spec.kind==="embedding";
        const unload=spec.kind==="unload";
        const load=spec.kind==="load";
        bind(read,async()=>{
          if(view!==taskView)throw Error("页面已切换，请先刷新任务列表再读取原回答。");
          answer.replaceChildren();
          try{
            if(snap.tasks.filter(item=>item.id===t.id).length!==1||
                t.revoked!==0||!modelIdentity(t,spec,spec.kind)||!/^[a-f0-9]{64}$/.test(t.hash))throw Error();
            const text=await verifiedAnswer(t,vector||unload||load?"json":"txt");
            if(view!==taskView)return;
            if(unload||load){
              const summary=load?loadSummary(text,spec.name,spec.pin):unloadSummary(text,spec.name);
              answer.replaceChildren(node("p",versionLabel(spec.pin)+" · "+summary));
              return;
            }
            const summary=versionLabel(spec.pin)+" · "+(vector?vectorSummary(text,spec.name):"已核对原任务回答。"+releaseNote(spec));
            answer.replaceChildren(node("p",summary),node("pre",text));
          }catch{
            if(view===taskView)answer.replaceChildren(node("p",(load?"预热回执":unload?"卸载回执":vector?"向量样本":"回答")+"未通过核对。可重新读取原任务，请勿重复发送。"));
          }
        });
        card.append(answer);
      }else if(spec.kind==="import"){
        const answer=node("div","");
        card.append(answer);
        bind(read,async()=>{
          if(view!==taskView)return;
          answer.replaceChildren();
          try{
            if(snap.tasks.filter(row=>row.id===t.id).length!==1||t.revoked!==0||
               spec.request!==t.id||spec.project!==t.project)throw Error();
            const text=await verifiedAnswer(t,"json");
            if(view===taskView)answer.replaceChildren(node("p",importSummary(t,spec,text)),node("pre",text));
          }catch{
            if(view===taskView)answer.replaceChildren(node("p","导入回执未通过核对，请重新读取原任务，勿重复提交。"));
          }
        });
      }else bind(read,async()=>{
        if(view!==taskView||snap.tasks.filter(row=>row.id===t.id).length!==1)
          throw Error("请先刷新任务列表再读取原成果。");
        const r=await api("result",{ident:t.id,preview:true});
        if(view!==taskView)return;
        const bytes=Uint8Array.from(atob(r.data),c=>c.charCodeAt(0));
        if(["txt","json"].includes(r.suffix))card.append(node("pre",new TextDecoder().decode(bytes)));
        else{
          const a=node("a","下载成果");
          a.href=URL.createObjectURL(new Blob([bytes]));downloads.add(a.href);
          a.download=t.id+"."+r.suffix;card.append(a);
        }
      });
      bind(accept,async()=>{
        if(view!==taskView||snap.tasks.filter(row=>row.id===t.id).length!==1||
           engineTask&&!model)throw Error("无法核对原任务，请刷新后再保留。");
        await api("decide",{ident:t.id,action:"accept",note:t.hash});await refresh();
      });
      card.append(read);if(t.state==="review")card.append(accept);
    }box.append(card);
  }
  resourceHints();
}
function registeredPin(t,spec){
  return ["text","embedding","load","unload"].includes(spec.kind)&&modelIdentity(t,spec,spec.kind)?
    spec.pin:"";
}
function selectedModel(){return models.find(m=>m.name===$("model").value)}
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
  if(c==="failed")return "能力未核实，暂缓新任务。请先刷新模型列表，再点「核对模型能力」。";
  const hint=!c.includes("completion")?(mode==="lab"?" 可核对向量样本，不能生成文本。":" 不能用于文字对话，请改选文本模型。"):"";
  return "上次引擎报告"+[["completion","文本生成"],["embedding","向量"],["vision","看图"]]
    .filter(([k])=>c.includes(k)).map(([,label])=>label).join("、")+
    (c.includes("vision")?"。当前输入只接收文字，不发送图片或视频。":"。")+hint;
}
// Keep unsent text in this document only. A select's DOM value has already
// changed when onchange runs, so save under the last *displayed* binding.
const drafts=new Map();
let activeProject="",catalogKnown=false,selectionEpoch=0;
function modelKey(m){
  return m?JSON.stringify([m.name,m.digest,m.studio_origin,m.official_source,
    m.official_license,m.official_minimum,m.approval_version,Boolean(m.import_checked)]):"";
}
function rememberDraft(){
  const d=drafts.get(activeProject);
  if(!d)return;
  if(mode==="chat")d.prompt=$("prompt").value;
  if(catalogKnown&&d.choice)d.entries.set(d.choice,{
    source:$("source").value,license:$("license").value,memory:$("memory").value
  });
}
function showRegistration(){
  const m=selectedModel(),d=drafts.get(activeProject);
  const saved=d?.entries.get(modelKey(m));
  const official=Boolean(m?.official_source&&m?.official_license);
  $("source").value=saved?.source??(official?m.official_source:"");
  $("license").value=saved?.license??(official?m.official_license:"");
  $("memory").value=saved?.memory??(official?String(m.official_minimum??4096):"");
  for(const key of ["source","license","memory"])$(key).disabled=!m;
  syncReply();
}
function showChoice(){
  const d=drafts.get(activeProject);
  if(d&&catalogKnown&&d.choice===undefined)
    d.choice=models.length===1&&!d.prompt?modelKey(models[0]):"";
  $("model").value=models.find(m=>modelKey(m)===d?.choice)?.name||"";
  $("model").disabled=!d||!models.length;
  showRegistration();
}
function clearReplyError(){
  // The task list shares this status field. Leave any later warning intact.
  if(replyError&&$("status").textContent===replyError)$("status").textContent="";
  replyError="";
}
function changeScope(){
  ++selectionEpoch;
  clearReplyError();
  if(mode==="chat")clearTurns();
}
function selectProject(){
  const id=$("project").value;
  if(id===activeProject)return;
  forgetQuestion();
  rememberDraft();
  changeScope();
  activeProject=id;
  if(id&&!drafts.has(id))drafts.set(id,{prompt:"",entries:new Map()});
  if(mode==="chat")$("prompt").value=drafts.get(id)?.prompt||"";
  $("prompt").disabled=!id;
  showChoice();
}
function selectModel(){
  rememberDraft();
  changeScope();
  const d=drafts.get(activeProject);
  if(d)d.choice=modelKey(selectedModel());
  showRegistration();
}
function readCatalog(info){
  catalogKnown=Array.isArray(info?.models);
  deviceRead=catalogKnown?info:null;
  if(deviceRead)needGpuRead=false;
  const rows=catalogKnown?info.models:[];
  remoteTasks.observeGrants(taskSnapshot,rows);
  models=rows.filter(m=>typeof m?.name==="string"&&m.name.trim()&&remoteTasks.currentGrant(m)&&m.studio_origin!=="unverified"&&
    typeof m.digest==="string"&&/^(?:sha256:)?[a-f0-9]{64}$/i.test(m.digest)&&
    rows.filter(other=>other?.name===m.name).length===1);
}
function readModels(info){
  rememberDraft();
  for(const m of models){
    const c=reported.get(m);
    if(c!==undefined)priorChecks.set(modelKey(m),c==="reading"?"failed":c);
  }
  readCatalog(info);
  const select=$("model");
  let changed=false;
  if(catalogKnown){
    for(const m of models){
      const c=priorChecks.get(modelKey(m));
      if(c!==undefined)reported.set(m,c);
    }
    priorChecks.clear();
    const keys=new Set(models.map(modelKey));
    for(const [id,d] of drafts){
      for(const k of d.entries.keys())if(!keys.has(k))d.entries.delete(k);
      if(d.choice&&!keys.has(d.choice)){
        d.choice="";
        if(id===activeProject){changed=true;changeScope()}
      }
    }
  }else{
    // A failed read cannot confirm revocation or authorize another send.
    ++selectionEpoch;
    if(mode==="chat"){
      // Keep a previously verified reply readable. Continue tracking its
      // receipts for withdrawal, but never restore follow-up on reconnect.
      thread.reset(true);
      $("follow").checked=false;$("follow").disabled=true;
      if(!$("forget").disabled){
        $("contextNotice").textContent="以上回答仅供查看。模型目录未核实，追问上下文已清空。";
        $("contextNotice").hidden=false;
      }
    }
  }
  select.replaceChildren(new Option(models.length?"选择模型":"暂无可选模型",""),
    ...models.map(m=>new Option(m.label||m.name,m.name)));
  showChoice();
  const e=info?.engine;
  $("modelNote").textContent=!catalogKnown?"未确认模型目录，请刷新后再发送。":
    (changed?"原选择当前不可用，请重新选择。":"")+"当前可选 "+models.length+" 个模型。"+
    (info.models.some(m=>!remoteTasks.currentGrant(m))?"模型许可已变化或版本未核实。请刷新模型列表并重新选择。":
      info.models.some(m=>m?.file_hold)?"原模型文件或受管引擎尚未核实。请刷新模型列表，无需重新授权。":
      !testAccount&&e?.catalog_incomplete?inventoryHold:
      e?.unconfirmed?"有已获许可的模型尚未核实安装记录。请刷新模型列表。":
      !testAccount&&e?.available>e?.approved?"有本机模型未获准在此使用。请在本机工作台核对「私人模型许可」后刷新，勿重复下载。":"");
}
// A tab may stay open while the owner changes the catalog elsewhere. Read
// only the role-filtered device report. Never poll, start or re-send a task.
function checkReturn(){
  if(!catalogDue||catalogHidden||checking||replyBusy||cardRuns.size||!state)return;
  catalogDue=false;
  refresh(true).catch(()=>{});
}
async function refresh(catalogOnly=false){
  if(catalogOnly&&cardRuns.size){catalogDue=true;return}
  if(!catalogOnly)catalogDue=false;
  const seq=++refreshSeq;
  deviceRead=null;
  if(mode!=="control"){checking=seq;syncReply()}
  else resourceHints();
  try{
    if(!catalogOnly)return await loadPage(seq);
    $("modelNote").textContent="正在核对可选模型和许可…";
    let info;
    try{info=await api("diagnostics")}
    catch(e){
      if(seq===refreshSeq){readModels(null);enginePanel(null)}
      throw e;
    }
    if(seq!==refreshSeq)return;
    observeInstall(info?.install_hold);
    readModels(info);enginePanel(info?.engine);
  }finally{if(checking===seq){checking=0;syncReply();checkReturn()}}
}
async function loadPage(seq){
  const epoch=installEpoch;
  // Device or project panel failures must not prevent receipt reconciliation.
  if(mode==="control")updateStatus().catch(()=>{});
  if(mode==="control" && testAccount){
    const s=await api("handoffStatus");
    $("check").hidden=Boolean(s.checked_at);
    $("handoffState").textContent=(s.checked_at ? "本次会话验收通过 · 回执 "+s.receipt+" · "+new Date(s.checked_at*1000).toLocaleString() : "已登录 · 本次会话尚未验收")+
      "。会话最晚于 "+new Date(s.expires*1000).toLocaleString()+" 结束。";
  }
  const control=mode==="control";
  if(control)$("resources").textContent="正在核对当前账号可见的资源，尚未确认驻留与可用显存。";
  const readAfter=!control||Boolean(gpuNotice);
  let info=readAfter?null:await api("diagnostics");
  if(seq===refreshSeq)observeInstall(info?.install_hold);
  let snap;
  try{snap=await api("snapshot")}
  catch(e){if(!control&&seq===refreshSeq){clearQuestion();readModels(null)}throw e}
  if(seq!==refreshSeq)return;
  if(!readAfter)readCatalog(info);
  if(epoch===installEpoch)observedInstall="";
  state=snap;renderTasks(state);
  const old=$("project").value, projects=state.projects.filter(p=>!p.closed);
  $("project").replaceChildren(...projects.map(p=>new Option(p.title,p.id)));
  if(old)$("project").value=projects.some(p=>p.id===old)?old:"";
  if(!control){
    selectProject();
    const open=new Set(projects.map(p=>p.id));
    for(const id of drafts.keys())if(!open.has(id))drafts.delete(id);
  }
  if(pendingReply&&!replyBusy)await checkPending(snap,false);
  if(readAfter){
    try{info=await api("diagnostics")}
    catch(e){if(seq===refreshSeq&&!control)readModels(null);throw e}
    if(seq!==refreshSeq)return;
    observeInstall(info?.install_hold);
    if(control){readCatalog(info);resourceHints()}
    else readModels(info);
  }
  enginePanel(info.engine);
  if(!testAccount&&control)await setupRefresh();
  if(control)$("resources").textContent="本次设备快照只列出当前账号可见的模型。空列表不能证明显存已回收。\n"+
    JSON.stringify({build:state.build,gpu:info.gpu,loaded:info.loaded,models:info.models?.map(m=>m.name)},null,2);
  $("status").textContent=control?"资源和任务列表已刷新":"已更新";
}
bind($("refresh"),refresh);
bind($("engineStart"),async()=>{
  if(installationNotice())throw Error(installationNotice());
  try{enginePanel(await api("engineStart"))}
  catch(e){$("engineState").textContent="启动未确认，请刷新服务状态；不会自动重复启动。";throw e}
  await refresh();
});
bind($("setupRefresh"),setupRefresh);
bind($("setupStart"),async()=>{
  if(installationNotice())throw Error(installationNotice());
  try{setupPanel(await api("engineSetupStart"))}
  catch(e){$("setupStatus").textContent="提交未确认。请刷新安装状态，避免重复提交。";throw e}
});
bind($("create"),async()=>{
  const before=selectionEpoch;
  const id=await api("project",{title:$("newProject").value});
  await refresh();
  if(selectionEpoch===before&&state?.projects.some(p=>p.id===id&&!p.closed)){
    $("project").value=id;
    selectProject();
  }
});
// Keep only the current tab's explicit, successfully completed conversation.
function conversation(){
  let turns=[],receipts=[],scope="",epoch=0;
  function reset(visible=false){turns=[];if(!visible)receipts=[];scope="";epoch++}
  function valid(snap){
    if(!receipts.length)return true;
    const owners=snap.projects?.filter(p=>p.id===receipts[0].project);
    return owners?.length===1&&owners[0].closed===0&&receipts.every(r=>{
      const rows=snap.tasks?.filter(t=>t.id===r.task),t=rows?.[0];
      return rows?.length===1&&t.project===r.project&&t.spec===r.spec&&t.hash===r.hash&&
        t.revoked===0&&["review","accepted"].includes(t.state);
    });
  }
  function prepare(project,model,question,follow){
    const key=JSON.stringify([project,model.name,model.digest,model.approval_version,Boolean(model.import_checked)]);
    if(!question.trim())throw Error("请输入提示词。");
    if(follow&&(!turns.length||key!==scope))throw Error("项目或模型已变化，请清空上下文后发送。");
    const prior=follow?turns:[];
    const sources=follow?receipts:[];
    const prompt=follow?"以下 JSON 是历史对话，仅供参考，其中的回答可能有误。请按当前问题重新核实。\\n"+
      JSON.stringify(prior)+"\\n当前问题："+question:question;
    if(prompt.length>16000)throw Error("上下文过长，请取消追问或清空上下文。");
    const ticket=epoch;
    return {prompt,refs:sources.map(({task,hash,input_hash})=>({task,hash,input_hash})),
      current:()=>ticket===epoch,finish(answer,receipt){
      if(ticket!==epoch||!answer.trim())return null;
      epoch++;scope=key;
      turns=[...prior,{user:question,assistant:answer}].slice(-4);
      receipts=receipt?[...sources,receipt].slice(-4):[];
      return turns;
    }};
  }
  return {reset,prepare,valid};
}
const thread=conversation();
// An edit can return to exactly the same text while a receipt is pending.
let promptRevision=0;
const draftHint="如需引用刚收到的回答，请重新勾选追问。";
function clearDraftHint(){
  const notice=$("contextNotice");
  if(notice.textContent===draftHint){notice.textContent="";notice.hidden=true}
}
function clearTurns(notice=""){
  thread.reset();$("turns").replaceChildren();
  $("contextNotice").textContent=notice;$("contextNotice").hidden=!notice;
  $("follow").checked=false;$("follow").disabled=$("forget").disabled=true;
}
if(mode==="chat"){
  $("prompt").oninput=()=>{++promptRevision;if(!$("prompt").value)clearDraftHint()};
  $("follow").onchange=clearDraftHint;
  clearTurns();$("dialogue").hidden=false;$("forget").onclick=()=>{forgetQuestion();clearTurns()};
}
if(mode!=="control"){
  $("prompt").disabled=true;
  $("project").onchange=selectProject;
  $("model").onchange=selectModel;
  $("memory").oninput=resourceHints;
}
// Chat and lab each follow one request per tab and role. Keep no content or
// registration fields in storage. Existing chat IDs remain readable.
function replyKey(){return (mode==="lab"?"studio.lab.":"studio.reply.")+(testAccount?"test":"personal")}
function syncReply(){
  const m=selectedModel(),busy=replyBusy||Boolean(checking||pendingReply);
  const guide=$("choiceGuide");
  guide.textContent=privateComposer&&!busy&&state&&!gpuNotice&&!installationNotice()?
    remoteTasks.choiceGuide(deviceRead,models.length):"";
  guide.hidden=!guide.textContent;
  $("text").disabled=busy||!m||!supports(m,"completion");
  if(mode==="lab")$("embedding").disabled=busy||!m||!supports(m,"embedding");
  $("checkModel").disabled=!m||replyBusy||Boolean(checking)||reported.get(m)==="reading";
  $("reloadModels").disabled=replyBusy||Boolean(checking);
  $("modelAbilities").textContent=m?capabilityLabel(m):"";
  resourceHints();
  $("checkReply").hidden=$("leaveReply").hidden=!pendingReply||replyBusy;
  $("checkReply").disabled=Boolean(checking);
  $("recoverQuestion").disabled=busy;
}
$("checkModel").onclick=async()=>{
  const m=selectedModel();
  if(!m||$("checkModel").disabled)return;
  reported.set(m,"reading");syncReply();
  try{
    const meta=await api("describe",{kind:"text",name:m.name,pin:m.digest,
      ...(!testAccount&&m.approval_version?{approval_version:m.approval_version}:{})});
    reported.set(m,capabilities(m,meta));
  }catch{reported.set(m,"failed")}
  finally{syncReply()}
};
function replyNote(note,finished=false,label="原任务"){
  $("replyPanel").hidden=false;
  $("replyStatus").textContent=label+" "+pendingReply.id+" · "+note;
  if(finished){
    try{
      const stored=sessionStorage.getItem(replyKey());
      if(stored===receiptValue(pendingReply))sessionStorage.removeItem(replyKey());
    }catch{}
    pendingReply=null;
  }
  syncReply();
}
function currentTurn(p){
  const m=selectedModel();
  return p.turn?.current()&&p.project===$("project").value&&modelKey(p.model)===modelKey(m);
}
function failureMessage(snap,id){
  const failed=snap.events?.find(e=>e.task===id&&e.action==="failed");
  if(failed?.note==="发送前复核未通过，未发送问题。请核对模型版本、资源与许可。")return failed.note;
  const safe=/^生成已结束，(?:达到长度限制，未收取截断文本|结束原因缺失或不支持，未收取文本|未返回有效正文)(?:（生成 \d{1,10} token）)?$/u;
  return typeof failed?.note==="string"&&safe.test(failed.note)?failed.note:"执行失败，请核对任务记录。";
}
function matchesReceipt(t,spec,p){
  if(p.turn){
    const bound=spec?.model?.chat_receipts,refs=p.turn.refs;
    if(!refs.length&&bound!==undefined)return false;
    if(refs.length&&(bound?.version!==1||bound.role!==(testAccount?"test":"personal")||
        !Array.isArray(bound.turns)||bound.turns.length!==refs.length||refs.some((r,i)=>
          r.task!==bound.turns[i]?.task||r.hash!==bound.turns[i]?.hash||
          r.input_hash!==bound.turns[i]?.input_hash)))return false;
  }
  if(p.model?.import_checked){
    const grant=spec?.model?.import_grant;
    if(!spec?.model?.import_receipt||grant?.role!==(testAccount?"test":"personal")||
       typeof grant.version!=="string"||!/^[a-f0-9]{64}$/.test(grant.version)||
       (!testAccount&&grant.version!==(p.model.approval_version??p.version)))return false;
  }
  return t&&[0,1].includes(t.revoked)&&modelIdentity(t,spec,p.kind)&&
    (!p.project||spec.project===p.project)&&(!p.model||(spec.name===p.model.name&&
      spec.pin===p.model.digest&&spec.input_hash===p.hash));
}
// One in-memory question only. The submitted prompt can include earlier
// answers, so never reconstruct it from task input or retain the turn.
let recoverable=null;
function clearQuestion(){
  recoverable=null;
  $("questionRecovery").hidden=$("questionPreview").hidden=$("questionConflict").hidden=true;
  $("questionPreview").textContent="";
}
function forgetQuestion(){
  clearQuestion();
  // Keep the pending identity checks, not the question or conversation.
  if(pendingReply){delete pendingReply.prompt;delete pendingReply.turn}
}
function sameQuestion(q){
  if(!q||mode!=="chat"||testAccount||q.project!==activeProject||
     q.project!==$("project").value||!drafts.has(q.project)||!taskSnapshot)return false;
  const owners=taskSnapshot.projects.filter(row=>row.id===q.project);
  const rows=taskSnapshot.tasks.filter(row=>row.id===q.id), t=rows[0];
  return owners.length===1&&owners[0].closed===0&&rows.length===1&&
    t.state==="queued"&&t.revoked===0&&t.run_hold==="grant_changed"&&
    t.approval_version===q.version&&matchesReceipt(t,specOf(t),q);
}
function offerQuestion(p){
  if(mode!=="chat"||p.kind!=="text"||!p.prompt?.trim()||!p.hash)return;
  const {name,digest,approval_version:version}=p.model;
  const q={id:p.id,project:p.project,kind:p.kind,hash:p.hash,
    model:{name,digest,import_checked:p.model.import_checked},version,prompt:p.prompt};
  if(!sameQuestion(q))return;
  recoverable=q;
  $("questionRecovery").hidden=false;
}
$("dismissQuestion").onclick=clearQuestion;
$("recoverQuestion").onclick=()=>{
  if(replyBusy||pendingReply||checking)return;
  const q=recoverable;
  if(!sameQuestion(q)){clearQuestion();return}
  const input=$("prompt");
  if(input.value&&input.value!==q.prompt){
    $("questionPreview").textContent=q.prompt;
    $("questionPreview").hidden=$("questionConflict").hidden=false;
    return;
  }
  const d=drafts.get(q.project);
  changeScope();
  d.choice="";
  d.prompt=input.value=q.prompt;
  clearQuestion();showChoice();
  $("replyStatus").textContent="已取回本次问题。请重新选择模型并核对许可。原任务不变，未发送。";
  input.focus?.();
};
async function checkPending(snap,read=true){
  const p=pendingReply,page=remoteTasks.epoch;
  if(!p)return;
  const rows=snap.tasks.filter(row=>row.id===p.id);
  const t=rows.length===1?rows[0]:null,spec=t&&specOf(t);
  if(!matchesReceipt(t,spec,p)){
    replyNote("当前无法核对原任务及模型，勿重复发送。");return;
  }
  if(t.revoked!==0||["cancelled","abandoned"].includes(t.state)){
    replyNote("已取消或撤回，不再读取。",true);return;
  }
  if(t.state==="failed"){replyNote(failureMessage(snap,t.id),true);return}
  const hold=remoteTasks.queueNotice(t);
  if(hold){
    if(t.run_hold==="grant_changed"&&remoteTasks.retireQueuedGrant(t,p.model?.approval_version)){
      offerQuestion(p);
      if(deviceRead)readModels(deviceRead);
      else if(mode==="chat"&&drafts.get(activeProject)?.choice===modelKey(p.model)){
        // The receipt is definitive even if the next catalog read fails.
        changeScope();
      }
    }
    if(t.run_hold==="context_changed"&&p.turn?.refs.length&&currentTurn(p))clearTurns(hold);
    replyNote(hold,["grant_changed","owner_only","original_role","context_changed"].includes(t.run_hold));return;
  }
  if(!["review","accepted"].includes(t.state)){
    const message={queued:p.resourceConflict||remoteTasks.deviceCheck(t.id,deviceRead)?
        "仍在排队。上次请求遇到资源冲突，具体原因未确认。刷新后请核对原单和设备状态，勿重复发送。":
        p.queueOnly?"已登记排队，本页未请求执行。请刷新核对原单和设备状态。":
        "仍在排队。请先核对原任务和资源状态。",
      running:"执行中。稍后只核对原任务，请勿重复发送。",
      unknown:"执行结果未知，需在本机核实是否已停止。请勿重复执行。"};
    replyNote(message[t.state]||"状态未确认，未重发。");return;
  }
  if(mode==="lab"){
    replyNote("样本任务已完成。请在原任务中点「查看成果」核对结果。",true);
    return;
  }
  const manual="已完成，页面或对话已切换。请在原任务中点「查看成果」。";
  const projects=snap.projects?.filter(row=>row.id===p.project);
  if(!currentTurn(p)||projects?.length!==1||projects[0].closed!==0){replyNote(manual,true);return}
  if(!read){replyNote("已完成，点「只核对原任务」读取回答。");return}
  try{
    const view=taskView,seq=refreshSeq;
    const answer=await verifiedAnswer(t);
    if(page!==remoteTasks.epoch)return;
    if(view!==taskView||seq!==refreshSeq||checking){
      replyNote("读取期间任务状态发生变化，未采用回答。请只核对原任务。");return;
    }
    if(!currentTurn(p)){replyNote(manual,true);return}
    const turns=p.turn.finish(answer,{task:t.id,project:t.project,hash:t.hash,spec:t.spec,input_hash:spec.input_hash});
    $("contextNotice").textContent="";$("contextNotice").hidden=true;
    $("turns").replaceChildren(...turns.flatMap(turn=>[node("strong","你"),node("pre",turn.user),
      node("strong",(p.model.label||p.model.name)+" · "+versionLabel(spec.pin)),node("pre",turn.assistant)]));
    $("follow").disabled=$("forget").disabled=false;
    const edited=promptRevision!==p.revision||$("prompt").value!==p.prompt;
    if(!edited)$("prompt").value="";
    // A choice made against the previous answer must not attach a newly
    // displayed conversation to a draft composed while waiting.
    if(edited||!p.turn.refs.length)$("follow").checked=false;
    const note=edited&&$("prompt").value?"已保留新草稿。":"";
    if(note){$("contextNotice").textContent=draftHint;$("contextNotice").hidden=false}
    replyNote("已核对回答，请决定是否保留。"+note+releaseNote(spec),true);
  }catch{if(page===remoteTasks.epoch)replyNote("已完成，回答回读或核验未通过。可只核对原任务，无需重发。")}
}
async function readPending(snapshot){
  const seq=refreshSeq;
  if(checking){replyNote("正在更新任务列表，请稍后只核对原任务。");return}
  const snap=snapshot||await api("snapshot");
  if(seq!==refreshSeq){replyNote("任务列表已更新，请只核对原任务。");return}
  renderTasks(snap);
  await checkPending(snap);
}
async function withReply(fn){
  if(replyBusy||checking)return;
  const page=remoteTasks.epoch;
  clearReplyError();
  replyBusy=true;syncReply();
  try{await fn()}
  catch(e){
    if(page!==remoteTasks.epoch)return;
    if(pendingReply)replyNote("暂时无法确认结果，请只核对原任务，勿重复发送。");
    else{
      replyError=e.message;
      $("status").textContent=replyError;
    }
  }finally{if(page===remoteTasks.epoch){replyBusy=false;syncReply();checkReturn()}}
}
function receiptValue(p){return mode==="lab"?[p.id,p.project,p.kind].join("."):p.id}
function restoreReceipt(){
  try{
    const stored=sessionStorage.getItem(replyKey());
    if(stored===null&&!pendingReply?.memoryOnly)pendingReply=null;
    if(!pendingReply||stored!==receiptValue(pendingReply)){
      if(mode==="lab"){
        const match=/^([a-f0-9]{32})\.([a-f0-9]{32})\.(text|embedding)$/.exec(stored);
        if(match)pendingReply={id:match[1],project:match[2],kind:match[3]};
      }else if(/^[a-f0-9]{32}$/.test(stored))pendingReply={id:stored,kind:"text"};
    }
  }catch{}
  if(pendingReply)replyNote("正在核对原任务状态，未重新发送。");
}
function initReceipts(){
  restoreReceipt();
  for(const kind of mode==="lab"?["text","embedding"]:["text"]){
    $(kind).onclick=()=>withReply(()=>pendingReply?readPending():submit(kind));
  }
  $("checkReply").onclick=()=>pendingReply&&withReply(()=>readPending());
  $("leaveReply").onclick=()=>{
    if(pendingReply&&!replyBusy)replyNote("已结束本页跟踪。原任务仍保留，未取消或重发。",true);
  };
}
async function submit(kind){
  const page=remoteTasks.epoch;
  const model=selectedModel(),project=$("project").value,epoch=selectionEpoch,seq=refreshSeq;
  if(!supports(model,kind==="embedding"?"embedding":"completion"))
    throw Error("未核实这项模型能力，未提交。");
  if(!model||!project||project!==activeProject||drafts.get(project)?.choice!==modelKey(model)||
    !$("source").value.trim()||!$("license").value.trim())throw Error("请选择项目和已批准模型，核实来源与许可。");
  const prompt=kind==="embedding"?"":mode==="lab"?sample:$("prompt").value;
  const follow=mode==="chat"&&$("follow").checked;
  const turn=mode==="chat"?thread.prepare(project,model,prompt,follow):null;
  const raw=new TextEncoder().encode(turn?turn.prompt:prompt);let binary="";for(let i=0;i<raw.length;i+=16384)binary+=String.fromCharCode(...raw.subarray(i,i+16384));
  const minimum=Number($("memory").value);
  if(!Number.isSafeInteger(minimum)||minimum<1||minimum>100000)throw Error("请核对最低空闲显存（MiB）。");
  const queueOnly=constraints(model,minimum,kind).hold;
  const request=crypto.randomUUID().replaceAll("-","");
  const args={project,request,kind,data:btoa(binary),name:model.name,pin:model.digest,minimum,source:$("source").value,license_note:$("license").value};
  if(!testAccount&&model.approval_version)args.approval_version=model.approval_version;
  const current=()=>!checking&&seq===refreshSeq&&epoch===selectionEpoch&&
    project===$("project").value&&modelKey(model)===modelKey(selectedModel())&&(!turn||turn.current());
  const revision=promptRevision;
  const unchanged=()=>current()&&$("source").value===args.source&&$("license").value===args.license_note&&
    Number($("memory").value)===minimum&&(!turn||(revision===promptRevision&&
      $("follow").checked===follow&&$("prompt").value===prompt));
  const p={id:request,project,kind,model,prompt,turn,revision,queueOnly,hash:await digest(raw)};
  if(follow){
    if(!unchanged()||!turn.refs.length)throw Error("追问内容或选择已变化，未提交。");
    let snapshot;
    try{snapshot=await api("snapshot")}
    catch{throw Error("未能核实原回答，本次追问未提交。请刷新任务后再试。")}
    if(!unchanged())throw Error("追问内容或选择已变化，未提交。");
    state=snapshot;renderTasks(snapshot);
    if(!unchanged())throw Error("原回答已撤回或无法核实，本次追问未提交。");
    args.chat_receipts=turn.refs;
  }
  if(!unchanged())throw Error("输入、登记条件或任务列表已变化，未提交。请核对后再发送。");
  if(state?.tasks?.some(t=>t.id===request)||remoteTasks.hasPending(request))
    throw Error("任务编号冲突，未提交。请核对原任务。");
  clearQuestion();
  if(mode==="chat")clearDraftHint();
  pendingReply=p;
  try{sessionStorage.setItem(replyKey(),receiptValue(p))}catch{p.memoryOnly=true}
  replyNote("正在登记，请勿重复提交。");
  let recovered;
  const reconcile=snap=>{recovered=snap};
  try{
    const id=await api("submit",args,reconcile);
    if(id!==p.id){replyNote("登记回执不符，未请求执行。请核对原任务。");return}
    if(!unchanged()){
      p.queueOnly=true;
      replyNote("已登记，输入、登记条件或任务列表已变化，未请求执行。请核对原任务。");return;
    }
    if(queueOnly||gpuNotice){
      p.queueOnly=true;
      replyNote("已登记排队，未请求执行。刷新后请核对原任务。");
    }
    else{
      replyNote(kind==="embedding"?"等待向量样本结果，请勿重复提交。":"等待 "+(model.label||model.name)+" 回答，请勿重复发送。");
      await api("run",{ident:id},reconcile);
    }
  }catch(e){
    if(page!==remoteTasks.epoch)return;
    if(e.modelNotRegistered&&pendingReply===p){
      // Invalidate only this observation. A newer scan owns different rows.
      if(deviceRead&&models.includes(model)){
        readModels({...deviceRead,models:deviceRead.models.filter(m=>m!==model),catalog_incomplete:true});
        enginePanel(null);
        resourceHints();
      }
      replyNote(e.message,true,"本次请求");
      return;
    }
    if(remoteTasks.isChatRefusal(e)&&pendingReply===p){
      const same=currentTurn(p);
      replyNote(e.message,true,"本次请求");
      if(same)clearTurns("原回答已撤回，已清空追问上下文。");
      // Retire stale result cards, never the model or its permissions.
      // A late refusal must not replace a newer task list or project.
      if(same&&seq===refreshSeq&&!checking){
        clearCards();taskSnapshot=null;$("historyTools").hidden=true;
        try{
          const snapshot=await api("snapshot");
          if(seq===refreshSeq&&page===remoteTasks.epoch&&!checking){
            state=snapshot;renderTasks(snapshot);
          }
        }catch{
          if(seq===refreshSeq&&page===remoteTasks.epoch)
            $("status").textContent="任务列表暂未更新，请刷新核对。";
        }
      }
      return;
    }
    if(remoteTasks.isRefusal(e)&&pendingReply===p){
      replyNote(e.message,true,"本次请求");
      readModels(deviceRead);
      if(deviceRead?.models?.some(m=>!remoteTasks.currentGrant(m)))enginePanel(null);
      return;
    }
    p.resourceConflict=e.resourceConflict===true;
    if(!recovered){replyNote(e.message+" 请只核对原任务。");return}
  }
  await readPending(seq===refreshSeq?recovered:null);
}
function stagePanel(){
  const button=$("stage"), note=$("stageNote"), dismiss=$("dismissStage");
  const slot="studio.release."+(testAccount?"test":"personal");
  // An acknowledged upload is no longer an unknown write, but its final
  // outcome can change. Remember one exact ID, never a result or payload.
  const follow=slot+".follow";
  let watched=null, persisted=false;
  let target=null, requested=null, latest=null, busy=false, saved=false;
  // Another document in this tab may have staged while this one was cached.
  function syncTarget(){
    try{
      const id=sessionStorage.getItem(slot);
      if(releaseId(id)){target=id;saved=true}
      else if(saved&&id==null){target=null;saved=false}
      // A failed storage write can leave an older ID there. Keep the
      // newly acknowledged ID in memory rather than reviving that one.
      if(!watched||persisted){
        const prior=sessionStorage.getItem(follow);
        if(releaseId(prior)){watched=prior;persisted=true}
        else if(prior==null){watched=null;persisted=false}
      }
    }catch{}
  }
  function track(id){
    watched=id;persisted=false;
    try{
      sessionStorage.setItem(follow,id);
      persisted=sessionStorage.getItem(follow)===id;
    }catch{}
  }
  function remember(id){
    const old=target;
    target=id;saved=false;
    try{
      if(id){sessionStorage.setItem(slot,id);saved=true}
      else if(sessionStorage.getItem(slot)===old)sessionStorage.removeItem(slot);
    }catch{}
  }
  function message(text,resolved=false){
    note.className=resolved?"":"held";
    note.textContent=text;
    note.hidden=!text;
  }
  function show(s){
    syncTarget();
    // A status read started before a different submission cannot confirm it.
    if(!s)requested=target;
    if(target&&target!==requested)s=null;
    latest=s;
    dismiss.hidden=true;
    if(target){
      const receipt=s&&!busy&&releaseOutcome(s,target);
      if(receipt&&!receipt.uncertain){
        track(target);
        // Keep the submission ID until the follow-up ID survives a read.
        // Otherwise reloading after a failed write can revive an old receipt.
        if(persisted)remember(null);
        else message("目标版本  "+target+"\n"+receipt.text+"。无需重复暂存。"+
          (saved?"无法保存提示，已保留原编号，请刷新版本状态继续核对。":
            "当前标签无法保存提示，关闭前请核对。"));
      }else{
        message("目标版本  "+target+"\n"+(receipt?.text||"暂存结果未确认，请仅核对版本状态")+"，勿重复提交。"+
          (saved?"":"当前标签无法保存提示，关闭前请核对。"));
        dismiss.hidden=busy||!s||!!receipt?.uncertain;
      }
    }
    if(!target){
      if(watched){
        const result=s&&releaseOutcome(s,watched);
        const detail=s?(result?.text||unseenRelease):"本次结果未核实，请仅核对版本状态";
        message("目标版本  "+watched+"\n"+detail+"。无需重复暂存。"+
          (persisted?"":"当前标签无法保存提示，关闭前请核对。"),!!result?.matched);
      }else message("");
    }
    button.disabled=busy||!!target||!s?.trusted;
  }
  dismiss.onclick=()=>{
    if(!target||busy)return;
    const displayed=target;
    syncTarget();
    if(target!==displayed){show(null);return}
    if(!latest||dismiss.hidden)return;
    remember(null);
    show(latest);
  };
  async function encoded(f){
    const raw=new Uint8Array(await f.arrayBuffer());
    let value="";
    for(let i=0;i<raw.length;i+=32768)value+=String.fromCharCode(...raw.subarray(i,i+32768));
    return btoa(value);
  }
  button.onclick=async()=>{
    syncTarget();
    if(target&&!busy){show(latest);return}
    if(busy||target||!latest?.trusted)return;
    const read=releaseRead;
    button.disabled=busy=true;
    let payload;
    try{
      const files=["manifest","signature","archive"].map(id=>$(id).files[0]);
      if(files.some(f=>!f)||files[0].size>16384||files[1].size!==64||files[2].size>8*1024*1024)throw Error();
      const manifest=JSON.parse(await files[0].text());
      if(!releaseId(manifest.commit))throw Error();
      payload={manifest,signature:await encoded(files[1]),archive:await encoded(files[2])};
    }catch{
      busy=false;
      show(latest);
      message("发布包读取失败，请核对清单、签名与压缩包。未发送。");
      return;
    }
    syncTarget();
    if(target){busy=false;show(latest);return}
    const commit=payload.manifest.commit;
    const known=latest&&releaseOutcome(latest,commit);
    if(read!==releaseRead||!latest?.trusted||known||watched===commit){
      busy=false;
      show(latest);
      if(watched!==commit)message(known?"所选版本  "+commit+"\n"+known.text+"。未重复提交。":"请重新核对版本状态。未发送。");
      return;
    }
    ++releaseRead;
    remember(commit);
    show(null);
    $("releaseStatus").textContent="正在暂存，尚未核实结果。";
    try{
      await api("updateStage",payload);
    }catch{
      busy=false;
      ++releaseRead;
      show(null);
      $("releaseStatus").textContent="未收到有效暂存回执，请仅核对版本状态。";
      return;
    }
    busy=false;
    // Even a successful write response can describe an older, superseded slot.
    await updateStatus().catch(()=>{});
  };
  return {show};
}
const role=document.querySelector('meta[name="remote-role"]').content;
const testAccount=role==="test",privateComposer=role==="personal"&&(mode==="chat"||mode==="lab");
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
    if(ident!==tag)throw Error("登记回执不符，未请求执行。请核对原测试任务。");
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
// Capture the route once. Changing the fragment cannot turn a minimal
// status-only document into a full task history (or skip its cleanup).
const statusOnly=mode==="control"&&location.hash==="#ship-status";
globalThis.addEventListener?.("pagehide",()=>{
  if(!statusOnly)leaveHistory();
  if(mode==="control"){
    releaseHidden=true;
    ++releaseRead;
    stageView?.show(null);
    $("releaseStatus").textContent="返回后重新核对版本。";
  }
});
globalThis.addEventListener?.("pageshow",event=>{
  if(!event.persisted)return;
  if(!statusOnly)restoreHistory();
  if(mode==="control"){
    releaseHidden=false;
    if(stageView)updateStatus().catch(()=>{});
    else $("checkRelease").onclick();
  }
});
if(statusOnly){
  // Read-only landing view. Do not load the normal project or device panels.
  const heading=$("heading"), report=$("releaseStatus"), check=$("checkRelease"), status=$("status");
  heading.textContent="工作室版本核对";
  const lookup=$("releaseLookup"), field=$("releaseTarget");
  lookup.hidden=false;
  document.querySelector("main").replaceChildren(heading,lookup,check,report,status);
  field.oninput=()=>{
    ++releaseRead;
    status.textContent="";
    report.textContent="目标已更改，请重新核对版本状态。";
    report.className="held";
  };
  check.onclick=async()=>{
    const wanted=field.value.trim();
    if(wanted&&!releaseId(wanted)){
      ++releaseRead;
      status.textContent="";
      report.className="held";
      report.textContent="请输入完整的 40 位小写十六进制版本号。未发送查询。";
      return;
    }
    check.disabled=true;
    status.textContent="";
    try{await updateStatus(wanted)}catch(e){status.textContent=e.message}
    finally{check.disabled=false}
  };
  check.onclick();
}else{
  $("historyQuery").oninput=()=>changeTaskPage(0);
  $("historyNewer").onclick=()=>changeTaskPage(taskPage-1);
  $("historyOlder").onclick=()=>changeTaskPage(taskPage+1);
  if(mode==="control")stageView=stagePanel();
  if(mode==="chat"||mode==="lab"){
    initReceipts();
    bind($("reloadModels"),()=>refresh(Boolean(state)));
    remoteTasks.watchModelFocus(()=>{catalogDue=true;checkReturn()});
    document.addEventListener?.("visibilitychange",()=>{
      if(document.hidden){catalogHidden=true;return}
      if(!catalogHidden)return;
      catalogHidden=false;catalogDue=true;checkReturn();
    });
  }
  refresh().catch(e=>{$("status").textContent=e.message});
}
