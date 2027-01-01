// Synthetic DOM contract only. No browser, model or real session.
import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const source = name => readFileSync(new URL("../cognitive_os/" + name, import.meta.url), "utf8");
const html = source("studio.html");
const script = source("task_core/overview.js");

function element(tag) {
  return {
    tag, children: [], dataset: {}, attributes: {},
    setAttribute(name, value) { this.attributes[name] = String(value); },
    querySelectorAll(selector) {
      assert.match(selector, /^[a-z]+$/);
      const descendants = node => node.children.flatMap(child =>
        [...(child.tag === selector ? [child] : []), ...descendants(child)]);
      return descendants(this);
    },
    replaceChildren(...nodes) { this.children = nodes; },
    append(...nodes) { this.children.push(...nodes); },
    addEventListener(event, callback) { this[event] = callback; }
  };
}

test("isolated Studio reads owner status only and clears stale progress after a refusal", async () => {
  const ids = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
  for (const [,key] of script.matchAll(/byId\("([^"]+)"\)/g)) assert.ok(ids[key]);
  const document = {
    getElementById: key => ids[key],
    querySelector: element,
    querySelectorAll: () => [],
    createElement: element,
    createDocumentFragment: element
  };
  const task = {id:"sample", project:"lab", state:"running", installation:{
    phase:"downloading", progress:{completed:5, total:20, phase:"downloading"}
  }};
  let permitted = true;
  const calls = [];
  const fetch = async (path, options) => {
    calls.push([path, options.headers["X-Session"], JSON.parse(options.body)]);
    return {ok:permitted, json:async () => ({read_only:true, tasks:[task]})};
  };
  await runInNewContext(script, {
    document, fetch, location:{hash:"#fixture"}, sessionStorage:{},
    history:{replaceState() {}}, window:element()
  });
  const rendered = () => ids.workspaceRows.children[0].children[0].textContent;
  assert.match(rendered(), /5 \/ 20 字节/);
  task.state = task.installation.phase = "unknown";
  task.current_attempt = "attempt";
  await ids.overviewRefresh.click();
  assert.match(rendered(), /待核实/);
  assert.doesNotMatch(rendered(), /字节/);
  assert.ok(!JSON.stringify(ids.workspaceRows).includes("核对本次停止证据"));
  permitted = false;
  await ids.overviewRefresh.click();
  assert.equal(ids.workspaceRows.children.length, 0);
  assert.match(ids.connection.textContent, /不可用/);
  assert.equal(calls.length, 3);
  for (const call of calls) assert.deepEqual(call, ["/api", "fixture", {action:"snapshot", args:{}}]);
});

test("CPU controls require separate gestures and bind the review to the observed output", async () => {
  const ids = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
  const document = {
    getElementById: key => ids[key], querySelector: element, querySelectorAll: () => [],
    createElement: tag => ({...element(), tag}), createDocumentFragment: element
  };
  const calls = [];
  let state;
  let lost = true;
  let deadline = 1;
  const fetch = async (_url, options) => {
    const {action, args} = JSON.parse(options.body);
    if (action === "snapshot") return {ok:true, json:async () => ({read_only:false, cpu_difference:true,
      tasks:state ? [{id:"t", project:"lab", state, cpu_difference:true}] : []})};
    calls.push(args);
    const states = {submit:"waiting_authorization", authorize:"queued", execute:"review", review:"accepted"};
    state = states[args.operation] || state;
    if (lost) { lost=false; throw Error("lost response"); }
    return {ok:true, json:async () => ({task:"t", state, values:[84,37], deadline, approved_pin:"version", until:deadline,
      fingerprint:"spec", pin:"version", revision:1, attempt:"one", artifact_digest:"output", result:47})};
  };
  await runInNewContext(script, {document, fetch, location:{hash:"#fixture"}, sessionStorage:{},
    history:{replaceState() {}}, window:element(), crypto:{randomUUID:() => "1".repeat(32)}});
  const all = node => [node, ...node.children.flatMap(all)];
  const controls = () => all(ids.workspaceRows);
  const click = label => controls().find(node => node.textContent === label).click();
  const inputs = () => controls().filter(node => node.tag === "input");
  assert.equal(calls.length, 0);
  inputs()[0].value = "84";
  inputs()[1].value = "37";
  await click("提交差值计算");
  await click("提交差值计算");
  assert.deepEqual(calls[0], calls[1]);
  await click("核对计算");
  assert.ok(controls().some(node => node.textContent?.includes("任务已过截止时间")));
  assert.ok(!controls().some(node => node.textContent === "确认授权一次"));
  deadline = calls[0].deadline;
  for (const label of ["确认授权一次","执行已授权计算","确认验收"]) {
    await click("核对计算");
    if (label === "确认验收") inputs().at(-1).value = "47";
    await click(label);
  }
  assert.deepEqual(calls.map(c => c.operation), ["submit","submit","inspect","inspect","authorize","inspect",
    "execute","inspect","review"]);
  assert.deepEqual(calls.at(-1), {operation:"review", task:"t", attempt:"one",
    artifact_digest:"output", expected:47, accept:true, confirmed:true});
});

test("T4 workbench panel shows active nodes, pause reasons, unknown metrics, and disables future rooms", async () => {
  const ids = Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(m => [m[1], element()]));
  const document = {
    getElementById: key => ids[key], querySelector: element, querySelectorAll: () => [],
    createElement: tag => ({...element(), tag}), createDocumentFragment: element
  };
  const fetch = async () => ({
    ok: true,
    json: async () => ({
      read_only: true,
      tasks: [{id: "t1", project: "install_lab", state: "running"}],
      workbench: {
        nodes: [{resource: "gpu:0", node: "local-synthetic-installer", phase: "running"}],
        pause_reasons: ["unresolved_tasks", "waiting_resource"],
        metrics: {gpu: {available: false, status: "unknown"}, cost: {status: "unknown"}},
        rooms: [
          {id: "tasks", label: "任务中心", enabled: true},
          {id: "external_agents", label: "外部代理与算力", enabled: false, reason: "待接入"},
          {id: "multimodal_domains", label: "预留范围", enabled: true},
          {id: "constructor", label: "未知范围", enabled: true},
        ],
      },
    }),
  });
  await runInNewContext(script, {
    document, fetch, location: {hash: "#fixture"}, sessionStorage: {},
    history: {replaceState() {}}, window: element(),
  });
  const all = node => [node, ...node.children.flatMap(all)];
  const nodes = all(ids.workspaceRows);
  const texts = nodes.map(n => n.textContent || "").join("\n");
  assert.match(texts, /gpu:0@local-synthetic-installer/);
  assert.match(texts, /存在未确认结束任务/);
  assert.match(texts, /GPU 指标：未知 · 成本指标：未知/);
  const buttons = nodes.filter(n => n.tag === "button");
  const enabledBtn = buttons.find(b => b.textContent === "任务中心");
  const disabledBtn = buttons.find(b => b.textContent === "外部代理与算力（未开放）");
  assert.equal(enabledBtn.disabled, false);
  assert.equal(disabledBtn.disabled, true);
  for (const name of ["预留范围", "未知范围"]) {
    const button = buttons.find(b => b.textContent === name + "（未开放）");
    assert.equal(button.disabled, true);
    assert.equal(button.click, undefined);
  }
});

