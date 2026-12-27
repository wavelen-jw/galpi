import {attachmentNotice} from "../web/attachmentNotice.ts";
import assert from "node:assert/strict";
import test from "node:test";
import {composerDrafts} from "../web/composerDraft.ts";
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
    a.clear();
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
