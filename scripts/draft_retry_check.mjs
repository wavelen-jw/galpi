import assert from "node:assert/strict";
import { fetchDraft } from "../web/draftRetry.ts";

const native = globalThis.fetch;
const url = "https://fake.galpi.test/onedit/checkpoint";
let n = 0;
async function probe(name, first, {start=false, retry=false, terminal, cancel, inactive=false} = {}) {
  const controller = new AbortController();
  const claims = JSON.stringify({sessionId:"123",binding:{mutationRevision:2},ifMatch:"v0",writeId:"w1"});
  const bytes = new Uint8Array([65,2,5]).buffer;
  const init = {method:"POST", redirect:"error", signal:controller.signal, body:start?claims:bytes, headers:start?{"Content-Type":"application/json"}:{"X-Onedit-Export":claims}};
  let calls=0, state=true;
  const endpoint = start? url+"-start" : url;
  globalThis.fetch = async (target,request) => {
    assert.equal(target,endpoint);
    assert.equal(request.signal,controller.signal);
    assert.equal(request.method,"POST");
    assert.equal(request.redirect,"error");
    if (start) assert.equal(request.body,claims);
    else {
      assert.equal(request.headers.get("X-Onedit-Export"),claims);
      assert.deepEqual([...new Uint8Array(request.body)],[65,2,5]);
    }
    calls++;
    if (calls===1) return first();
    assert.equal(calls,2);
    return new Response(JSON.stringify({ok:true}),{status:terminal??200});
  };
  if(cancel==="before")controller.abort();
  if(cancel==="during")setTimeout(()=>controller.abort(),40);
  if(inactive)setTimeout(()=>{state=false},40);
  const pending=fetchDraft(endpoint,init,()=>state);
  if(cancel||inactive) await assert.rejects(pending,{name:"AbortError"});
  else {
    const response = await pending;
    if(retry) assert.equal(response.status,terminal??200);
    if(response.ok)assert.equal((await response.json()).ok,true);
  }
  assert.equal(calls,(cancel==="before")?0:retry?2:1);
  console.log("PASS",name,calls);
  n++;
}
for(const status of [400,401,403,404,408,409,413,422,429,501,505])await probe("nontransient-"+status,()=>new Response("{}",{status}));
for(const status of [500,502,503,504])await probe("transient-"+status,()=>new Response("{}",{status}),{retry:true});
await probe("unnamed-start-503",()=>new Response("{}",{status:503}),{retry:true,start:true});
await probe("success",()=>new Response('{"ok":true}'));
await probe("network",()=>{throw new TypeError("Failed to fetch")},{retry:true});
await probe("truncated",()=>new Response('{"ok":tr'),{retry:true});
await probe("persistent",()=>new Response("{}",{status:503}),{retry:true,terminal:503});
await probe("cancel-before",()=>new Response("{}",{status:503}),{cancel:"before"});
await probe("cancel-during",()=>new Response("{}",{status:503}),{cancel:"during"});
await probe("inactive",()=>new Response("{}",{status:503}),{inactive:true,start:true});
await probe("fetch-abort",()=>{throw new DOMException("Aborted","AbortError")},{cancel:"onpost"});
globalThis.fetch=native;
console.log(n + " checks passed");

// Run the actual writer. A rejected export and a lost receipt are different
// events, even if both happen while the author continues typing.
const { DraftError, watchWorkingCopy, exportState, releaseHandle } = await import("../web/checkpoint.ts");
const original = { documentId:"doc",documentInstanceId:"open",workingCopyId:"copy",hostVersion:"v1",mutationRevision:1 };
const newer = {...original,mutationRevision:2};
for (const [binding, expected] of [[original,1],[newer,2]]) {
  let reads=0;
  const state=await exportState(original,async()=>{ reads++; return {binding}; });
  assert.deepEqual(state.binding,binding);
  assert.equal(reads,expected);
}
for (const change of [{documentId:"other"},{documentInstanceId:"new"},{workingCopyId:"different"}]) {
  const read=async()=>({binding:{...newer,...change}});
  await assert.rejects(exportState(original,read),{code:"WORKING_COPY_CHANGED"});
  await releaseHandle({request:method=>{ assert.equal(method,"getState"); return read(); }},original,"old");
}
for (const change of [{hostVersion:"v2"},{mutationRevision:0}]) {
  await assert.rejects(exportState(original,async()=>({binding:{...original,...change}})),{code:"STALE_DOCUMENT"});
}
let revision=1;
await assert.rejects(exportState(original,async()=>({binding:{...original,mutationRevision:++revision}})),{code:"EDIT_MOVED"});
assert.equal(revision,4);
for (const denied of ["getState","releaseExport"]) {
  let denials=0;
  await assert.rejects(releaseHandle({request:async method=>{
    if (method===denied) { denials++; throw new DraftError("PERMISSION_DENIED"); }
    assert.equal(method,"getState");
    return {binding:original};
  }},original,"ticket"),{code:"PERMISSION_DENIED"});
  assert.equal(denials,1);
}
console.log("PASS export checks document identity, revision, bounded reads and genuine denial");

