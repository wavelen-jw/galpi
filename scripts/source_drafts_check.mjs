import {fileTime,localTime} from "../web/versionLabel.ts";
import {attachmentNotice,exclusionNotice,sameDocument,answerNotices,noticeExcerpt} from "../web/attachmentNotice.ts";
import assert from "node:assert/strict";
import test from "node:test";
import {composerDrafts,decodeDraft,draftPreview,fileScopeIssue} from "../web/composerDraft.ts";
import {sourceLocation,cellText} from "../web/citationDisplay.ts";

test("unsent text is local to the tab, account and chat, and can be cleared",()=>{
  const previous=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  const storage={
    setItem(key,text){this[key]=text;},
    getItem(key){return this[key]??null;},
    removeItem(key){delete this[key];},
  };
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:storage});
  try {
    const a=composerDrafts("a"), b=composerDrafts("b");
    a.write("","메모");a.write("c","후속");b.write("c","기타");
    assert.equal(composerDrafts("a").read("c"),"후속");
    assert.equal(composerDrafts(null).read("c"),"");
    assert.equal(b.read(""),"");
    assert.equal(a.read(""),"메모");
    a.remember("C0123456789abcdef","luna");
    assert.deepEqual(composerDrafts("a").resume(["luna"]),{id:"C0123456789abcdef",home:"luna"});
    assert.equal(a.resume(["solar"]),undefined);
    assert.equal(b.resume(["luna"]),undefined);
    a.remember("../other","luna");
    assert.equal(a.resume(["luna"]),undefined);
    a.remember("C0123456789abcdef","luna");
    a.remember(undefined,"luna");
    assert.equal(a.resume(["luna"]),undefined);
    a.remember("C0123456789abcdef","luna");
    a.write("","");
    assert.equal(a.read(""),"");
    const legacy={files:[],workspace:"",skill:"off"};
    a.write("context/c",JSON.stringify(legacy));
    assert.equal(a.restore("c").text,"후속");
    assert.equal(a.restore("c").context.skill,"off");
    const one=JSON.stringify({...legacy,text:"첫 초안",gaps:[{name:"A",at:0}]});
    assert.ok(a.save("c",one));
    assert.equal(a.read("c"),"");
    assert.equal(b.restore("c").text,"기타");
    const write=storage.setItem;
    storage.setItem=()=>{throw Error("QuotaExceededError");};
    assert.equal(a.save("c",JSON.stringify({...legacy,text:"다음 초안"})),false);
    assert.equal(a.restore("c").text,"첫 초안");
    assert.equal(a.restore("c").context.gaps[0].name,"A");
    storage.setItem=write;
    a.clear();
    assert.equal(a.restore("c").context,undefined);
    assert.equal(a.resume(["luna"]),undefined);
    assert.equal(a.read("c"),"");
    assert.equal(b.read("c"),"기타");
  } finally {
    if(previous)Object.defineProperty(globalThis,"sessionStorage",previous);
    else delete globalThis.sessionStorage;
  }
});
test("readable exact source locations preserve blank columns and cell values",()=>{
  assert.equal(sourceLocation("line 16"),"16행");
  assert.equal(sourceLocation("내역/row 6"),"내역 시트 · 6행");
  assert.equal(cellText("내역/row 6",'["","항목","표식",0]'),"B6  항목\nC6  표식\nD6  0");
  assert.equal(cellText("내역/row 3",JSON.stringify([...Array(26).fill(""),"값"])),"AA3  값");
  assert.match(cellText("내역/row 8",JSON.stringify({cells:["","소계","730"],cell_info:{C8:{formula:"=SUM(C6:C7)"}}})),/C8 {2}730 .*SUM.*최신 여부 미확인/);
  assert.equal(cellText("line 16",'["원문"]'),'["원문"]');
});

test("office extraction limits are described in Korean",()=>{
  const ppt=attachmentNotice({name:"deck.pptx",status:"partial",warnings:'["speaker_notes_not_extracted","visual_content_not_extracted"]'});
  assert.match(ppt,/발표자 노트/);
  assert.match(ppt,/그림/);
  assert.doesNotMatch(ppt,/not_extracted/);
  assert.match(attachmentNotice({name:"draft.hwp",status:"partial",warnings:'["hwp_layout_and_styles_unverified"]'}),/서식/);
});

