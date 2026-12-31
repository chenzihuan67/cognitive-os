// Offline wiring check of the actual Studio handlers. No network or browser storage.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../cognitive_os/studio.js"), "utf8");
const begin = source.indexOf("let localChoice=");
const end = source.indexOf("function navigate(", begin);
assert(begin > 0 && end > begin);
assert.match(source, /function navigate\([^)]*\)\{\s*leaveReview\(\)/);
assert.match(source, /function switchTo\([^)]*\)\{[^}]*navigate\(/);

async function check(exit, delayed) {
  const events = [], button = {}, listeners = {};
  let resolve;
  const opened = new Promise(done => { resolve = done; });
  const ctx = vm.createContext({
    $: id => id==="localReview"?button:{}, projectList:()=>{}, remote: false, pid: "other", project: () => ({closed:false}),
    state:{local_review:{project:"selected", offer:"one",slot:7}},
    window:{addEventListener:(key, fn) => { listeners[key] = fn; }},
    tell: () => {}, setTimeout: () => 1, clearTimeout: () => {},
    api: async (name, args, keepalive) => {
      events.push([name, JSON.stringify(args), keepalive]);
      return name === "reviewOpen" ? opened : true;
    }
  });
  vm.runInContext(source.slice(begin, end), ctx);
  ctx.drawReview();
  assert(button.hidden);
  await button.onclick();
  assert.equal(events.length, 0);
  ctx.pid = "selected";
  ctx.remote = true;
  ctx.drawReview();
  assert(button.hidden);
  ctx.remote = false;
  ctx.drawReview();
  assert(!button.hidden);
  assert.equal(button.textContent,"复核 7");
  const done = button.onclick();
  assert.equal(button.textContent,"退出 7");
  if (delayed) exit(ctx, listeners);
  resolve("ticket");
  await done;
  if (!delayed) exit(ctx, listeners);
  assert.deepEqual(events.map(e => e[0]), delayed ?
    ["reviewOpen","reviewLeave"] : ["reviewOpen","reviewHere","reviewLeave"]);
  assert.deepEqual(events.at(-1), ["reviewLeave",'{"handle":"ticket"}',true]);
  assert(button.hidden);
}

(async () => {
  for (const exit of [ctx => ctx.leaveReview(), (_, listeners) => listeners.pagehide()]) {
    await check(exit, true);
    await check(exit, false);
  }
  console.log("4 offline selection checks passed");
})().catch(error => { console.error(error); process.exitCode = 1; });
