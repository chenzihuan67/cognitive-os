"use strict";
const $ = id => document.getElementById(id);
const key = document.querySelector('meta[name="remote-csrf"]').content;
const test = document.querySelector('meta[name="remote-role"]').content === "test";
const chunk = 4 * 1024 * 1024;
const statusText = text => { $("status").textContent = text; };
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const bytes = n => n < 1048576 ? n.toLocaleString() + " B" : (n/1048576).toFixed(2) + " MiB";
const attempts = new WeakMap();
let paused = false, offset = 0, query = "";
$("scope").textContent = test ? "公司测试区 · 累计上限 200 份、128 MiB，和私人资料隔离。" :
  "本人私人区 · 单文件最多 8 GiB，同时暂存上限 16 GiB。";

function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
async function post(url, body, type) {
  const res = await fetch(url, {method:"POST", headers:{"Content-Type":type, "X-Session":key}, body});
  if (!res.ok) throw Error(res.status === 403 ?
    "请求被拒绝。请检查登录、资料范围、文件是否一致及可用配额。" :
    "资料库可能正在忙。请刷新进度后重试。");
  return res.json();
}
function api(action, args={}) {
  return post("/api", JSON.stringify({action,args}), "application/json");
}
function bind(button, fn) {
  button.onclick = async () => {
    button.disabled = true;
    try { await fn(); }
    catch (e) { statusText(e.message); }
    finally { button.disabled = false; }
  };
}
async function listing() {
  const rows = await api("vaultList", {query, offset});
  $("items").replaceChildren();
  if (!rows.length) $("items").append(node("p", "本页暂无匹配资料"));
  $("prev").hidden = offset === 0;
  $("next").hidden = rows.length < 200;
  for (const r of rows) {
    const item = node("article", ""), row = node("div", ""), label = node("label", "");
    row.className = "row";
    const select = node("input", "");
    select.type = "checkbox";
    select.dataset.batch = r.batch;
    select.dataset.occurrence = r.occurrence;
    select.dataset.name = r.name;
    label.append(select, r.name);
    const verify = node("button","校验"), download = node("button","下载");
    const result = node("small", "");
    bind(verify, async () => {
      result.textContent = "正在核对归档清单和文件内容…";
      try { result.textContent = "校验通过 · " + (await api("vaultVerify", {batch:r.batch})).receipt; }
      catch (e) { result.textContent = e.message; }
    });
    download.onclick = () => {
      const a = node("a", "");
      a.href = "/vault-content/" + encodeURIComponent(r.batch) + "/" + encodeURIComponent(r.occurrence.split(":")[1]);
      document.body.append(a); a.click(); a.remove();
    };
    row.append(label, verify, download);
    item.append(row, node("small", bytes(r.size) + " · SHA-256 " + r.sha), result);
    $("items").append(item);
  }
}
async function poll(r) {
  while (r.state === "verifying") {
    statusText(r.name + " · 已收齐，后台正在归档并复核内容。离开页面后可刷新查看。");
    await wait(500);
    r = await api("vaultStatus", {id:r.id});
  }
  if (r.state !== "done") throw Error("归档未确认，已保留分块。请刷新进度后重试。");
  statusText(r.name + " · 已校验，回执 " + r.receipt);
}
async function pending() {
  const rows = await api("vaultTransfers");
  $("pending").replaceChildren();
  for (const r of rows) {
    const item = node("article","");
    item.append(node("p",r.name+" · "+bytes(r.received)+" / "+bytes(r.size)));
    if (r.state === "verifying") item.append(node("p","正在后台归档"));
    else {
      if (r.received === r.size) {
        const retry = node("button","继续归档");
        bind(retry, async () => { await poll(await api("vaultFinish",{id:r.id})); await refresh(); });
        item.append(retry);
      }
      const cancel = node("button","取消暂存");
      bind(cancel, async () => {
        if (confirm("仅清除这个未完成的上传副本？")) {
          await api("vaultCancel",{id:r.id}); await pending();
        }
      });
      item.append(cancel);
    }
    $("pending").append(item);
  }
}
async function refresh() { await pending(); await listing(); }
function progress(phase, file, n) {
  const pct = Math.floor(100*n/file.size);
  $("progress").hidden = false;
  $("progress").value = pct;
  statusText(file.name+" · "+phase+" "+pct+"% · "+bytes(n)+" / "+bytes(file.size));
}
async function sendFile(file) {
  if (!file.size || file.size > (test ? 128*1048576 : 8*1024**3)) throw Error("文件为空或超过当前区域大小限制。");
  const chunks = [];
  for (let i=0; i<file.size; i+=chunk) {
    if (paused) return;
    progress("计算分块摘要",file,i);
    const buffer = await file.slice(i,i+chunk).arrayBuffer();
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256",buffer));
    chunks.push(Array.from(hash,b=>b.toString(16).padStart(2,"0")).join(""));
  }
  if (paused) return;
  const rows = await api("vaultTransfers");
  const old = rows.find(r=>r.name===file.name && r.size===file.size);
  const id = old?.id || attempts.get(file) || crypto.randomUUID().replaceAll("-","");
  attempts.set(file,id);
  let r = await api("vaultStart",{id,name:file.name,size:file.size,chunks});
  progress("上传",file,r.received);
  while (r.received < file.size) {
    if (paused) return;
    const start = r.received;
    const part = file.slice(start,start+chunk);
    for (let attempt=0; ; attempt++) {
      try {
        r = await post("/vault-chunk/"+id+"/"+start, part, "application/octet-stream");
        break;
      } catch (e) {
        if (!(e instanceof TypeError) || attempt >= 2 || paused) throw e;
        await wait(500*(attempt+1));
      }
    }
    progress("上传",file,r.received);
  }
  if (!paused) await poll(await api("vaultFinish",{id}));
}
$("pause").onclick = () => { paused = true; $("pause").disabled = true; };
bind($("send"), async () => {
  const files = [...$("upload").files];
  if (!files.length) throw Error("请先选择文件。");
  paused = false;
  $("pause").disabled = false;
  $("upload").disabled = true;
  $("pending").replaceChildren();
  try {
    for (const f of files) {
      await sendFile(f);
      if (paused) { statusText("已暂停。再次选择原文件可以继续。"); break; }
    }
    if (!paused) {
      $("upload").value = ""; offset = 0; query = ""; $("query").value = "";
      if (files.length > 1) statusText(files.length+" 份资料已归档并校验。");
    }
  } finally {
    $("pause").disabled = true;
    $("upload").disabled = false;
    $("progress").hidden = true;
    await refresh();
  }
});
bind($("reload"), refresh);
bind($("search"), async () => { offset=0; query=$("query").value; await listing(); });
bind($("prev"), async () => { offset=Math.max(0,offset-200); await listing(); });
bind($("next"), async () => { offset+=200; await listing(); });
bind($("contentSearch"), async () => {
  const inputs = [...$("items").querySelectorAll("input:checked")];
  const selection = inputs.map(c=>[c.dataset.batch,c.dataset.occurrence]);
  const box = $("contentResult");
  box.replaceChildren();
  if (!selection.length || selection.length>8 || !$("contentQuery").value.trim()) {
    box.textContent = "请选择 1 至 8 个文件并输入关键词。"; return;
  }
  box.textContent = "正在核验来源并检索…";
  try {
    const result = await api("vaultSearchContent",{selection,query:$("contentQuery").value});
    box.replaceChildren(node("p","匹配 "+result.matched_units+" 处，显示 "+result.hits.length+" 处"+
      (result.verified_bytes ? " · 已核验 "+bytes(result.verified_bytes) : "")));
    for (const hit of result.hits) {
      const item = node("article","");
      const file = inputs.find(c=>c.dataset.occurrence===hit.occurrence);
      const loc = hit.location;
      const source = loc.line ? "第 "+loc.line+" 行" : loc.page ? "第 "+loc.page+" 页" :
        loc.sheet ? loc.sheet+" · 第 "+loc.row+" 行" : loc.block ? "区块 "+loc.block+(loc.row ? " · 第 "+loc.row+" 行" : "") :
        "记录 "+loc.record;
      item.append(node("h3",(file?.dataset.name || hit.file)+" · "+source));
      item.append(node("pre",hit.excerpt),node("small","来源 SHA-256 "+hit.source_sha256));
      box.append(item);
    }
  } catch (e) { box.textContent = e.message; }
});
refresh().catch(e=>statusText(e.message));