test("draft context keeps exact edition order, skill revision and account scope",()=>{
  const files=[4,2].map(version=>({id:"D0123456789abcde"+version,name:"같은 파일.hwpx",version}));
  const skill={key:"planning",sha256:"a".repeat(64)};
  const data={files,skill,workspace:"w33",model:"luna"};
  assert.deepEqual(JSON.parse(JSON.stringify(decodeDraft(JSON.stringify(data)).context)),data);
  assert.equal(decodeDraft("").context,undefined);
  for(const raw of ["{",JSON.stringify({...data,model:{}}),JSON.stringify({...data,files:[files[1],files[1]]}),
    JSON.stringify({...data,skill:{key:"planning"}})])
    assert.equal(decodeDraft(raw).context.review,"invalid");
  const spaces=[{name:"w33",title:"시험 공간",discoverable:true}];
  const file={workspace:"w33"};
  assert.equal(fileScopeIssue(file,"w33",spaces),"");
  assert.equal(fileScopeIssue(file,"",spaces,true),"");
  assert.match(fileScopeIssue(file,"",spaces,false),/시험 공간/);
  assert.match(fileScopeIssue(file,"other",spaces,true),/시험 공간/);
  assert.equal(fileScopeIssue({workspace:""},"w33",spaces),"");
  assert.ok(fileScopeIssue({workspace:null},"",spaces,true));
});

test("excluding one edition identifies only surviving references from the same document",()=>{
  const old={id:"b",name:"보고.hwpx",newest:"c",version:2,workspace:"one",approved:true,series:"report"};
  const latest={...old,id:"c",version:3};
  const unrelated={...latest,id:"other",newest:"other",series:"separate",version:9};
  assert.equal(sameDocument(old,unrelated),false);
  assert.equal(sameDocument(old,{...latest,workspace:"two"}),false);
  assert.equal(sameDocument(old,{...latest,sharedTeam:"team"}),false);
  assert.match(exclusionNotice(old,[latest,unrelated]),/보고.hwpx v2를 .*v3는 계속 첨부되어 있습니다.*자동 참조/);
  assert.doesNotMatch(exclusionNotice(old,[unrelated]),/계속 첨부/);
  assert.match(exclusionNotice({...old,approved:false},[]),/자동 참조되지 않습니다/);
});

test("HWPX extraction caveats describe what to verify without declaring missing body text",()=>{
  const note=attachmentNotice({name:"문서.hwpx",status:"extracted",warnings:'["preview_incomplete_body_used","review_metadata_incomplete"]'});
  assert.match(note,/미리보기/);
  assert.match(note,/검토 메모/);
  assert.doesNotMatch(note,/_incomplete/);
});

test("library and conversation timestamps cross midnight in Seoul",()=>{
  assert.equal(fileTime(Date.parse("2026-12-30T14:49Z")),"26.12.30 23:49");
  assert.equal(fileTime(Date.parse("2026-12-31T15:00Z")),"27.01.01 00:00");
  assert.match(localTime(Date.parse("2026-12-27T14:59Z")),/27일 23:59 \(한국시간\)/);
  assert.match(localTime(Date.parse("2026-12-27T15:00Z")),/28일 00:00 \(한국시간\)/);
  assert.match(localTime(Date.parse("2026-12-28T00:59Z")),/28일 09:59 \(한국시간\)/);
});

