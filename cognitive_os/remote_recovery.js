"use strict";
// Request UUIDs are also Studio task IDs. Keep only IDs and operation names
// in this tab. The server's scoped snapshot is the sole source of task state.
const remoteTasks = (() => {
  const role = document.querySelector('meta[name="remote-role"]').content;
  const key = document.querySelector('meta[name="remote-csrf"]').content;
  const prefix = "studio.pending."+role+".";
  const pending = new Map(), active = new Set();
  const statusOnly=globalThis.location?.pathname==="/remote-control" && globalThis.location.hash==="#ship-status";
  try {
    for(const name of statusOnly?[]:Object.keys(sessionStorage)){
      if(!name.startsWith(prefix))continue;
      const id=name.slice(prefix.length), action=sessionStorage.getItem(name);
      if(/^[a-f0-9]{32}$/.test(id) && ["submit","run"].includes(action))pending.set(id,action);
    }
  } catch { /* Tab storage may be disabled. Still reconcile in memory. */ }
  const box=document.createElement("section");
  box.className="card";box.id="recovery";box.hidden=true;
  box.setAttribute("role","status");
  document.querySelector("main").prepend(box);
  const states={queued:"已登记，仍在排队。核实后可从原任务执行。",running:"执行中，请等待。",
    review:"已完成，等待验收。",accepted:"成果已保留。",unknown:"结果未知，需要本机核实。",failed:"执行失败，请检查记录。"};
  function forget(id){
    pending.delete(id);
    try{sessionStorage.removeItem(prefix+id)}catch{}
  }
  function render(snapshot){
    box.replaceChildren();
    for(const id of pending.keys()){
      if(active.has(id))continue;
      const task=snapshot?.tasks.find(t=>t.id===id);
      const p=document.createElement("p"),dismiss=document.createElement("button");
      const note=task ? states[task.state]||task.state :
        snapshot?"当前工作区未查到任务，执行结果待核实。":"连接未确认，请恢复登录后刷新。";
      p.textContent="断线核对 · "+id.slice(0,12)+" · "+note+" 未自动重试。";
      dismiss.textContent="已核对，清除此提示";
      dismiss.onclick=()=>{forget(id);p.remove();box.hidden=!box.childElementCount};
      p.append(dismiss);box.append(p);
    }
    box.hidden=!box.childElementCount;
  }
  const retryableReads=new Set(["snapshot","diagnostics","updateStatus","engineSetupStatus"]);
  async function request(action,args){
    const res=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},
      body:JSON.stringify({action,args}),redirect:"error"});
    if([502,503,504].includes(res.status)){
      const error=Error("连接暂不可用，请稍后刷新；写入操作请先核对回执。");error.transient=true;throw error;
    }
    if(res.status===409)throw Error("模型资源暂不可用，请核对本机占用、驻留模型和显存。");
    if(res.status===401||res.status===403||!res.headers.get("content-type")?.includes("application/json"))
      throw Error("请核对工作区权限和登录状态。若已过期，请从原入口重新登录。");
    if(!res.ok)throw Error("操作未确认，请先核对任务或回执。");
    return res.json();
  }
  async function send(action,args){
    try{return await request(action,args)}
    catch(error){
      // Only explicitly read-only operations may be retried; never replay a write.
      if(!retryableReads.has(action)||!(error instanceof TypeError||error.transient))throw error;
      await new Promise(resolve=>setTimeout(resolve,250));
      return request(action,args);
    }
  }
  async function api(action,args={}){
    const id=action==="submit"?args.request:action==="run"?args.ident:null;
    if(id){
      if(active.has(id))throw Error("正在等待原任务，请勿重复执行。");
      active.add(id);pending.set(id,action);
      try{sessionStorage.setItem(prefix+id,action)}catch{}
    }
    try{
      const result=await send(action,args);
      if(id){forget(id);if(!pending.size)render()}
      if(action==="snapshot")render(result);
      return result;
    }catch(error){
      if(id){
        active.delete(id);
        render();
        try{render(await send("snapshot",{}))}catch{}
      }
      if(error instanceof TypeError)throw Error("连接中断，请核对登录状态，恢复后刷新。请勿重复提交。");
      throw error;
    }finally{if(id)active.delete(id)}
  }
  render();
  return {api};
})();
