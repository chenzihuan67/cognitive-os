"use strict";
const form = document.querySelector("#intake");
const busyToken = document.querySelector("#busy-token");
if (form || busyToken) {
  const fields = form?.elements;
  const statusLine = document.querySelector("#status");
  const meter = document.querySelector("#progress");
  const picker = document.querySelector("#pick");
  const drop = document.querySelector("#drop");
  const submit = document.querySelector("#background");
  const headers = {"X-Token": busyToken?.value || fields.token.value};
  let file;
  function choose(value) {
    file = value;
    if (file) fields.source.value = "";
    document.querySelector("#chosen").textContent = file ? file.name : "未选择文件";
    form.querySelector("button[type=submit]").disabled = !!file;
  }
  if (form) {
  fields.source.oninput = () => {picker.value = ""; choose(null);};
  picker.onchange = () => choose(picker.files[0]);
  drop.ondragover = e => e.preventDefault();
  drop.ondrop = e => {
    e.preventDefault();
    picker.value = "";
    const dt = e.dataTransfer;
    if (dt.files.length !== 1 || dt.items[0]?.webkitGetAsEntry?.()?.isDirectory) {
      choose(null);
      statusLine.textContent = "请拖入单个文件。文件夹请使用绝对路径。";
      return;
    }
    choose(dt.files[0]);
  };
  }
  let timer;
  async function poll() {
    clearTimeout(timer);
    try {
      const response = await fetch("/vault/status", {headers});
      if (!response.ok) throw Error();
      const s = await response.json();
      if (submit) submit.disabled = s.running;
      meter.hidden = !s.running;
      if (s.total) {meter.max = s.total; meter.value = s.done;}
      else meter.removeAttribute("value");
      statusLine.textContent = [s.batch, s.phase, s.total && (s.done + " / " + s.total)].filter(Boolean).join(" · ");
      if (s.sha256) {
        const a = document.createElement("a");
        a.href = "/vault?batch=" + encodeURIComponent(s.batch);
        a.textContent = " 查看已校验批次";
        statusLine.append(a);
      }
      if (s.running) timer = setTimeout(poll, 400);
    } catch {if (submit) submit.disabled = false; statusLine.textContent = "无法读取进度，请核对批次。";}
  }
  if (form) {
  submit.onclick = async () => {
    if (!/^[a-zA-Z0-9_-]{1,80}$/.test(fields.batch.value) ||
        (fields.previous.value && !/^[a-zA-Z0-9_-]{1,80}$/.test(fields.previous.value)) ||
        (!file && !fields.source.value) || file?.size > 67108864) {
      statusLine.textContent = "检查编号和来源。超过 64 MiB 请使用绝对路径。";
      return;
    }
    submit.disabled = true;
    statusLine.textContent = "接收中";
    try {
      const r = await fetch("/vault/intake", {method:"POST",
        headers:{...headers, "X-Batch":fields.batch.value, "X-Previous":fields.previous.value,
                 "X-File":file ? encodeURIComponent(file.name) : ""},
        body:file || fields.source.value});
      if (!r.ok) throw Error();
      await poll();
    } catch {if (submit) submit.disabled = false; statusLine.textContent = "提交未确认，请先核对当前任务和来源。";}
  };
  document.querySelector("#check").onclick = poll;
  }
  poll();
}