import {collectionDrafts} from "../web/collectionDraft.ts";
test("blank chat survives opening a search hit and collection setup is independent",()=>{
  const previous=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  const data=new Map();
  const storage={setItem:(k,v)=>data.set(k,v),getItem:k=>data.get(k)??null,removeItem:k=>data.delete(k)};
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:storage});
  try {
    const manual={id:"D0123456789abcde2",name:"가상.hwpx",version:2};
    const draft={text:"자료 비교",files:[manual],skill:{key:"planning",sha256:"a".repeat(64)},workspace:""};
    assert.ok(composerDrafts("one").save("",JSON.stringify(draft)));
    const hit="C0123456789abcdef";
    composerDrafts("one").remember(hit,"luna");
    assert.equal(composerDrafts("one").restore(hit).text,"");
    assert.equal(composerDrafts("two").restore("").text,"");
    const setup={manual,choice:"manual",text:"가상기관",openAi:false,editedTitle:"연수 현황",editedDeadline:"2032-01-05",requestId:""};
    assert.ok(collectionDrafts("one").save(setup));
    assert.equal(collectionDrafts("two").current,undefined);
    assert.deepEqual(JSON.parse(JSON.stringify(collectionDrafts("one").current)),setup);
    const reviewed={...setup,text:"가상기관(총무과, 운영과)\n두번째기관"};
    assert.ok(collectionDrafts("one").save({...reviewed,confirmed:["가상기관(총무과, 운영과)","제외한기관"]}));
    assert.deepEqual(collectionDrafts("one").current.confirmed,["가상기관(총무과, 운영과)"]);
    assert.equal(collectionDrafts("two").current,undefined);
    assert.ok(collectionDrafts("one").save());
    assert.equal(collectionDrafts("one").current,undefined);
    const blank=composerDrafts("one").restore("");
    assert.equal(blank.text,draft.text);
    assert.deepEqual(blank.context.files,[manual]);
    assert.deepEqual(blank.context.skill,draft.skill);
  } finally {
    if(previous)Object.defineProperty(globalThis,"sessionStorage",previous);
    else delete globalThis.sessionStorage;
  }
});

test("local question labels prefer the first line, then the exact attachment edition",()=>{
  const context={workspace:"",files:[{name:"교육.hwpx",id:"D0123456789abcdef",version:2}]};
  assert.equal(draftPreview("  교육 검토\n둘째 줄",context),"교육 검토");
  assert.equal(draftPreview(" ",context),"교육.hwpx · v2");
  assert.equal(draftPreview("",{...context,files:[],skill:"off"}),"");
  assert.equal(draftPreview("가".repeat(42)),"가".repeat(40)+"…");
});

test("readable extraction warnings in saved answers and search preserve literal examples",()=>{
  const code="preview_incomplete_body_used";
  for(const inline of [code,"`"+code+"`","**"+code+"**"]){
    const shown=answerNotices("v3에는 "+inline+" 경고가 있어, 제공된 추출 블록 기준 비교입니다. [S4]");
    assert.ok(shown.includes("추출된 본문") && !shown.includes(code) && shown.endsWith("[S4]"));
  }
  const literal="https://example.org/"+code+" "+code+".txt other_"+code+"\n```json\n"+code+"\n```";
  assert.equal(answerNotices(literal),literal);
  assert.match(answerNotices("ocr_failed"),/문자 인식/);
  assert.equal(noticeExcerpt("…incomplete_body_used 경고"),"… 경고");
});

import {draftMode, encodeDraft, outgoingDraft, resolveDraftSkill} from "../web/composerDraft.ts";

test("only an explicit return restores choices; refresh, studio and regeneration remain distinct",()=>{
  assert.equal(draftMode(true,false,false,false),"restore");
  assert.equal(draftMode(true,false,true,false),"submitted");
  assert.equal(draftMode(true,false,true,true),"keep");
  assert.equal(draftMode(true,true,false,true),"clear");
  assert.equal(draftMode(false,false,false,false),"clear");
});

