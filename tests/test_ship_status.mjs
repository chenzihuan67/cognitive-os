import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("../cognitive_os/remote_tools.js",import.meta.url),"utf8");
const html=readFileSync(new URL("../cognitive_os/remote_tools.html",import.meta.url),"utf8");
const commit="1".repeat(40);
function fixture(api){
  const elements={releaseStatus:{},checkRelease:{}};
  const context={api,$:id=>elements[id],bind:(button,fn)=>button.click=fn};
  vm.runInNewContext(source.slice(source.indexOf("let releaseRead="),source.indexOf("async function refresh()")),context);
  return {click:elements.checkRelease.click,output:elements.releaseStatus};
}
const receipt={active:commit,previous:null,pending:null,trial:null,trusted:true,automatic:true,
  last_supervised_start:{commit,state:"ready"},restart_hold:null};

test("one status read without task, file or diagnostic requests",async()=>{
  assert.match(html,/id="checkRelease"/);
  const calls=[];
  const {click,output}=fixture(async(...args)=>{calls.push(args);return receipt});
  await click();
  assert.deepEqual(calls,[["updateStatus"]]);
  assert.match(output.textContent,/不证明持续在线/);
  assert.match(output.textContent,/不代表已授权开发/);
});

test("old response cannot replace a failed newer read",async()=>{
  let finish;
  const slow=new Promise(resolve=>{finish=resolve});
  const responses=[receipt,slow,null];
  const {click,output}=fixture(async()=>responses.shift());
  await click();
  const old=click();
  assert.doesNotMatch(output.textContent,/ready/);
  await assert.rejects(click(),/未核实/);
  finish(receipt);
  await old;
  assert.doesNotMatch(output.textContent,/ready/);
  assert.match(output.textContent,/未能核实/);
});

test("pending trial, hold and launcher mismatch remain visible",async()=>{
  const {click,output}=fixture(async()=>({...receipt,trial:commit,restart_hold:"unresolved_tasks",
    last_supervised_start:{commit:null,state:"stopped"}}));
  await click();
  for(const label of ["暂缓","等待启动确认","不一致"])assert.ok(output.textContent.includes(label));
});

test("invalid flags and incomplete responses never keep a previous ready result",async()=>{
  for(const bad of [{trusted:"false"},{active:"bad"},{last_supervised_start:{}},{restart_hold:undefined}]){
    const {click,output}=fixture(async()=>({...receipt,...bad}));
    await assert.rejects(click(),/未核实/);
    assert.doesNotMatch(output.textContent,/ready/);
  }
});

test("status-only landing and refresh omit diagnostics, task snapshots and writes",async()=>{
  const elements=new Map([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],{}]));
  const main={prepend(){},replaceChildren(...children){this.children=children}};
  const calls=[];
  const document={createElement:()=>({setAttribute(){},replaceChildren(){}}),getElementById:id=>elements.get(id),
    querySelector:selector=>selector==="main"?main:{content:"personal"}};
  const recovery=readFileSync(new URL("../cognitive_os/remote_recovery.js",import.meta.url),"utf8");
  let reads=0;
  const context=vm.createContext({document,location:{pathname:"/remote-control",hash:"#ship-status"},
    sessionStorage:new Proxy({},{ownKeys(){reads++;return []}}),
    fetch:async(url,options)=>{
      assert.equal(url,"/api");
      const {action,args}=JSON.parse(options.body);
      assert.deepEqual(args,{});
      calls.push(action);
      return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>receipt};
    }});
  vm.runInContext(recovery,context);
  vm.runInContext(source,context);
  assert.equal(reads,0);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(elements.get("releaseStatus").textContent,/ready/);
  assert.deepEqual(main.children,["heading","checkRelease","releaseStatus","status"].map(id=>elements.get(id)));
  await elements.get("checkRelease").onclick();
  assert.deepEqual(calls,["updateStatus","updateStatus"]);
});