test("note conflict preview combines only clearly separated edits to the same base", () => {
  const fn = script.slice(script.indexOf("function differingRange"), script.indexOf("function showWritingDiff"));
  const merge = runInNewContext(fn + "\nseparatedEdits", {TextEncoder});
  for (const [a,b] of [["甲 A 🪴 B","A 🪴 B 乙"],["A 🪴 B 乙","甲 A 🪴 B"]])
    assert.equal(merge("A 🪴 B", a, b), "甲 A 🪴 B 乙");
  assert.equal(merge("A 🪴 B", "C 🪴 B", "A 🪴 D"), "C 🪴 D");
  assert.equal(merge("A 🪴 B", "🪴 B", "A 🪴 D"), "🪴 D");
  assert.equal(merge("AB", "CB", "AD"), null);
  assert.equal(merge("ABC", "AC", "ADC"), null);
  assert.equal(merge("ABC", "ABC", "XBC"), null);
  assert.equal(merge("ABC", "AXBC", "AYBC"), null);
  assert.equal(merge("ABBCDE", "ABCDE", "ABBCDF"), null);
  assert.equal(merge("ABBCDE", "ABBBCDE", "ABBCDF"), null);
  assert.equal(merge("ABC", "甲".repeat(4000)+"ABC", "ABC"+"乙".repeat(4000)), null);
});
