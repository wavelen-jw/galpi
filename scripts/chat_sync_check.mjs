import test from "node:test";
import assert from "node:assert/strict";
import { readChat, readOlder, recoveredTurnStatus } from "../web/chatSync.ts";

test("interrupted replies recover by confirmed turn, or exact direct question before start",()=>{
  for (const status of ["completed","running"]) {
    for (const parent of [null,"prior"]) {
      const turn={id:"turn",parent,question:"교육 일정",status};
      const chat={id:"chat",head:"turn",turns:[turn]};
      for (const direct of [false,true]) {
        assert.equal(recoveredTurnStatus(chat,"chat","turn",direct,"different","다른 문구"),status);
        assert.equal(recoveredTurnStatus(chat,"chat","other",direct,parent,turn.question),undefined);
      }
      assert.equal(recoveredTurnStatus(chat,"chat",undefined,true,parent,turn.question),status);
      assert.equal(recoveredTurnStatus(chat,"chat",undefined,false,parent,turn.question),undefined);
      assert.equal(recoveredTurnStatus(chat,"chat",undefined,true,"other",turn.question),undefined);
      assert.equal(recoveredTurnStatus(chat,"chat",undefined,true,parent,turn.question+" "),undefined);
    }
  }
});

test("interrupted replies reject unrelated chats, stale transcript ends and unsuccessful turns",()=>{
  const turn={id:"turn",parent:null,question:"검토",status:"running"};
  const chat={id:"chat",head:"turn",turns:[turn]};
  for (const patch of [
    {id:"different"},{head:null},{turns:[]},{turns:[turn,{...turn,id:"stale"}]},
    ...["failed","incomplete","interrupted"].map(status=>({turns:[{...turn,status}]})),
  ]) {
    for (const started of [turn.id,undefined])
      assert.equal(recoveredTurnStatus({...chat,...patch},"chat",started,true,null,turn.question),undefined);
  }
});

test("append exactly one saved child, reload on branch, scope or identity mismatch",async()=>{
  const parent={id:"p",status:"completed",workspace:"w"};
  const prev={id:"chat",head:"p",turns:[parent],has_older:true};
  const child={id:"c",parent:"p",workspace:"w",model:"solar",refs:[1]};
  const delta={id:"chat",after:"p",head:"c",turns:[child]};
  const full={id:"chat",head:"later",turns:[parent,child,{id:"later"}]};
  let paths=[];
  const get=result=>async path=>{
    paths.push(path);
    return path.includes("after=")?result:full;
  };
  const next=await readChat(get(delta),"chat",prev,"c");
  assert.deepEqual(next.turns,[parent,child]);
  assert.equal(next.turns[0],parent);
  assert.equal(prev.turns.length,1);
  assert.equal(next.has_older,true);
  assert.deepEqual(paths,["/chats/chat?after=p&limit=12"]);
  for (const patch of [{id:"other"},{after:"p2"},{head:"later"},{turns:[]},
      {turns:[{...child,parent:"other"}]},{turns:[{...child,workspace:"other"}]}]) {
    paths=[];
    assert.deepEqual(await readChat(get({...delta,...patch}),"chat",prev,"c"),full);
    assert.equal(paths.length,2);
  }
  paths=[];
  assert.deepEqual(await readChat(get(full),"chat",prev,"c"),full);
  assert.equal(paths.length,1);
  paths=[];
  await readChat(get(delta),"chat",prev);
  await readChat(get(delta),"branch",prev,"c");
  assert.deepEqual(paths,["/chats/chat?limit=12","/chats/branch?limit=12"]);
});

test("older transcript page belongs to the current head and direct predecessor", async()=>{
  const chat={id:"chat",head:"head",has_older:true,turns:[{id:"first",parent:"old"}]};
  const page={id:"chat",head:"head",before:"first",has_older:false,turns:[{id:"old"}]};
  const paths=[];
  assert.equal(await readOlder(async path=>{paths.push(path);return page;},chat),page);
  assert.deepEqual(paths,["/chats/chat?limit=12&before=first&snapshot=head"]);
  await assert.rejects(readOlder(async()=>({...page,head:"changed"}),chat));
  await assert.rejects(readOlder(async()=>({...page,turns:[{id:"wrong"}]}),chat));
});

import {uploadFiles} from "../web/uploadQueue.ts";

test("43 attachments, bounded overlap, same name versions and partial failure",async()=>{
  const files=Array.from({length:43},(_,i)=>({name:i%4 ? i+".txt":"회의.txt",i}));
  const order=[];
  const active=new Set();
  let peak=0;
  const items=await uploadFiles(files,async(file,progress)=>{
    const {i,name}=file;
    assert(!active.has(name));
    active.add(name);
    peak=Math.max(peak,active.size);
    if(name==="회의.txt") order.push(i);
    progress(20);
    await new Promise(resolve=>setTimeout(resolve,1+i%3));
    active.delete(name);
    if (i===7) throw Error("unavailable");
    return "D"+i;
  },()=>{});
  assert.equal(peak,3);
  assert.equal(items[7].error,"unavailable");
  assert.deepEqual(items.map(item=>item.id),files.map(f=>f.i===7?undefined:"D"+f.i));
  assert.deepEqual(order,files.filter(f=>f.name==="회의.txt").map(f=>f.i));
});
