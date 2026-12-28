import test from "node:test";
import assert from "node:assert/strict";
import {dayOff,koreanToday,nextBusinessDay} from "../web/collectionDates.ts";
import {collectionDrafts} from "../web/collectionDraft.ts";

test("Seoul day rolls over at 15 UTC",()=>{
  assert.equal(koreanToday(Date.parse("2026-12-27T14:59:59Z")),"2026-12-27");
  assert.equal(koreanToday(Date.parse("2026-12-27T15:00:00Z")),"2026-12-28");
});

test("public offices skip weekends, lunar holidays and substitute holidays",()=>{
  for(const [start,expected] of [
    ["2026-12-28","2026-12-29"],["2026-12-31","2027-01-04"],["2027-01-02","2027-01-04"],
    ["2027-02-05","2027-02-10"],["2027-04-30","2027-05-04"],["2027-05-12","2027-05-14"],
    ["2027-06-04","2027-06-07"],["2027-07-16","2027-07-20"],["2027-09-13","2027-09-17"],
    ["2027-12-24","2027-12-28"],["2028-01-25","2028-01-31"],
  ])assert.equal(nextBusinessDay(start),expected);
  assert.equal(dayOff("2027-02-09"),"대체공휴일");
  assert.equal(dayOff("2027-01-02"),"주말");
});

test("collection drafts are isolated and retain only a file reference after refresh",t=>{
  const storage=new Map();
  if(!("sessionStorage" in globalThis)){globalThis.sessionStorage=undefined;t.after(()=>{delete globalThis.sessionStorage;});}
  t.mock.property(globalThis,"sessionStorage",{
    getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key),
  });
  const fields={choice:"manual",text:"나무과",editedDeadline:"2027-01-04",openAi:true,requestId:"trial"};
  const file=collectionDrafts("a");
  const contacts=new Map([["나무과",new Set(["private@example.org"])]]);
  file.save({...fields,contacts,editedRecipients:[{name:"나무과",email:"private@example.org"}]});
  assert.equal(file.current.contacts,contacts);
  assert.equal(collectionDrafts("a").current.contacts,undefined);
  assert.equal([...storage.values()][0].includes("private"),false);
  file.save({...fields,manual:{id:"abc",name:"시험.hwpx",version:3,extra:"private"}});
  assert.deepEqual(collectionDrafts("a").current.manual,{id:"abc",name:"시험.hwpx",version:3});
  assert.equal(collectionDrafts("b").current,undefined);
  const mail=collectionDrafts();
  mail.save({...fields,mail:{id:"test",recipients:["private"]}});
  assert.equal(mail.current.mail.id,"test");
  assert.equal(storage.size,1);
  assert.equal([...storage.values()][0].includes("private"),false);
  file.save({...fields,manual:new File(["private"],"local.hwpx")});
  assert.equal(file.current.manual.size,7);
  const restored=collectionDrafts("a").current;
  assert.equal(restored.manual,undefined);
  assert.equal(restored.reselect,"local.hwpx");
  assert.equal(restored.text,fields.text);
  assert.equal(restored.editedDeadline,fields.editedDeadline);
  file.save();
  assert.equal(collectionDrafts("a").current,undefined);
});

test("storage failure keeps the current collection in memory and invalidates the old copy",t=>{
  if(!("sessionStorage" in globalThis)){globalThis.sessionStorage=undefined;t.after(()=>{delete globalThis.sessionStorage;});}
  const storage=new Map();
  let full=false;
  t.mock.property(globalThis,"sessionStorage",{
    getItem:key=>storage.get(key),removeItem:key=>storage.delete(key),
    setItem(key,value){if(full)throw new Error("quota");storage.set(key,value);},
  });
  const draft=collectionDrafts("owner");
  const fields={choice:"",text:"첫 기관",openAi:false,requestId:""};
  assert.equal(draft.save(fields),true);
  full=true;
  assert.equal(draft.save({...fields,text:"둘째 기관"}),false);
  assert.equal(draft.current.text,"둘째 기관");
  assert.equal(collectionDrafts("owner").current,undefined);
  full=false;
  assert.equal(draft.save(draft.current),true);
  assert.equal(collectionDrafts("owner").current.text,"둘째 기관");
});
