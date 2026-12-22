"use strict";
const $=id=>document.getElementById(id),mode=location.pathname.slice(8),
  key=document.querySelector('meta[name="remote-csrf"]').content;
const label={chat:"本地 AI 对话",lab:"多模型实验室",control:"控制台与资源"};
$("heading").textContent=label[mode];$("embedding").hidden=mode!=="lab";
$("compose").hidden=mode==="control";$("resources").hidden=mode!=="control";
$("updates").hidden=mode!=="control";
if(mode==="lab")$("text").textContent="文本样本实测";
function node(tag,text){const e=document.createElement(tag);e.textContent=text;return e}
async function api(action,args={}){
  const r=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},body:JSON.stringify({action,args})});
  if(!r.ok)throw Error("请求未确认完成，请核对任务状态、模型许可或登录会话。");return r.json();
}
function bind(b,fn){b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){$("status").textContent=e.message}finally{b.disabled=false}}}
let models=[],state;
async function refresh(){
  const diagnostics=await api("diagnostics");state=await api("snapshot");
  models=diagnostics.models||[];
  for(const [id,rows] of [["model",models.map(m=>[m.name,m.name])],["project",state.projects.filter(p=>!p.closed).map(p=>[p.id,p.title])]]){
    const old=$(id).value;$(id).replaceChildren(...rows.map(([v,n])=>new Option(n,v)));if(rows.some(r=>r[0]===old))$(id).value=old;
  }
  $("resources").textContent=JSON.stringify({build:state.build,gpu:diagnostics.gpu,loaded:diagnostics.loaded,models:models.map(m=>m.name)},null,2);
  if(mode==="control")$("releaseStatus").textContent=JSON.stringify(await api("updateStatus"),null,2);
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
  const result=await api("updateStage",{manifest:JSON.parse(await files[0].text()),signature:await encoded(files[1]),archive:await encoded(files[2])});
  $("releaseStatus").textContent=JSON.stringify(result,null,2);$("status").textContent="已验证并暂存；等待本机受控启动器";
});
refresh().catch(e=>{$("status").textContent=e.message});
