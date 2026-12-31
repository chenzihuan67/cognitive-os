// Synthetic DOM contract only. No browser, model or real session.
import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const source = name => readFileSync(new URL("../cognitive_os/" + name, import.meta.url), "utf8");
const html = source("studio.html");
const script = source("task_core/overview.js");

function element() {
  return {
    children: [],
    replaceChildren(...nodes) { this.children = nodes; },
    append(node) { this.children.push(node); },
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
  await ids.overviewRefresh.click();
  assert.match(rendered(), /待核实/);
  assert.doesNotMatch(rendered(), /字节/);
  permitted = false;
  await ids.overviewRefresh.click();
  assert.equal(ids.workspaceRows.children.length, 0);
  assert.match(ids.connection.textContent, /不可用/);
  assert.equal(calls.length, 3);
  for (const call of calls) assert.deepEqual(call, ["/api", "fixture", {action:"snapshot", args:{}}]);
});