// The authority checked the old binding, but the editor answered with a
// concurrent edit. A draft may use the new revision only after another read.
for (const phase of ["exportDocument","releaseExport"]) {
  let current=original, authority, ticket, armed=false;
  const writes=[];
  const client={
    subscribe:()=>()=>{},
    request:async(method,body,options)=>{
      if(method==="getCapabilities")return {methods:["getState","exportDocument","releaseExport"],formats:{export:["hwpx"]}};
      if(method==="getState"){
        authority=current;
        if(armed && (ticket ? "releaseExport" : "exportDocument")===phase){
          current=newer;
          armed=false;
        }
        return {binding:current,dirty:true};
      }
      assert.deepEqual(options.binding,authority);
      if(method==="exportDocument"){
        assert.equal(ticket,undefined);
        ticket="x"+current.mutationRevision;
        return {binding:current,exportRevision:current.mutationRevision,exportId:ticket,format:"hwpx",bytes:new ArrayBuffer(1),byteLength:1,sha256:"h"};
      }
      assert.equal(method,"releaseExport");
      assert.equal(body.exportId,ticket);
      ticket=undefined;
      return {};
    }
  };
  const writer=await watchWorkingCopy(client,{slot:"slot",version:"A",binding:original,put:async draft=>{
    writes.push(draft.binding);
    return {version:"B",writeId:draft.writeId,sha256:draft.sha256};
  }});
  try {
    armed=true;
    if(phase==="releaseExport")await assert.rejects(writer.flush(),{code:"EDIT_MOVED"});
    assert.equal((await writer.flush()).version,"B");
    assert.deepEqual(writes,[newer]);
    assert.equal(ticket,undefined);
    assert.equal(writer.stopped,undefined);
    console.log("PASS writer recovers from concurrent edit before",phase);
  }finally{await writer.stop();}
}

for (const change of ["typing","same","other-copy","other-base","conflict","unknown"]) {
  const binding = { documentInstanceId:"doc1",documentId:"doc",workingCopyId:"copy",hostVersion:"v1",mutationRevision:2 };
  let current = binding;
  const writes = [];
  const client = {
    subscribe:()=>()=>{},
    request:async method=>{
      switch (method) {
        case "getCapabilities":return { methods:["getState","exportDocument","releaseExport"],formats:{export:["hwpx"]} };
        case "getState":return { binding:current,dirty:true };
        case "exportDocument":return { binding:current,exportRevision:current.mutationRevision,exportId:"x",format:"hwpx",bytes:new ArrayBuffer(1),byteLength:1,sha256:"h" };
        case "releaseExport":return {};
        default:throw Error(method);
      }
    }
  };
  const writer=await watchWorkingCopy(client,{
    slot:"slot",version:"A",binding,
    put:async draft=>{
      writes.push(draft);
      if(writes.length===1){
        current={...binding,mutationRevision:change==="same"?2:3};
        if(change==="other-copy")current.workingCopyId="other";
        if(change==="other-base")current.hostVersion="v2";
        if(change==="conflict")throw new DraftError("DRAFT_CONFLICT");
        if(change==="unknown")throw new TypeError("Lost ack");
        throw new DraftError("REVISION_REJECTED");
      }
      return {version:"B",writeId:draft.writeId,sha256:draft.sha256};
    }
  });
  try {
    await assert.rejects(writer.flush());
    if(change==="typing"){
      assert.equal(writer.stopped,undefined);
      assert.equal((await writer.flush()).version,"B");
      assert.equal(writes[1].binding.mutationRevision,3);
      assert.notEqual(writes[0].writeId,writes[1].writeId);
      assert.equal(writes[1].ifMatch,"A");
    }else{
      assert.ok(writer.stopped);
      assert.equal(writer.version,"A");
      assert.equal(writes.length,1);
    }
    console.log("PASS writer",change);
  }finally{await writer.stop();}
}
