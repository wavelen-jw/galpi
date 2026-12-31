import test from "node:test";
import assert from "node:assert/strict";
import {draftScope} from "./draftVault.ts";

const first="a".repeat(64),second="b".repeat(64),sha="c".repeat(64),nonce="d".repeat(32);
const link={doc:"T1234567890123456",version:first,token:"af".repeat(32),password:"synthetic"};
const next={...link,version:second};
const scope=await draftScope(link,"fixture-user",false);
const receipt={number:1,organization:"모의기관",filename:"가상.hwpx",time:100,id:"S1"};
const accepted={version:second,latest:{confirmed:true,hash:sha,number:1,receipt}};
let attempt=0;
async function reload(api){
  const module=await import("./member.ts?reload="+(++attempt));
  module.bind({api});
  return module;
}
function storage(){
  const records=new Map();
  globalThis.sessionStorage={
    getItem:k=>records.get(k)??null,
    setItem:(k,value)=>records.set(k,value),
    removeItem:k=>records.delete(k)
  };
  return records;
}
const status=data=>new Response(JSON.stringify(data),{status:200});
const deny=code=>new Response("{}",{status:code});

test("Lost response and failed status read survive tab reload with no file, invitation or receipt retained",async()=>{
  const records=storage();
  const old=await reload(()=>{throw Error("offline");});
  old.submissionJournal(scope).remember(first,nonce);
  await assert.rejects(old.submissionStatus({...link,attempt:nonce}),/접수 상태/);
  assert.equal(records.size,1);
  const [[key,value]]=[...records];
  for(const raw of [link.doc,link.token,link.password,receipt.organization,receipt.filename,"fixture-user",sha]){
    assert.ok(!key.includes(raw)&&!value.includes(raw));
  }
  assert.deepEqual(Object.keys(JSON.parse(value)).sort(),["attempt","expires","version"]);
  let count=0;
  const fresh=await reload((path,init)=>{
    ++count;assert.equal(path,"/status");
    assert.deepEqual(JSON.parse(init.body),{...link,attempt:nonce});
    return status(accepted);
  });
  assert.deepEqual(await fresh.recoverReceipt(next,scope),receipt);
  assert.equal(count,1);
  assert.equal(await fresh.recoverReceipt(next,scope),undefined);
  assert.equal(records.size,0);
});

test("Repeated network failures preserve pending proof. No permission or expired link never yields a draft or receipt",async()=>{
  storage();
  const old=await reload();
  old.submissionJournal(scope).remember(first,nonce);
  for(const code of [503,401,403,404,410,423]){
    const fresh=await reload(()=>deny(code));
    await assert.rejects(fresh.recoverReceipt(next,scope));
    assert.ok(await fresh.draftAccessIssue(next));
    assert.equal(fresh.submissionJournal(scope).read()?.attempt,nonce);
  }
  const online=await reload(()=>status(accepted));
  assert.equal(await online.draftAccessIssue(next),"");
  assert.match(await online.draftAccessIssue(link),/판본/);
  assert.deepEqual(await online.recoverReceipt(next,scope),receipt);
});

test("No acknowledgement until the original attempt matches, no new receipt for same-file retry, intentional repeats require confirmation",async()=>{
  storage();
  const fresh=await reload(()=>status({version:first,latest:null}));
  const journal=fresh.submissionJournal(scope);
  journal.remember(first,nonce);
  assert.equal(await fresh.recoverReceipt(link,scope),undefined);
  assert.equal(journal.read().attempt,nonce);
  assert.deepEqual(fresh.submissionDecision(accepted,first,sha),{receipt,repeat:false});
  assert.throws(()=>fresh.submissionDecision(accepted,first,"other"),{status:409});
  const other={version:second,latest:{...accepted.latest,confirmed:false}};
  assert.throws(()=>fresh.submissionDecision(other,first,sha),{status:409});
  assert.deepEqual(fresh.submissionDecision(other,second,sha),{receipt:undefined,repeat:true});
  assert.deepEqual(fresh.submissionDecision(other,second,"other"),{receipt:undefined,repeat:false});
  const switched=await reload(()=>status(other));
  assert.equal(await switched.recoverReceipt(next,scope),undefined);
  assert.equal(switched.submissionJournal(scope).read(),undefined);
});

test("Newer status during reconnect, stale tab proof, malformed storage and different identities fail closed",async()=>{
  const records=storage();
  const old=await reload();
  old.submissionJournal(scope).remember(first,nonce);
  const online=await reload(()=>status(accepted));
  await assert.rejects(online.recoverReceipt(link,scope),{status:409});
  assert.equal(online.submissionJournal(await draftScope(link,"other-user",false)).read(),undefined);
  assert.equal(online.submissionJournal(await draftScope({...link,token:sha},"fixture-user",false)).read(),undefined);
  const [key]=records.keys();
  for(const invalid of ["{",JSON.stringify({attempt:nonce,version:first,expires:Date.now()-1}),
    JSON.stringify({attempt:"unexpected",version:first,expires:Date.now()+100})]){
    records.set(key,invalid);
    const fresh=await reload();
    assert.equal(fresh.submissionJournal(scope).read(),undefined);
    assert.equal(records.size,0);
  }
});

test("Unavailable tab storage retains a live retry nonce and uses server duplicate detection after a reload",async()=>{
  delete globalThis.sessionStorage;
  const fresh=await reload();
  fresh.submissionJournal(scope).remember(first,nonce);
  assert.equal(fresh.submissionJournal(scope).read().attempt,nonce);
  const reloaded=await reload();
  assert.equal(reloaded.submissionJournal(scope).read(),undefined);
  assert.equal(reloaded.submissionDecision({...accepted,latest:{...accepted.latest,confirmed:false}},second,sha).repeat,true);
});

test("Draft save guidance distinguishes permissions, storage and lost acknowledgements",async()=>{
  const {draftSaveError}=await reload(()=>{throw Error("unexpected request");});
  for(const [status,expected] of [[401,"로그인"],[403,"권한"],[413,"한도"],[422,"형식"],[429,"다른 저장"]]){
    const message=draftSaveError({status,trace:" (작업번호 ABC)",message:"private"});
    assert.ok(message.includes(expected)&&message.includes("작업번호 ABC"));
    assert.ok(!message.includes("private"));
  }
  for(const e of [new TypeError("offline"),{status:502},null]){
    assert.match(draftSaveError(e),/저장 여부를 확인하지 못했습니다/);
  }
});
