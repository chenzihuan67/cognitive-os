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
