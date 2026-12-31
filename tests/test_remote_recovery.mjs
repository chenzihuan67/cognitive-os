import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
const source=readFileSync(new URL("../cognitive_os/remote_recovery.js",import.meta.url),"utf8");
function setup(responses){
  const calls=[];
  const element=()=>({setAttribute(){},replaceChildren(){},append(){},prepend(){},childElementCount:0});
  const context=vm.createContext({
    document:{querySelector:()=>({content:"test",prepend(){}}),createElement:element},
    sessionStorage:{setItem(){},removeItem(){}},setTimeout:fn=>fn(),TypeError,
    fetch:async(_url,options)=>{
      calls.push(JSON.parse(options.body).action);
      const value=responses.shift();
      if(value instanceof Error)throw value;
      return {status:value,ok:value===200,headers:{get:()=>"application/json"},json:async()=>({tasks:[]})};
    }
  });
  vm.runInContext(source+"\nthis.api=remoteTasks.api;",context);
  return {api:context.api,calls};
}
test("snapshot recovers once from unavailable edge",async()=>{
  const {api,calls}=setup([503,200]);
  await api("snapshot");assert.deepEqual(calls,["snapshot","snapshot"]);
});
test("diagnostics recovers once from network interruption",async()=>{
  const {api,calls}=setup([new TypeError("network"),200]);
  await api("diagnostics");assert.deepEqual(calls,["diagnostics","diagnostics"]);
});
test("read retry has a strict bound",async()=>{
  const {api,calls}=setup([502,504,200]);
  await assert.rejects(api("snapshot"));assert.deepEqual(calls,["snapshot","snapshot"]);
});
test("refused model details ask for a catalog check without requesting a task receipt",async()=>{
  for(const status of [400,403]){
    const {api,calls}=setup([status,200]);
    await assert.rejects(api("describe",{name:"fixture",kind:"text",pin:"1".repeat(64)}),e=>
      /刷新模型列表/.test(e.message)&&/权限和登录状态/.test(e.message)&&!/任务|回执/.test(e.message));
    assert.deepEqual(calls,["describe"]);
  }
});
test("auth denial never retries",async()=>{
  const {api,calls}=setup([403,200]);
  await assert.rejects(api("snapshot"));assert.deepEqual(calls,["snapshot"]);
});
test("upload write never retries",async()=>{
  const {api,calls}=setup([503,200]);
  await assert.rejects(api("assetUploadChunk"));assert.deepEqual(calls,["assetUploadChunk"]);
});
test("uncertain submit only reconciles via bounded read",async()=>{
  const {api,calls}=setup([502,503,200]);
  await assert.rejects(api("submit",{request:"12345678901234567890123456789012"}));
  assert.deepEqual(calls,["submit","snapshot","snapshot"]);
});

test("official setup progress may retry once, setup operation never retries",async()=>{
  const read=setup([503,200]);
  await read.api("engineSetupStatus");assert.deepEqual(read.calls,["engineSetupStatus","engineSetupStatus"]);
  const start=setup([503,200]);
  await assert.rejects(start.api("engineSetupStart"));assert.deepEqual(start.calls,["engineSetupStart"]);
});

const toolsSource=readFileSync(new URL("../cognitive_os/remote_tools.js",import.meta.url),"utf8");
const makeThread=vm.runInNewContext(toolsSource.slice(toolsSource.indexOf("function conversation()"),toolsSource.indexOf("const thread="))+";conversation");
const model={name:"local",digest:"a"};
test("chat includes replies only on explicit follow-up and never nests old prompts",()=>{
  const c=makeThread();
  c.prepare("p",model,"first",false).finish("answer");
  const q=c.prepare("p",model,"second",true);
  assert.match(q.prompt,/answer/);q.finish("reply");
  assert.equal(c.prepare("p",model,"third",true).prompt.split("first").length,2);
  const single=c.prepare("p",model,"fresh",false);
  assert.equal(single.prompt,"fresh");single.finish("ok");
  assert.doesNotMatch(c.prepare("p",model,"next",true).prompt,/answer/);
});
test("chat rejects crossing projects, model names and pins or restoring after reset",()=>{
  const c=makeThread();c.prepare("p",model,"a",false).finish("b");
  for(const [p,m] of [["q",model],["p",{...model,name:"other"}],["p",{...model,digest:"b"}]])
    assert.throws(()=>c.prepare(p,m,"q",true));
  const pending=c.prepare("p",model,"continue",true);c.reset();
  assert.equal(pending.finish("late"),null);assert.throws(()=>c.prepare("p",model,"q",true));
});
test("chat bounds history, refuses oversized and blank input",()=>{
  const c=makeThread();
  for(let i=0;i<6;i++)c.prepare("p",model,"turn"+i,i>0).finish("ok");
  const q=c.prepare("p",model,"next",true);
  assert.doesNotMatch(q.prompt,/turn[01]/);assert.match(q.prompt,/turn2/);
  assert.throws(()=>c.prepare("p",model,"x".repeat(16000),true));
  assert.throws(()=>c.prepare("p",model,"  ",false));
});
