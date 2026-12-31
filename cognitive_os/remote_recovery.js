"use strict";
// Request UUIDs are also Studio task IDs. Keep only IDs and operation names
// in this tab. The server's scoped snapshot is the sole source of task state.
const remoteTasks = (() => {
  const role = document.querySelector('meta[name="remote-role"]').content;
  const key = document.querySelector('meta[name="remote-csrf"]').content;
  const prefix = "studio.pending."+role+".";
  const pending = new Map(), active = new Map();
  const retired = new Set();
  class ApprovalRefused extends Error {}
  class ReceiptMismatch extends Error {}
  class ModelRefused extends Error {
    constructor(){
      super("模型目录有变，本次请求未登记、未执行。请刷新模型列表后重新选择。");
      this.modelNotRegistered=true;
    }
  }
  class ChatRefused extends Error {}
  function isChatRefusal(error){return error instanceof ChatRefused}
  function followUp(args){
    const refs=args.chat_receipts;
    if((globalThis.location?.pathname!=="/remote-chat"&&!(globalThis.location?.pathname==="/"&&/^[a-f0-9]{32}$/.test(args.chat_thread)))||args.kind!=="text"||
       !Array.isArray(refs)||!refs.length||refs.length>4)return false;
    const seen=new Set([args.request]);
    for(const r of refs){
      if(!r||Object.keys(r).length!==3||typeof r.task!=="string"||
         !/^[a-f0-9]{32}$/.test(r.task)||seen.has(r.task)||
         ![r.hash,r.input_hash].every(h=>typeof h==="string"&&/^[a-f0-9]{64}$/.test(h)))return false;
      seen.add(r.task);
    }
    return true;
  }
  class PendingOperation extends Error {
    constructor(kind){
      super(kind==="load"?"同一预热任务已登记，请核对原任务。":"同一卸载任务已登记，请核对原任务。");
      this.loadPending=kind==="load";
      this.unloadPending=kind==="unload";
    }
  }
  const versionStamp=v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
  function currentGrant(model){
    if(role!=="personal")return true;
    if(!model||typeof model!=="object")return false;
    // Only an exact held file can advertise a release-only permission.
    if("release_version" in model)return model.studio_origin==="unverified"&&model.file_hold===true&&
      !("approval_version" in model)&&versionStamp(model.release_version)&&!retired.has(model.release_version);
    if(model.studio_origin==="verified"||model.import_checked||"approval_version" in model)
      return versionStamp(model.approval_version)&&!retired.has(model.approval_version);
    return true;
  }
  // Compare the selectable list to both counts. A filtered, partial or stale
  // directory cannot establish that an installation is missing.
  function choiceGuide(info,count){
    const engine=info?.engine,rows=info?.models;
    if(role!=="personal"||!Array.isArray(rows)||rows.length!==count||count>1||
       !["ready","external_ready"].includes(engine?.state)||info.catalog_incomplete||
       engine.catalog_incomplete||engine.unconfirmed||engine.available!==count||
       engine.approved!==count||rows.some(m=>!currentGrant(m)||m.file_hold||m.import_hold||
         m.studio_origin==="unverified"))return "";
    return "Ollama 是运行引擎。要添加对话模型，请在本机工作台打开「模型管理 → 安装与管理许可」。核对后回到本页刷新模型列表。";
  }
  function retireQueuedGrant(t,version){
    if(role!=="personal"||t.state!=="queued"||t.revoked!==0||t.run_hold!=="grant_changed"||
       typeof version!=="string"||!/^[a-f0-9]{64}$/.test(version)||t.approval_version!==version)return false;
    retired.add(version);
    return true;
  }
  // A task may be outside the visible page or no longer tracked in this
  // tab. Use only explicit, unambiguous holds in the full scoped snapshot.
  // Neither a missing row nor loss of the device report proves a revocation.
  function observeGrants(snapshot,models){
    if(role!=="personal"||!Array.isArray(models)||!Array.isArray(snapshot?.tasks)||
       !Array.isArray(snapshot.projects))return false;
    const bindings=new Map();
    for(const m of models){
      const version=m?.approval_version??m?.release_version;
      if(!versionStamp(version)||!currentGrant(m))continue;
      bindings.set(version,bindings.has(version)?null:m);
    }
    if(!bindings.size)return false;
    const ids=new Set(),duplicates=new Set(),open=new Map();
    for(const p of snapshot.projects)open.set(p.id,!open.has(p.id)&&p.closed===0);
    for(const t of snapshot.tasks){
      if(ids.has(t.id))duplicates.add(t.id);
      ids.add(t.id);
    }
    let changed=false;
    for(const t of snapshot.tasks){
      if(t.run_hold!=="grant_changed"||duplicates.has(t.id)||!open.get(t.project))continue;
      const m=bindings.get(t.approval_version);
      if(!m||typeof t.id!=="string"||!/^[a-f0-9]{32}$/.test(t.id)||
         typeof t.project!=="string"||!/^[a-f0-9]{32}$/.test(t.project))continue;
      let s=t.spec;
      if(typeof s==="string")try{s=JSON.parse(s)}catch{continue}
      if(!["text","embedding","load","unload"].includes(s?.kind)||
         s.request!==t.id||s.project!==t.project||!m.name||s.name!==m.name||
         s.model?.name!==m.name||s.pin!==m.digest||s.model.digest!==m.digest||
         typeof s.pin!=="string"||!/^(?:sha256:)?[a-f0-9]{64}$/i.test(s.pin))continue;
      const grant=s.model.import_grant;
      if(m.import_checked){
        if(!s.model.import_receipt||grant?.role!=="personal"||grant.version!==t.approval_version||
           "model_grant" in s)continue;
      }else if(grant||s.model.import_receipt||typeof s.model_grant!=="string"||
               !/^[a-f0-9]{32}$/.test(s.model_grant))continue;
      if(retireQueuedGrant(t,t.approval_version))changed=true;
    }
    return changed;
  }
  function isRefusal(error){return error instanceof ApprovalRefused}
  // A queued card is usable only if its read began after the last run
  // settled. A late reply from an overlapping refresh is not that read.
  let sequence=0, lastRendered=0, locator=null;
  const observed=new WeakMap(), lastRun=new Map(), conflicts=new Map();
  function canRun(snapshot,id){
    return !active.has(id)&&(!lastRun.has(id)||observed.get(snapshot)>lastRun.get(id));
  }
  // Only the diagnostic object actually adopted by this view counts. A
  // successful request that started before a refusal cannot clear it.
  function deviceCheck(id,info){
    if(!conflicts.has(id))return "";
    return observed.get(info)>conflicts.get(id)?"updated":"stale";
  }
  const statusOnly=globalThis.location?.pathname==="/remote-control" && globalThis.location.hash==="#ship-status";
  const memoryOnly=new Set();
  function restorePending(){
    if(statusOnly)return;
    try{
      const found=new Map();
      for(const name of Object.keys(sessionStorage)){
        if(!name.startsWith(prefix))continue;
        const id=name.slice(prefix.length), action=sessionStorage.getItem(name);
        if(/^[a-f0-9]{32}$/.test(id)&&["submit","run","conflict","muted"].includes(action))found.set(id,action);
      }
      // Another document in this tab may have dismissed or added notices.
      // A failed storage write must not lose an in-memory receipt.
      for(const id of pending.keys())if(!memoryOnly.has(id))pending.delete(id);
      for(const [id,action] of found)if(!memoryOnly.has(id))pending.set(id,action);
      for(const [id,action] of pending)if(action==="conflict"||action==="muted")conflicts.set(id,sequence);
    }catch{ /* Keep the last in-memory receipts if tab storage is disabled. */ }
  }
  restorePending();
  const box=document.createElement("section");
  box.className="card";box.id="recovery";box.hidden=true;
  box.setAttribute("role","status");
  document.querySelector("main").prepend(box);
  // A cached document can outlive the account that rendered it. Invalidate
  // reads, retries and reconciliations together. Never cancel a server task
  // or discard its pending ID because the user left this document.
  let epoch=0,away=false;
  // Two visible windows can exchange focus without a visibility change.
  // Only a return to this same private page merits a catalog refresh.
  // A hidden tab already has its own visibility handler.
  function watchModelFocus(refresh){
    if(role!=="personal")return;
    let left=null;
    document.addEventListener?.("visibilitychange",()=>{left=null});
    globalThis.addEventListener?.("blur",()=>{
      left=away||document.hidden?null:epoch;
    });
    globalThis.addEventListener?.("focus",()=>{
      const returning=left===epoch;
      left=null;
      if(returning&&!away&&!document.hidden)refresh();
    });
  }
  function leave(){
    ++epoch;away=true;
    box.replaceChildren();box.hidden=true;
  }
  function resume(){away=false;restorePending()}
  function requirePage(page){
    if(away||page!==epoch)throw Error("页面已切换，请刷新核对原任务。");
  }
  const states={queued:"已登记，仍在排队。请核对原任务和资源状态。",running:"执行中，请等待。",
    review:"已完成，等待验收。",accepted:"成果已保留。",unknown:"结果未知，需要本机核实。",failed:"执行失败，请检查记录。"};
  function queueNotice(task){
    if(task?.state!=="queued")return "";
    if(task.revoked)return "任务已撤权，不能执行。";
    if(task.run_hold==null)return "";
    if(task.run_hold==="grant_changed")return "原模型许可已变化，这条排队任务不能再执行。重新授权只适用于新任务。";
    if(task.run_hold==="owner_only")return "这条排队任务仅可在本机工作台核对和执行。";
    if(task.run_hold==="context_changed")return "追问引用的原回答已撤回或无法核实。原任务保留，不能执行。";
    if(task.run_hold==="original_role")return "无法确认原提交角色仍有该版本的许可。保留原任务，不会借用其他许可执行，请勿重发。";
    return "暂时无法核实这条排队任务的模型许可，请刷新核对。";
  }
  function forget(id){
    pending.delete(id);memoryOnly.delete(id);
    try{sessionStorage.removeItem(prefix+id)}catch{}
  }
  function remember(id,action){
    pending.set(id,action);
    try{sessionStorage.setItem(prefix+id,action);memoryOnly.delete(id)}
    catch{memoryOnly.add(id)}
  }
  function originalTask(rows,id){
    if(rows.length!==1)return null;
    const t=rows[0];
    let spec;
    try{spec=typeof t.spec==="string"?JSON.parse(t.spec):t.spec}catch{return null}
    return spec?.request===id&&t.project&&spec.project===t.project?t:null;
  }
  function render(snapshot){
    if(snapshot){
      if(observed.get(snapshot)<lastRendered)return;
      lastRendered=observed.get(snapshot);
    }
    box.replaceChildren();
    for(const [id,action] of pending){
      if(active.has(id))continue;
      const matches=snapshot?.tasks.filter(t=>t.id===id)||[];
      const task=originalTask(matches,id);
      // Dismissing a notice never confirms a device reading. Keep only the
      // scoped ID and a silent hold until a known transition or a new run.
      if(action==="muted"){
        if(task&&["running","review","accepted","failed","cancelled","abandoned"].includes(task.state)){
          conflicts.delete(id);forget(id);
        }
        continue;
      }
      const p=document.createElement("p"),dismiss=document.createElement("button");
      const conflict=task?.state==="queued"&&conflicts.has(id);
      const note=task ? queueNotice(task)||(conflict?"仍在排队，上次遇到资源冲突。请核对原任务和设备状态。":states[task.state]||task.state) :
        matches.length?"当前无法核对原任务，执行结果待核实。":
        snapshot?"当前工作区未查到任务，执行结果待核实。":
        action==="submit"?"登记结果未确认，请刷新核对原任务。":"连接未确认，请恢复登录后刷新。";
      p.textContent=(conflict?"原单核对":"断线核对")+" · "+id.slice(0,12)+" · "+note+" 未自动重试。";
      dismiss.textContent="已核对，清除此提示";
      dismiss.onclick=()=>{
        if(active.has(id)||pending.get(id)!==action)return;
        if(action==="conflict"&&(!task||task.state==="queued"))remember(id,"muted");
        else forget(id);
        p.remove();box.hidden=!box.childElementCount;
      };
      if(task&&locator)p.append(locator(task,()=>p.isConnected&&!active.has(id)&&pending.get(id)===action));
      p.append(dismiss);box.append(p);
    }
    box.hidden=!box.childElementCount;
  }
  const retryableReads=new Set(["snapshot","diagnostics","updateStatus","engineSetupStatus","conversationRead"]);
  async function request(action,args){
    const began=++sequence;
    // The browser's deadline ends only the wait, never the server's job.
    const compose=["/remote-chat","/remote-lab"].includes(globalThis.location?.pathname);
    const limit=compose&&({snapshot:15000,diagnostics:25000,submit:30000,run:90000,result:30000})[action];
    const signal=limit?globalThis.AbortSignal?.timeout?.(limit):undefined;
    const res=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},
      body:JSON.stringify({action,args}),redirect:"error",signal});
    // A denial, timeout or missing snapshot row is not proof that no task
    // exists. Match the entire refusal receipt to this submission only.
    if(res.status===412&&action==="submit"&&
       ["text","embedding","load","unload"].includes(args.kind)&&
       [args.request,args.project].every(v=>typeof v==="string"&&/^[a-f0-9]{32}$/.test(v))&&
       /^application\/json(?:;|$)/i.test(res.headers.get("content-type")||"")){
      const r=await res.json();
      if(r?.registered===false&&r.request===args.request&&r.project===args.project&&Object.keys(r).length===4){
        if(r.reason==="model_version_changed"&&typeof args.name==="string"&&args.name.trim()&&
           typeof args.pin==="string"&&/^(?:sha256:)?[a-f0-9]{64}$/i.test(args.pin))
          throw new ModelRefused();
        if(r.reason==="chat_source_withdrawn"&&followUp(args))
          throw new ChatRefused("原回答已撤回，本次追问未登记、未执行。请核对输入后再发送。");
        if((args.kind==="load"||args.kind==="unload")&&r.reason===args.kind+"_pending")
          throw new PendingOperation(args.kind);
        if(r.reason==="model_approval_changed"&&role==="personal"&&
           typeof args.approval_version==="string"&&/^[0-9a-f]{64}$/.test(args.approval_version))
          throw new ApprovalRefused("模型许可已变化，本次请求未登记、未执行。请刷新模型列表后重新选择。");
      }
    }
    if([502,503,504].includes(res.status)){
      const error=Error("连接暂不可用，请稍后刷新；写入操作请先核对回执。");error.transient=true;throw error;
    }
    if(res.status===409){
      let message="模型资源暂不可用，请核对本机占用、驻留模型和显存。";
      if(action==="run"&&/^[a-f0-9]{32}$/.test(args.ident)&&
         /^application\/json(?:;|$)/i.test(res.headers?.get("content-type")||"")){
        try{
          const r=await res.json();
          if(r?.ident===args.ident&&r.reason==="import_target")
            message="导入名称已占用或模型目录未核实。请核对原任务和模型列表，勿重复提交。";
        }catch{ /* Keep the conflict even if the response body was lost. */ }
      }
      const error=Error(message);
      error.resourceConflict=true;
      throw error;
    }
    if(action==="describe"&&(res.status===400||res.status===403)&&
       res.headers.get("content-type")?.includes("application/json"))
      throw Error("未能核对模型详情。请刷新模型列表，检查所选版本、权限和登录状态。");
    if(res.status===401||res.status===403||!res.headers.get("content-type")?.includes("application/json"))
      throw Error("请核对工作区权限和登录状态。若已过期，请从原入口重新登录。");
    if(!res.ok)throw Error("操作未确认，请先核对任务或回执。");
    const result=await res.json();
    if((action==="snapshot"||action==="diagnostics")&&result&&typeof result==="object")observed.set(result,began);
    return result;
  }
  async function send(action,args,page){
    try{return await request(action,args)}
    catch(error){
      // Only explicitly read-only operations may be retried; never replay a write.
      if(!retryableReads.has(action)||!(error instanceof TypeError||error.transient))throw error;
      await new Promise(resolve=>setTimeout(resolve,250));
      requirePage(page);
      return request(action,args);
    }
  }
  async function api(action,args={},onReconcile){
    const page=epoch;
    requirePage(page);
    const id=action==="submit"?args.request:action==="run"?args.ident:null;
    const attempt={};
    if(id){
      if(active.has(id))throw Error("正在等待原任务，请勿重复执行。");
      if(action==="submit"&&pending.has(id))throw Error("已有同编号回执，请核对原任务。");
      active.set(id,attempt);remember(id,action);
    }
    try{
      let result;
      try{result=await send(action,args,page)}
      finally{if(action==="run"&&id)lastRun.set(id,++sequence)}
      requirePage(page);
      // Keep tracking the original ID even when the server responds 200.
      if(action==="submit"&&id&&result!==id)
        throw new ReceiptMismatch("登记回执不符，未请求执行。请核对原任务 "+id.slice(0,12)+"。");
      if(id){conflicts.delete(id);forget(id);if(!pending.size)render()}
      if(action==="snapshot")render(result);
      return result;
    }catch(error){
      requirePage(page);
      if(id){
        if((isRefusal(error)||isChatRefusal(error)||error instanceof ModelRefused||
            error instanceof PendingOperation)&&active.get(id)===attempt){
          if(isRefusal(error))retired.add(args.approval_version);
          forget(id);
          throw error;
        }
        if(action==="run"&&error.resourceConflict){
          conflicts.set(id,lastRun.get(id));
          remember(id,"conflict");
        }
        active.delete(id);
        render();
        if(error instanceof ReceiptMismatch)throw error;
        let hold;
        try{
          const snap=await send("snapshot",{},page);
          requirePage(page);
          if(observed.get(snap)>=lastRendered&&!active.has(id)&&pending.has(id)){
            render(snap);
            const matches=snap.tasks.filter(t=>t.id===id);
            hold=queueNotice(originalTask(matches,id));
            onReconcile?.(snap);
          }
        }catch{}
        if(hold)throw Error(hold);
      }
      if(error.name==="TimeoutError")throw Error("等待超时，执行结果仍须核对。请勿重复提交。");
      if(error instanceof TypeError)throw Error("连接中断，请核对登录状态，恢复后刷新。请勿重复提交。");
      throw error;
    }finally{
      // A newer attempt may now own this ID while the previous read ends.
      if(active.get(id)===attempt)active.delete(id);
    }
  }
  render();
  return {api,queueNotice,canRun,deviceCheck,currentGrant,observeGrants,retireQueuedGrant,isRefusal,isChatRefusal,hasPending:id=>pending.has(id),
    leave,resume,watchModelFocus,choiceGuide,setLocator(fn){locator=fn},get epoch(){return epoch}};
})();
