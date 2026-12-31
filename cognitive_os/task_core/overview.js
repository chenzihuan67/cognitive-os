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

async function reload() {
  refresh.disabled = true;
  rows.replaceChildren();
  total.textContent = "";
  status.textContent = "正在核对";
  try {
    const response = await fetch("/api", {method:"POST",
      headers:{"Content-Type":"application/json", "X-Session":session || ""},
      body:JSON.stringify({action:"snapshot", args:{}})});
    if (!response.ok) throw Error();
    const data = await response.json();
    if (data.read_only !== true) throw Error();
    const list = document.createDocumentFragment();
    for (const task of data.tasks) {
      const item = document.createElement("article");
      item.className = "card";
      item.textContent = [task.project, labels[task.state] || task.state, task.id].join(" · ");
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
refresh.addEventListener("click", reload);
reload();
