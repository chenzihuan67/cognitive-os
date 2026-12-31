import {test} from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {randomUUID,webcrypto,createHash} from "node:crypto";
import vm from "node:vm";

const source=readFileSync(new URL("../cognitive_os/studio.js",import.meta.url),"utf8");
const make=vm.runInNewContext(source.slice(source.indexOf("function unifiedChatContext()"),source.indexOf("const chatContext="))+";unifiedChatContext",
 {crypto:{randomUUID,subtle:webcrypto.subtle},TextEncoder});
const model={name:"demo",digest:"a".repeat(64)}, role="owner";
const project="b".repeat(32),input_hash="c".repeat(64),hash="d".repeat(64);
function submit(c,q,role="owner"){
 const ticket=c.prepare(project,"exact-model",model,q);
 const request=randomUUID().replaceAll("-","");
 c.start(ticket,request,input_hash,input_hash);
 const row={id:request,project,state:"review",revoked:0,hash,
  spec:{project,request,kind:"text",name:model.name,pin:model.digest,input_hash,
    model:{chat_receipts:{version:2,role,thread:ticket.thread,question_hash:input_hash,turns:ticket.refs.map(r=>({hash:r.hash,input_hash:r.input_hash,task:r.task}))}}}};
 return {ticket,row};
}
test("first turn binds explicit thread and subsequent prompts use checked original text once",()=>{
 const c=make();const one=submit(c,"first question");
 assert.equal(one.ticket.prompt,"first question");
 assert.throws(()=>c.prepare(project,"exact-model",model,"duplicate"));
 assert.equal(c.finish(one.row,"first reply",role),true);
 const two=submit(c,"second question");
 assert.match(two.ticket.prompt,/first question/);assert.match(two.ticket.prompt,/first reply/);
 assert.equal(two.ticket.refs.length,1);assert.equal(two.ticket.thread,one.ticket.thread);
 assert.equal(c.finish(two.row,"second reply",role),true);
 const three=submit(c,"third question");
 assert.equal(three.ticket.prompt.split("first question").length,2);
 assert.equal(three.ticket.refs.length,2);
});
test("stale or mismatched receipt cannot add context; reset and role changes reject old turn",()=>{
 const c=make();const one=submit(c,"question");
 assert.equal(c.finish({...one.row,revoked:1},"bad",role),false);
 assert.equal(c.finish(one.row,"bad","personal"),false);
 c.reset();assert.equal(c.finish(one.row,"late",role),false);
 const two=submit(c,"new");assert.notEqual(two.ticket.thread,one.ticket.thread);
 assert.equal(c.finish(two.row,"answer",role),true);
 assert.equal(c.valid([two.row],project,role),true);
 assert.equal(c.valid([{...two.row,revoked:1}],project,role),false);
 assert.equal(c.valid([two.row],project,"personal"),false);
});
test("bounded context and explicit failure preserve only actual accepted receipts",()=>{
 const c=make();for(let i=0;i<6;i++){const x=submit(c,"q"+i);assert.equal(c.finish(x.row,"a"+i,role),true)}
 assert.equal(c.turns.length,4);
 assert.throws(()=>c.prepare(project,"exact-model",model,"x".repeat(16000)));
 const x=submit(c,"pending");c.knownFailure(x.row.id);assert.equal(c.pending,null);
 assert.equal(c.turns.length,4);
 const fresh=c.prepare(project,"different-model",model,"new");assert.equal(fresh.refs.length,0);
});

test("explicit history resume verifies answer and question digests and refuses stale reads",async()=>{
  const c=make(),thread=randomUUID().replaceAll("-",""),anchor=randomUUID().replaceAll("-","");
  const sha=s=>createHash("sha256").update(s).digest("hex");
  const turn={task:anchor,hash:sha("answer"),input_hash:sha("question"),user:"question",assistant:"answer"};
  const row={id:anchor,project,state:"review",revoked:0,hash:turn.hash,spec:{name:model.name,pin:model.digest,input_hash:turn.input_hash,
    model:{chat_receipts:{version:2,role,thread,question_hash:sha(turn.user),turns:[]}}}};
  const data={project,anchor,thread,role,name:model.name,pin:model.digest,turns:[turn]};
  assert.equal(await c.resume({...data,turns:[{...turn,assistant:"fake"}]},"key",[row],role,()=>true),false);
  assert.equal(await c.resume(data,"key",[row],role,()=>false),false);
  assert.equal(await c.resume(data,"key",[row],role,()=>true),true);
  assert.equal(c.prepare(project,"key",model,"next").refs[0].task,anchor);
});
