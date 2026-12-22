"use strict";
const $=id=>document.getElementById(id),key=document.querySelector('meta[name="remote-csrf"]').content;
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n}
$("scope").textContent=document.querySelector('meta[name="remote-role"]').content==="test"?
  "公司测试资料独立保存，无法查询私人资料。":"本人私人资料，可上传、校验和下载。当前不开放本机绝对路径。";
async function api(action,args={}){
  const res=await fetch("/api",{method:"POST",headers:{"Content-Type":"application/json","X-Session":key},body:JSON.stringify({action,args})});
  if(!res.ok)throw Error("请求未确认成功，请检查会话或范围后再试。");return res.json();
}
function bind(button,fn){button.onclick=async()=>{button.disabled=true;try{await fn()}catch(e){$("status").textContent=e.message}finally{button.disabled=false}}}
async function listing(){
  const rows=await api("vaultList",{query:$("query").value});$("items").replaceChildren();
  for(const r of rows){const item=node("section","");item.className="card";
    item.append(node("h3",r.name),node("p",`${r.size} B · SHA-256 ${r.sha}`));
    const select=node("input","");select.type="checkbox";select.dataset.batch=r.batch;select.dataset.occurrence=r.occurrence;
    select.setAttribute("aria-label","选择 "+r.name+" 检索");item.append(select);
    const verify=node("button","校验"),download=node("button","下载");
    bind(verify,async()=>{$("status").textContent="清单与内容校验："+(await api("vaultVerify",{batch:r.batch})).receipt});
    bind(download,async()=>{
      const data=await api("vaultDownload",{batch:r.batch,name:r.name}),bytes=Uint8Array.from(atob(data.data),c=>c.charCodeAt(0));
      const url=URL.createObjectURL(new Blob([bytes],{type:"application/octet-stream"}));
      const a=node("a","");a.href=url;a.download=r.name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    });item.append(verify,download);$("items").append(item);
  }
}
bind($("search"),listing);
bind($("contentSearch"),async()=>{
  const selection=[...$("items").querySelectorAll("input:checked")].map(c=>[c.dataset.batch,c.dataset.occurrence]);
  const result=await api("vaultSearchContent",{selection,query:$("contentQuery").value});
  $("contentResult").textContent=JSON.stringify(result,null,2);
});
bind($("send"),async()=>{
  const file=$("upload").files[0];if(!file||file.size===0||file.size>8*1024*1024)throw Error("请选择 8 MiB 内的非空文件。");
  const bytes=new Uint8Array(await file.arrayBuffer());let data="";
  for(let i=0;i<bytes.length;i+=16384)data+=String.fromCharCode(...bytes.subarray(i,i+16384));
  const receipt=await api("vaultUpload",{name:file.name,data:btoa(data)});$("status").textContent="已校验："+receipt.receipt;$("upload").value="";await listing();
});listing().catch(e=>{$("status").textContent=e.message});
