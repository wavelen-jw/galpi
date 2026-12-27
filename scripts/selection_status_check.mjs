import test from "node:test";
import assert from "node:assert/strict";
import {setTimeout as wait} from "node:timers/promises";
import {watchSelection,restriction} from "../web/selectionStatus.ts";

const caps={notes:["selection-status-v1"],methods:["getState","captureSelection","readSelection","releaseSnapshot"]};
const binding={documentId:"doc",documentInstanceId:"open",workingCopyId:"local",mutationRevision:5,hostVersion:"v1"};
const normal={canAsk:true,canEdit:true,askReason:"OK",editReason:"OK"};
const mixed={...normal,canEdit:false,editReason:"MIXED_FORMAT"};
const result=(revision,selectionStatus=normal)=>({binding,selectionRevision:revision,selectionStatus});
function makeClient(){
  const calls=[],results=[];
  let send;
  const client={
    subscribe(fn){send=fn;return ()=>{send=undefined;};},
    async request(method,options,scope){
      calls.push([method,options,scope]);
      if(method==="getState")return new Promise(resolve=>results.push(resolve));
      if(method==="captureSelection")return {snapshotId:options.purpose?"question":"edit",binding,
        selectionRevision:options.selectionRevision,sourceSha256:"content",start:2,end:8};
      if(method==="readSelection")return {text:"가상 선택"};
    }
  };
  return {client,calls,results,emit:(event,state)=>send({event,state})};
}
test("old SDK and old editor never receive selection status requests",()=>{
  const {client,calls}=makeClient();
  globalThis.__ONEDIT_210__=false;
  assert.equal(watchSelection(client,caps,()=>{}),undefined);
  globalThis.__ONEDIT_210__=true;
  assert.equal(watchSelection(client,{...caps,notes:[]},()=>{}),undefined);
  assert.equal(calls.length,0);
});

test("selection events discard late responses and do not capture text",async()=>{
  globalThis.__ONEDIT_210__=true;
  const {client,calls,emit,results}=makeClient();
  const gate=watchSelection(client,caps,()=>{});
  assert.equal(gate.disabled,true);
  emit("selection-changed");
  emit("document-changed");
  await wait(75);
  results[1](result(2,mixed));
  await wait(0);
  results[0](result(1));
  await wait(0);
  assert.deepEqual(calls.map(c=>c.slice(0,2)),Array(2).fill(["getState",{selectionStatus:true}]));
  assert.equal(gate.matches(result(2)),true);
  assert.equal(gate.matches({...result(2),binding:{...binding,hostVersion:"v2"}}),false);
  assert.match(restriction(gate.status),/질문만 가능.*서식/);
  await assert.rejects(gate.capture("edit"),/서식/);
  assert.equal(calls.length,2);
  emit("saved");
  assert.equal(gate.disabled,true);
  await wait(75);
  emit("session-closed");
  results[2](result(3));
  await wait(0);
  assert.equal(gate.disabled,true);
});

test("a question snapshot cannot be reused for editing or applied to a changed selection",async()=>{
  globalThis.__ONEDIT_210__=true;
  const {client,calls,emit,results}=makeClient();
  const gate=watchSelection(client,caps,()=>{});
  results[0](result(4));
  await wait(0);
  const snapshot=await gate.capture("ask");
  assert.deepEqual(calls[1],["captureSelection",{selectionRevision:4,purpose:"question"},{binding}]);
  const pin={mode:"ask",snapshot,read:{text:"가상 선택"}};
  await gate.switchMode(pin,"edit",120,()=>true);
  assert.equal(pin.mode,"edit");
  assert.equal(pin.snapshot.snapshotId,"edit");
  assert.deepEqual(calls[2],["captureSelection",{selectionRevision:4},{binding}]);
  assert.deepEqual(calls[4],["releaseSnapshot",{snapshotId:"question"},{binding}]);
  emit("selection-changed");
  await wait(75);
  results[1](result(5));
  await wait(0);
  await assert.rejects(gate.switchMode(pin,"ask",120,()=>true),/STALE_DOCUMENT/);
  assert.equal(pin.mode,"edit");
  assert.equal(calls.length,6);
  gate.close();
});

test("composer preview uses an ephemeral read-only snapshot and rejects late reads",async()=>{
  globalThis.__ONEDIT_210__=true;
  const {client,calls,emit,results}=makeClient();
  const gate=watchSelection(client,caps,()=>{});
  results[0](result(4));
  await wait(0);
  const view=await gate.preview();
  assert.equal(view.text,"가상 선택");
  assert.equal(view.snapshotId,undefined);
  assert.equal(calls[1][1].purpose,"question");
  assert.deepEqual(calls[2][1].context,{before:0,after:0});
  assert.equal(calls[3][0],"releaseSnapshot");
  assert.ok(gate.matches(view));
  const stale=gate.preview();
  emit("selection-changed");
  assert.equal(gate.pending,true);
  await assert.rejects(stale,/STALE_DOCUMENT/);
  assert.equal(calls.at(-1)[0],"releaseSnapshot");
  assert.equal(gate.matches(view),false);
  gate.close();
});
