import test from "node:test";
import assert from "node:assert/strict";
import {closeCondition, confirmDraftClose, needsUnloadWarning} from "../web/documentClose.ts";

test("startup and pending operations take priority over closing an unsaved file",()=>{
  const e={unsaved:true,canBackUp:true};
  assert.equal(closeCondition(null,true),"busy");
  assert.equal(closeCondition(null,false),"ready");
  assert.equal(closeCondition({working:true,...e},false),"busy");
  for(const state of [{operation:{}},{pendingSave:{}}]){
    assert.equal(closeCondition({...e,...state},false),"unknown");
    assert.equal(needsUnloadWarning({unchanged:true,...e,...state}),true);
  }
  assert.equal(closeCondition({...e,canBackUp:false},false),"discard");
  assert.equal(closeCondition(e,false),"checkpoint");
  assert.equal(needsUnloadWarning({...e,unchanged:true}),false);
  assert.equal(needsUnloadWarning({state:{composition:true}}),true);
  assert.equal(needsUnloadWarning(e),true);
});

test("closing checks the result of a pending undo and rejects concurrent changes",async()=>{
  for(const [before,after,accept,expected,calls] of [
    [false,true,false,true,["flush"]],
    [true,true,false,true,["flush"]],
    [true,false,true,false,["flush","review"]],
    [false,false,false,false,["flush","confirm"]],
    [false,false,true,true,["flush","confirm"]],
  ]){
    const observed=[];
    const editor={unchanged:before,run:fn=>fn(),async flushDraft(){observed.push("flush");this.unchanged=after;}};
    const permitted=await confirmDraftClose(editor,()=>observed.push("review"),()=>{
      observed.push("confirm");return accept;
    });
    assert.equal(permitted,expected);
    assert.deepEqual(observed,calls);
  }
});

test("checkpoint failure never reaches the confirmation step",async()=>{
  const e={run:fn=>fn(),flushDraft:async()=>{throw Error("DRAFT_CONFLICT");}};
  await assert.rejects(confirmDraftClose(e,assert.fail,assert.fail),/DRAFT_CONFLICT/);
});
