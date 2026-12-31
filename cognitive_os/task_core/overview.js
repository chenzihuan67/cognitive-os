"use strict";
// Reuse Studio's existing task overview. No legacy controls or automatic work.
const byId = id => document.getElementById(id);
const session = location.hash.slice(1) || sessionStorage.session;
history.replaceState(null, "", "/");
if (session) sessionStorage.session = session;
window.addEventListener("hashchange", () => location.reload());

const summary = byId("workspaceSummary");
const main = document.querySelector("main");
main.replaceChildren(summary);
summary.hidden = false;
byId("projectName").textContent = "本机所有者";
byId("breadcrumb").textContent = "任务中心";
byId("workspaceSummaryTitle").textContent = "统一任务 · 隔离只读";
byId("workspaceSummaryHint").textContent = "此实例仅核对任务状态。执行、模型管理与远程访问尚未开放。";
const refresh = byId("overviewRefresh");
const rows = byId("workspaceRows");
const total = byId("workspaceTotals");
const status = byId("connection");
document.querySelectorAll("button").forEach(button => {
  if (button !== refresh) button.disabled = true;
});
document.querySelectorAll("a, .machine").forEach(element => element.hidden = true);
const labels = {waiting_authorization:"待授权", waiting_resource:"等待资源", queued:"已排队",
  admitted:"已领取", running:"运行中", cancel_requested:"已请求取消，待确认停止", unknown:"结果待核实",
  review:"待验收", accepted:"已验收", failed:"失败", cancelled:"已取消"};

let draft;
let busy = false;
function el(tag, text, cls="") {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = cls;
  return item;
}
function field(parent, label) {
  const wrap = el("label", label);
  const input = el("input", "");
  input.type = "text";
  input.inputMode = "numeric";
  wrap.append(input);
  parent.append(wrap);
  return input;
}
function value(input) {
  const text = input.value.trim();
  if (!/^-?[0-9]+$/.test(text) || !Number.isSafeInteger(Number(text))) throw Error();
  return Number(text);
}
function button(parent, label, fn, cls="") {
  const control = el("button", label, cls);
  control.addEventListener("click", async () => {
    if (busy || refresh.disabled) return;
    busy = true;
    control.disabled = true;
    try { await fn(); }
    catch {
      status.textContent = "未确认，请检查整数和任务状态。刷新只查询，不会重发。";
    } finally {
      busy = false;
      control.disabled = false;
    }
  });
  parent.append(control);
}
async function request(action, args) {
  const response = await fetch("/api", {method:"POST",
    headers:{"Content-Type":"application/json", "X-Session":session || ""},
    body:JSON.stringify({action, args})});
  if (!response.ok) throw Error();
  return response.json();
}
async function change(args) {
  const answer = await request("cpuTask", args);
  if (args.operation === "submit") draft = undefined;
  await reload();
  if (answer.task && rows.children.length) status.textContent = labels[answer.state] || answer.state;
}
function composer(list) {
  const form = el("article", "", "card");
  const fields = el("div", "", "fields");
  const left = field(fields, "被减数");
  const right = field(fields, "减数");
  const hint = el("small", "只登记任务。授权、执行和验收需要分别确认。");
  form.append(fields, hint);
  if (draft) {
    [left.value, right.value] = draft.values.map(String);
    hint.textContent = "待核对请求 " + draft.request + "。相同请求不会重复登记。";
  }
  button(form, "提交差值计算", async () => {
    const values = [value(left), value(right)];
    if (values.some(n => Math.abs(n) > 1e15)) throw Error();
    if (draft && values.some((n,i) => n !== draft.values[i])) throw Error();
    draft ??= {operation:"submit", request:crypto.randomUUID().replaceAll("-", ""),
      values, deadline:Math.floor(Date.now()/1000)+1800};
    hint.textContent = "请求 " + draft.request;
    await change(draft);
  }, "primary");
  button(form, "清空本次输入", () => {
    draft = undefined;
    left.value = right.value = "";
    hint.textContent = "已清空。已登记的任务仍保留。";
  });
  list.append(form);
}
function detail(item, id) {
  const area = el("div", "", "row");
  button(item, "核对计算", async () => {
    area.replaceChildren();
    const info = await request("cpuTask", {operation:"inspect", task:id});
    if (info.task !== id) throw Error();
    const expression = info.values.join(" − ");
    area.append(el("strong", expression + (info.result === undefined ? "" : " = " + info.result)));
    const send = (operation, args) => change({operation, task:id, ...args});
    if (info.state === "waiting_authorization") {
      area.append(el("small", "程序 " + info.pin + " · 截止 " + new Date(info.deadline*1000).toLocaleString()));
      button(area, "确认授权一次", () => send("authorize", {pin:info.pin,
        until:info.deadline, fingerprint:info.fingerprint, confirmed:true}));
    }
    if (["queued","waiting_resource"].includes(info.state)) {
      button(area, "执行已授权计算", () => send("execute", {
        revision:info.revision, fingerprint:info.fingerprint}), "primary");
    }
    if (info.state === "review") {
      const expected = field(area, "独立核算的预期值");
      const decide = accept => send("review", {attempt:info.attempt, artifact_digest:info.artifact_digest,
        expected:value(expected), accept, confirmed:true});
      button(area, "确认验收", () => decide(true), "primary");
      button(area, "拒绝成果", () => decide(false));
    }
  });
  if (!["cancelled","accepted","cancel_requested"].includes(item.dataset.state)) {
    button(item, "撤销此任务", () => {
      if (window.confirm("确认撤销？已开始的操作仍须核实停止。"))
        return change({operation:"cancel", task:id, confirmed:true});
    });
  }
  item.append(area);
}

