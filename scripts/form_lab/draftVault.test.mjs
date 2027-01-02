import test from "node:test";
import assert from "node:assert/strict";
import {writeTab,draftScope,draftKey,seal,unseal,ttl,valid} from "./draftVault.ts";

const link={doc:"T"+"f".repeat(16),token:"ab".repeat(32),password:"fixture",version:"edition1"};
const data=()=>({expires:Date.now()+ttl,values:{"교육 인원":"0","기타":"가상 초안"},version:link.version});
const scope="scope-one";

test("Persistent draft stores ciphertext only and reopens with the same invitation and account",async()=>{
  const key=await draftKey(link,scope);
  assert.equal(key.extractable,false);
  const d=data();
  const envelope=await seal(key,"slot", {...d,token:link.token,file:"excluded",password:"excluded"});
  assert.deepEqual(Object.keys(envelope).sort(),["body","expires","id","iv","revision"]);
  const repeated=await seal(key,"slot",d);
  assert.notDeepEqual(repeated.iv,envelope.iv);
  assert.notDeepEqual(repeated.body,envelope.body);
  const fresh=await draftKey({...link,version:"edition2"},scope);
  const {slot,...restored}=await unseal(fresh,envelope);
  assert.deepEqual(restored,d);
  assert.equal(slot.revision,envelope.revision);
});

test("Different accounts, invitations, passwords and altered metadata cannot reopen an encrypted draft",async()=>{
  const key=await draftKey(link,scope);
  const record=await seal(key,"slot",data());
  for(const other of [await draftKey(link,"scope-two"),await draftKey({...link,token:"cd".repeat(32)},scope),
    await draftKey({...link,password:"different"},scope)]){
    await assert.rejects(unseal(other,record));
  }
  for(const change of [{id:"different-slot"},{revision:crypto.randomUUID()},{expires:record.expires-1}]){
    await assert.rejects(unseal(key,{...record,...change}));
  }
});

test("Draft expires two hours after last input and does not include files or reference documents",async()=>{
  const d=data();
  assert.equal(valid(d,d.expires-1),true);
  assert.equal(valid(d,d.expires),false);
  assert.equal(valid(d,d.expires-ttl-1),false);
  assert.equal(valid({...d,values:{image:new Uint8Array(5)}}),false);
  const key=await draftKey(link,scope);
  const record=await seal(key,"slot",{...d,expires:Date.now()-1000});
  await assert.rejects(unseal(key,record),/draft_expired/);
});

test("The storage lookup is scoped to the user, document, link and trial mode, across editions",async()=>{
  const id=await draftScope(link,"member-A",false);
  assert.ok(!id.includes(link.token)&&!id.includes("member-A"));
  assert.equal(id,await draftScope({...link,version:"edition2"},"member-A",false));
  assert.notEqual(id,await draftScope(link,"member-B",false));
  assert.notEqual(id,await draftScope(link,"member-A",true));
  assert.notEqual(id,await draftScope({...link,doc:"other"},"member-A",false));
  assert.notEqual(id,await draftScope({...link,token:"cd".repeat(32)},"member-A",false));
});

test("Tab handoff requires an exact readback before removing the encrypted revision",()=>{
  const d=data(), tab=new Map();
  writeTab({setItem:(k,v)=>tab.set(k,v),getItem:k=>tab.get(k)},scope,d);
  assert.deepEqual(JSON.parse(tab.get(scope)),d);
  assert.throws(()=>writeTab({setItem(){throw Error("quota");}},scope,d),/quota/);
  assert.throws(()=>writeTab({setItem(){},getItem(){return "stale";}},scope,d),/draft_tab/);
});

test("Member sign-out clears only that member's transient form inputs",async()=>{
  const {tabKey,clearFormTab}=await import("./tabStorage.ts");
  const a=tabKey(await draftScope(link,"one",false),"one");
  const b=tabKey(await draftScope(link,"two",false),"two");
  const guest=tabKey(await draftScope(link,"",false));
  const keep=[guest,b,"galpi:intake:pending:1:"+guest,"other",a+"-backup"];
  const storage=Object.assign(Object.fromEntries([...keep,a].map(k=>[k,"test"])),{
    removeItem(key){delete this[key];}
  });
  const previous=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  try{
    Object.defineProperty(globalThis,"sessionStorage",{value:storage,configurable:true});
    clearFormTab(null);
    assert.equal(storage[a],"test");
    clearFormTab("one");
    assert.equal(storage[a],undefined);
    for(const k of keep)assert.equal(storage[k],"test");
  }finally{
    if(previous)Object.defineProperty(globalThis,"sessionStorage",previous);
    else delete globalThis.sessionStorage;
  }
});
