import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
const source=readFileSync(new URL("../cognitive_os/studio.js",import.meta.url),"utf8");
const lifecycle=source.slice(source.indexOf("let visit="),source.indexOf("async function api("));
const block=source.slice(source.indexOf("const remoteUploadLabels="),source.indexOf('$("assetQuery").oninput='));
function setup(){
  const calls=[],nodes=new Map(),responses=[];
  const element=(tag="",text="")=>({tag,text,children:[],textContent:"",append(...args){this.children.push(...args)},replaceChildren(...args){this.children=args}});
  const $=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id)};
  const c=vm.createContext({remote:"personal",view:"models",modelTab:"assets", $,el:element,assetBytes:n=>String(n),
    api:async(action,args)=>{calls.push({action,args});const response=responses.shift();if(response instanceof Error)throw response;return response},
    button:(label,fn)=>({label,fn}),bind:(node,fn)=>node.fn=fn,
    clearTimeout:()=>{},setTimeout:()=>1,assetList:async()=>{},problem:()=>{},confirm:()=>true,
    crypto:{randomUUID:()=>"00000000-0000-0000-0000-000000000000"},Uint8Array,btoa});
  vm.runInContext(lifecycle+"let remoteUploadTimer,remoteUploadBusy=false,remoteUploadSeq=0;\n"+block+
    "\nthis.canFinish=canFinishUpload;this.resume=resumableUpload;this.pending=remotePending;this.finish=finishRemoteUpload;",c);
  return {c,calls,nodes,responses,$};
}
const row=(state,received=8)=>({id:"abc",name:"model.gguf",sha:"a".repeat(64),size:8,received,state,source:"A",license:"demo"});
test("fully uploaded interrupted, failed and receiving can finish without retransmission",()=>{
  const {c}=setup();
  for(const state of ["receiving","failed","interrupted"]){assert.equal(c.canFinish(row(state)),true);assert.equal(c.canFinish(row(state,2)),false)}
  for(const state of ["importing","done","cancelled"])assert.equal(c.canFinish(row(state)),false);
});
test("resume uses name, exact hash, size and recoverable state, fails on ambiguity",()=>{
  const {c}=setup(),r=row("receiving",4),f={name:r.name,size:r.size};
  assert.equal(c.resume([row("done"),row("cancelled"),r],f,r.sha,"A","demo"),r);
  assert.equal(c.resume([row("failed",3)],f,r.sha,"A","demo"),undefined);
  assert.throws(()=>c.resume([r,row("interrupted")],f,r.sha,"A","demo"),/多个/);
  assert.equal(c.resume([r],{...f,size:9},r.sha,"A","demo"),undefined);
});
test("identical bytes need the original provenance and permission, including after interruption",()=>{
  const {c}=setup();
  for(const state of ["receiving","importing","failed","interrupted"]){
    const r=row(state), different={...r,id:"def",license:"other"};
    assert.equal(c.resume([different,r],r,r.sha,r.source,r.license),r);
    assert.throws(()=>c.resume([r],r,r.sha,"B",r.license),/来源或许可/);
    assert.throws(()=>c.resume([r],r,r.sha,r.source,"other"),/来源或许可/);
    assert.throws(()=>c.resume([{...r,source:undefined}],r,r.sha,"A","demo"),/来源或许可/);
  }
});
function select($,r){
  $("remoteAssetFile").files=[{name:r.name,size:r.size,slice:n=>new Blob([new Uint8Array(r.size-n)])}];
  $("remoteAssetSha").value=r.sha;
  $("remoteAssetSource").value=" "+r.source;
  $("remoteAssetLicense").value=r.license+" ";
}
test("conflicting terms do not write, duplicate, cancel or finalize",async()=>{
  const {calls,responses,$}=setup(),r=row("receiving",2);
  select($,{...r,license:"other"});
  responses.push([r],[r]);
  await assert.rejects($("remoteAssetStart").fn(),/来源或许可/);
  assert.deepEqual(calls.map(x=>x.action),["assetUploads","assetUploads"]);
  const labels=$("remoteAssetPending").children[0].children.map(x=>x.text);
  assert.ok(labels.includes("许可 demo")&&labels.includes("来源 A")&&labels.includes("上传编号 abc"));
});
test("a mismatched chunk or finish receipt cannot advance the selected record",async()=>{
  for(const field of [{id:"def"},{name:"other"},{license:"other"},{source:"other"},{sha:"c".repeat(64)}]){
    const {calls,responses,$}=setup(),r=row("receiving",2);
    select($,r);
    responses.push([r],{...row("receiving"),...field},[r]);
    await assert.rejects($("remoteAssetStart").fn(),/回执不符/);
    assert.deepEqual(calls.map(x=>x.action),["assetUploads","assetUploadChunk","assetUploads"]);
  }
  const {c,responses}=setup();
  for(const receipt of [{...row("done"),id:"def"},row("done",2),{...row("importing"),source:"other"},
      {...row("done"),license:"other"}]){
    responses.push(receipt);
    await assert.rejects(c.finish(row("interrupted")),/回执不符/);
  }
  responses.push({...row("done"),license:undefined,source:undefined});
  assert.equal((await c.finish(row("interrupted"))).state,"done");
});
test("resume sends only missing bytes for the right role-local record without a new start",async()=>{
  const {calls,responses,$}=setup(),r=row("receiving",3);
  select($,r);
  responses.push([{...r,id:"xyz",source:"B"},r],row("receiving"),row("done"),[row("done")]);
  await $("remoteAssetStart").fn();
  assert.deepEqual(calls.map(x=>x.action),["assetUploads","assetUploadChunk","assetUploadFinish","assetUploads"]);
  assert.equal(calls[1].args.id,r.id);
  assert.equal(calls[1].args.offset,3);
  assert.equal(atob(calls[1].args.data).length,5);
  assert.equal(calls[2].args.id,r.id);
});
test("legacy incomplete evidence shows no unsafe one-click registration button",async()=>{
  const {c,responses,$,calls}=setup(),r={...row("interrupted"),license:undefined};
  responses.push([r]);
  await c.pending();
  assert.ok(!$("remoteAssetPending").children[0].children.some(x=>x.label==="重新校验并登记"));
  await assert.rejects(c.finish(r),/待核对/);
  assert.equal(calls.length,1);
});
test("a file slice completing after departure cannot continue, finish or cancel an upload",async()=>{
  const {c,calls,responses,$}=setup(),r=row("receiving",3);
  select($,r);
  $("remoteAssetFile").files[0].slice=()=>({arrayBuffer:async()=>{
    vm.runInContext("++visit",c);
    return new ArrayBuffer(5);
  }});
  responses.push([r]);
  await assert.rejects($("remoteAssetStart").fn(),/离开原页面/);
  assert.deepEqual(calls.map(x=>x.action),["assetUploads"]);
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
