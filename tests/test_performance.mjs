import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source=readFileSync(new URL("../cognitive_os/performance.js",import.meta.url),"utf8");
class Node {
  constructor(tag="div"){this.tagName=tag;this.children=[];this.value="";this.attributes={};this._text=""}
  set textContent(value){this._text=String(value);this.children=[]}
  get textContent(){return this._text+this.children.map(x=>x.textContent).join("")}
  append(...nodes){this.children.push(...nodes)}
  prepend(...nodes){this.children.unshift(...nodes)}
  replaceChildren(...nodes){this._text="";this.children=nodes}
  setAttribute(k,v){this.attributes[k]=v}
  descendants(tag){return this.children.flatMap(n=>[...(n.tagName===tag?[n]:[]),...n.descendants(tag)])}
}
const now=1800000000;
const metrics={"gpu.utilization":60,"gpu.memory.total":24576,"gpu.memory.free":12288,
               "gpu.memory.used":12288,"gpu.temperature":43,"gpu.power":125.5};
const current=Object.entries(metrics).map(([metric,value])=>({metric,value,resource:"gpu:0:fixture",label:"GPU-TEST",source:"nvidia-smi"}));
const series=current.map(r=>({...r,points:[{first_stamp:now-50,last_stamp:now-50,minimum:r.value,maximum:r.value,average:r.value,bucket:0,count:1},
  {first_stamp:now-40,last_stamp:now-40,minimum:r.value,maximum:r.value,average:r.value,bucket:1,count:1},
  {first_stamp:now,last_stamp:now,minimum:r.value,maximum:r.value,average:r.value,bucket:5,count:1}]}));
const fixture={schema_version:1,available:true,collector:{stale:false,latest:{stamp:now,status:"ok"}},
  sample_interval_seconds:10,start:now-50,end:now,current,series,
  active_tasks:[{task:"x".repeat(32),model:"running-fixture",kind:"text",state:"running",lane:"gpu"}],
  tasks:[{task:"t".repeat(32),model:"model-fixture:latest",kind:"text",lane:"gpu",outcome:"review",stamp:now,pin:"p".repeat(64),
    metrics:[{metric:"task.elapsed",value:5},{metric:"task.engine.duration",value:5e9},
             {metric:"task.tokens.output",value:100},{metric:"task.decode.throughput",value:25}]}]};
const tick=()=>new Promise(r=>setImmediate(r));
function setup(values,{role=null,key="fixture-token"}={}){
  const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id)};
  get("performanceRange").value="3600";
  const calls=[],listeners={},windows={};
  const ctx=vm.createContext({
    document:{getElementById:get,createElement:tag=>new Node(tag),createElementNS:(_ns,tag)=>new Node(tag),
      querySelector:q=>q.includes("remote-role")?(role?{content:role}:null):{content:key},
      addEventListener:(name,cb)=>listeners[name]=cb,hidden:false},
    sessionStorage:{getItem:()=>key},window:{addEventListener:(name,cb)=>windows[name]=cb},
    fetch:async(url,options)=>{
      calls.push([url,JSON.parse(options.body),options.headers["X-Session"]]);
      const value=values.shift();
      if(value instanceof Error)throw value;
      return {ok:true,json:async()=>value};
    },setTimeout:()=>1,clearTimeout(){}
  });
  vm.runInContext(source,ctx);
  return {get,calls,ctx,listeners,windows};
}
test("measured device, gaps, running tasks and real engine throughput use only range query",async()=>{
  const {get,calls}=setup([fixture,fixture]);await tick();
  assert.equal(get("performanceTitle").textContent,"GPU-TEST");
  const cards=get("performanceCurrent").textContent;
  assert.match(cards,/60%/);assert.match(cards,/12.0 GiB/);assert.match(cards,/125.5 W/);
  assert.equal(get("performanceCharts").descendants("svg").length,4);
  // First two observations connect, missing interval remains a separate point.
  assert.equal(get("performanceCharts").descendants("polyline").length,4);
  assert.equal(get("performanceCharts").descendants("circle").length,4);
  assert.match(get("performanceActive").textContent,/running-fixture.*运行中/);
  assert.match(get("performanceModels").textContent,/25.0 token\/s/);
  assert.match(get("performanceTasks").textContent,/执行时长 5.00 s/);
  get("performanceRange").value="86400";get("performanceRange").onchange();await tick();
  assert.deepEqual(calls.map(x=>[x[1].action,x[1].args.window_seconds]),
     [["performanceRead",3600],["performanceRead",86400]]);
});
test("stale or unavailable observations never masquerade as current state",async()=>{
  const stale={...fixture,collector:{...fixture.collector,stale:true}};
  const {get}=setup([stale,new Error("offline")]);await tick();
  assert.match(get("performanceStatus").textContent,/过期/);
  assert.doesNotMatch(get("performanceCurrent").textContent,/60%/);
  assert.equal(get("performanceCharts").descendants("svg").length,4);
  get("performanceRefresh").onclick();await tick();
  assert.match(get("performanceStatus").textContent,/暂不可用/);
  assert.equal(get("performanceCharts").descendants("svg").length,0);
  assert.doesNotMatch(get("performanceTasks").textContent,/model-fixture/);
});
test("test pages never send a private monitoring request",async()=>{
  const {get,calls}=setup([fixture],{role:"test"});await tick();
  assert.deepEqual(calls,[]);
  assert.match(get("performanceStatus").textContent,/没有私人监控读取权限/);
});

test("uncertain or failed execution retains attempt metrics but never counts as verified model performance",async()=>{
  const failed={...fixture,tasks:[{...fixture.tasks[0],outcome:"unknown"}]};
  const {get}=setup([failed]);await tick();
  assert.match(get("performanceTasks").textContent,/25.0 token\/s/);
  assert.doesNotMatch(get("performanceModels").textContent,/25.0 token\/s/);
  assert.match(get("performanceModels").textContent,/没有完整核验/);
});


test("window energy reports estimate and coverage, never invents missing energy",async()=>{
  const data={...fixture,estimated_gpu_energy:[
    {label:"GPU-TEST",estimated_wh:0.75,observed_seconds:20,coverage_fraction:0.4},
    {label:"GPU-OTHER",estimated_wh:null,observed_seconds:0,coverage_fraction:0}]};
  const {get}=setup([data,new Error("offline")]);await tick();
  assert.match(get("performanceEnergy").textContent,/0.75 Wh.*40.0%/);
  assert.match(get("performanceEnergy").textContent,/GPU-OTHER.*未知/);
  assert.match(get("performanceEnergy").textContent,/估算/);
  assert.match(get("performanceEnergy").textContent,/未观测部分未计入/);
  get("performanceRefresh").onclick();await tick();
  assert.doesNotMatch(get("performanceEnergy").textContent,/0.75 Wh/);
});
