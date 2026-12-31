import test from "node:test";
import assert from "node:assert/strict";
import {readRows,encodeRows} from "./repeatInput.ts";
import {inspectCopy,changes} from "./browser/pageReview.ts";

test("Row editing round-trips spaces, zero and missing cells without interpreting arbitrary manuscripts",()=>{
  const headers=["지역","인원"];
  const values=[["동부","0"],["  서부",""]];
  const source=encodeRows(headers,values);
  assert.deepEqual(readRows(headers,source),values);
  for(const other of ["제목\n"+source,source+"\n",source.replace("인원","인원수"),source.replace("동부","a|b"),source.replace("서부","A<br>B")]){
    assert.equal(readRows(headers,other),undefined);
  }
});

const page=(nodes)=>({type:"Body",bbox:{x:0,y:0,w:100,h:200},children:nodes});
const line=(text,x)=>({type:"TextRun",text,bbox:{x,y:2,w:20,h:10}});
test("Visible changes retain repeated values and detect overflow relative to the containing cell",()=>{
  const before=inspectCopy(page([line("교육",0),line("38명",5)]));
  const after=inspectCopy(page([line("교육",0),line("교육",5),line("40명",40)]));
  assert.equal(after.overflow,false);
  assert.deepEqual(changes(before,after).map(b=>b.text),["교육","40명"]);
  assert.equal(changes(before,after)[0].y,1);
  const cell={type:"Cell",bbox:{x:0,y:0,w:10,h:20},children:[line("긴 문장",0)]};
  assert.equal(inspectCopy(page([cell])).overflow,true);
  assert.equal(inspectCopy(page([line("용지 이탈",85)])).overflow,true);
});