async function reload() {
  refresh.disabled = true;
  rows.replaceChildren();
  total.textContent = "";
  status.textContent = "正在核对";
  try {
    const data = await request("snapshot", {});
    const enabled = data.read_only === false && data.cpu_difference === true;
    if (!enabled && data.read_only !== true) throw Error();
    byId("workspaceSummaryTitle").textContent = enabled ? "统一任务 · 本机差值计算" : "统一任务 · 隔离只读";
    byId("workspaceSummaryHint").textContent = enabled ?
      "仅允许固定整数差值。其余任务只读，未开放真实模型下载与远程访问。" : "此实例仅核对任务状态。";
    const list = document.createDocumentFragment();
    if (enabled) composer(list);
    for (const task of data.tasks) {
      const item = document.createElement("article");
      item.className = "card";
      item.textContent = [task.project, labels[task.state] || task.state, task.id].join(" · ");
      if (task.installation) {
        const {phase, progress} = task.installation;
        const stages = {downloading:"下载中", verifying:"校验中", manifest_check:"检查清单",
          engine_verifying:"引擎核验中", download_complete:"下载结束，等待核验",
          model_check:"检查模型", authorizing:"核对授权"};
        item.textContent += " · 模型安装";
        if (stages[phase]) item.textContent += " · " + stages[phase];
        if (phase === progress.phase && Number.isSafeInteger(progress.completed)
            && Number.isSafeInteger(progress.total)) {
          item.textContent += " · " + progress.completed + " / " + progress.total + " 字节";
        }
      }
      if (enabled && task.cpu_difference === true) {
        item.dataset.state = task.state;
        detail(item, task.id);
      }
      list.append(item);
    }
    rows.replaceChildren(list);
    total.textContent = data.tasks.length + " 项任务";
    status.textContent = "本机已连接";
  } catch {
    status.textContent = "状态不可用，请刷新或从本机重新打开";
  } finally {
    refresh.disabled = false;
  }
}
refresh.addEventListener("click", () => { if (!busy) return reload(); });
reload();