test("account-local pending questions preserve exact versions and a failed rebind leaves the original",()=>{
  const previous=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  const storage={
    setItem(key,text){this[key]=text;},
    getItem(key){return this[key]??null;},
    removeItem(key){delete this[key];},
  };
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:storage});
  try {
    const a=composerDrafts("a"), b=composerDrafts("b");
    const draft=outgoingDraft("검토",{workspace:"가상",model:"luna",
      files:[{id:"D0123456789abcdef",name:"교육.hwpx",version:2}],
      skill:{key:"planning",sha256:"a".repeat(64)},review:"selection"},true,false);
    const record=encodeDraft(draft.text,draft.context);
    assert.ok(a.save("",record));
    const original=storage.setItem;
    storage.setItem=()=>{throw Error("QuotaExceededError");};
    assert.equal(a.bindDocument("bound",record),false);
    assert.equal(a.restore("").text,"검토");
    a.stash("bound",draft);
    assert.equal(b.restore("bound").text,"");
    const later=outgoingDraft("추가 질문",draft.context,false,false);
    a.stash("bound",later);
    a.consumed("bound",draft);
    assert.equal(a.restore("bound"),later);
    a.consumed("bound",later);
    assert.equal(a.restore("bound").text,"");
    storage.setItem=original;
    assert.ok(a.bindDocument("bound",record));
    assert.equal(a.restore("").text,"");
    const saved=composerDrafts("a").restore("bound");
    assert.equal(saved.context.files[0].version,2);
    assert.deepEqual(saved.context.skill,draft.context.skill);
    assert.equal(saved.context.review,"selection");
    assert.equal(saved.correction,undefined);
    const next=outgoingDraft("다음 질문",draft.context,true,true);
    assert.deepEqual(next,{text:"다음 질문",context:{model:"luna",workspace:"",files:[]}});
    a.stash("bound",next);
    assert.equal(a.restore("bound"),next);
    a.clear();
    assert.equal(a.restore("bound").text,"");
    assert.equal(encodeDraft("",next.context),"");
  } finally {
    if(previous)Object.defineProperty(globalThis,"sessionStorage",previous);
    else delete globalThis.sessionStorage;
  }
});

test("removed or changed skills require confirmation and never switch silently",async()=>{
  const pin={key:"test",sha256:"b".repeat(64)};
  const resolve=async(key,sha)=>{assert.equal(key,pin.key);assert.equal(sha,pin.sha256);return "approved";};
  assert.deepEqual(await resolveDraftSkill(pin,resolve),{choice:"approved",lost:false});
  assert.deepEqual(await resolveDraftSkill("off",resolve),{choice:"off",lost:false});
  assert.equal((await resolveDraftSkill("reselect",resolve)).lost,true);
  assert.equal((await resolveDraftSkill(pin)).lost,true);
  assert.equal((await resolveDraftSkill(pin,async()=>{throw Error("revoked");})).lost,true);
});

import {draftFileIssue, draftFiles, unavailableFile} from "../web/composerDraft.ts";

test("saved labels never replace authorization or follow a new file edition",()=>{
  const pin={id:"D0123456789abcdef",name:"교육.hwpx",version:2};
  const current={...pin,version:3,approved:1};
  const other={...pin,id:"D0123456789abcdee",approved:1};
  const allow=()=>"";
  assert.deepEqual(draftFiles([pin.id],new Map([[pin.id,pin]]),new Map([[pin.id,current]])),[pin]);
  for(const file of [undefined,current,other,{...pin,approved:0}])
    assert.ok(unavailableFile(file,pin,true,allow));
  const file={...pin,approved:1};
  assert.equal(unavailableFile(file,pin,true,allow),false);
  assert.ok(unavailableFile(file,pin,true,()=>"다른 공간"));
  assert.ok(unavailableFile({...pin,approved:0,pending:true},pin,false,allow));
});

test("draft attachment guidance identifies the actual reason and only offers a valid recovery",()=>{
  const saved={id:"D0123456789abcdef",name:"기록.hwpx",version:2};
  const blocked={...saved,approved:0};
  const allow=()=>"";
  const other=()=>"다른 공간";
  assert.match(draftFileIssue(undefined,saved,true,allow),/접근/);
  assert.match(draftFileIssue({...blocked,version:3},saved,true,other),/선택한 버전/);
  assert.equal(draftFileIssue(blocked,saved,true,other),"다른 공간");
  assert.match(draftFileIssue(blocked,saved,true,allow),/차단을 해제/);
  assert.doesNotMatch(draftFileIssue(blocked,saved,true,allow),/다시 첨부/);
  assert.equal(draftFileIssue({...blocked,pending:true},saved,true,allow),"");
  assert.match(draftFileIssue({...blocked,pending:true},saved,false,allow),/전송을 먼저 허용/);
  assert.equal(draftFileIssue({...blocked,approved:1},saved,true,allow),"");
});
