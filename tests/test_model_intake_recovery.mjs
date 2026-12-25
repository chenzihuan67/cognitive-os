import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
const source=readFileSync(new URL("../cognitive_os/studio.js",import.meta.url),"utf8");
const block=source.slice(source.indexOf("const remoteUploadLabels="),source.indexOf('$("assetQuery").oninput='));
function setup(){
  const calls=[],nodes=new Map(),responses=[];
  const element=(tag="",text="")=>({tag,text,children:[],textContent:"",append(...args){this.children.push(...args)},replaceChildren(...args){this.children=args}});
  const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id)};
  const c=vm.createContext({remote:"personal",view:"models", $,el:element,assetBytes:n=>String(n),
    api:async(action,args)=>{calls.push({action,args});const response=responses.shift();if(response instanceof Error)throw response;return response},
    button:(label,fn)=>({label,fn}),bind:(node,fn)=>node.fn=fn,
    clearTimeout:()=>{},setTimeout:()=>1,assetList:async()=>{},problem:()=>{},confirm:()=>true,
    crypto:{randomUUID:()=>"00000000-0000-0000-0000-000000000000"},Uint8Array,btoa});
  vm.runInContext("let remoteUploadTimer,remoteUploadBusy=false,remoteUploadSeq=0;\n"+block+
    "\nthis.canFinish=canFinishUpload;this.resume=resumableUpload;this.pending=remotePending;this.finish=finishRemoteUpload;",c);
  return {c,calls,nodes,responses,$};
}
const row=(state,received=8)=>({id:"abc",name:"model.gguf",sha:"a".repeat(64),size:8,received,state});
test("fully uploaded interrupted, failed and receiving can finish without retransmission",()=>{
  const {c}=setup();
  for(const state of ["receiving","failed","interrupted"]){assert.equal(c.canFinish(row(state)),true);assert.equal(c.canFinish(row(state,2)),false)}
  for(const state of ["importing","done","cancelled"])assert.equal(c.canFinish(row(state)),false);
});
test("resume uses name, exact hash, size and recoverable state, fails on ambiguity",()=>{
  const {c}=setup(),r=row("receiving",4),f={name:r.name,size:r.size};
  assert.equal(c.resume([row("done"),row("cancelled"),r],f,r.sha),r);
  assert.equal(c.resume([row("failed",3)],f,r.sha),undefined);
  assert.throws(()=>c.resume([r,row("interrupted")],f,r.sha),/多个/);
  assert.equal(c.resume([r],{...f,size:9},r.sha),undefined);
});
test("pending list surfaces retry and completed receipt without a new upload",async()=>{
  const {c,calls,responses,$}=setup();responses.push([row("interrupted"),row("done"),row("receiving",4)]);
  await c.pending();
  const lines=$("remoteAssetPending").children;
  assert.equal(lines.length,3);
  assert.ok(lines[0].children.some(x=>x.label==="重新校验并登记"));
  assert.ok(lines[1].children.some(x=>x.text.includes("等待续传")));
  assert.ok(lines[2].children.some(x=>x.text.includes("已校验并登记")));
  assert.deepEqual(calls.map(x=>x.action),["assetUploads"]);
});
test("finish uses existing receipt exactly once; importing and done never resubmit",async()=>{
  const {c,calls,responses,$}=setup();responses.push(row("importing"));
  await c.finish(row("interrupted"));await c.finish(row("importing"));await c.finish(row("done"));
  assert.deepEqual(calls.map(x=>x.action),["assetUploadFinish"]);
  assert.match($("remoteAssetStatus").textContent,/已校验并登记/);
});
