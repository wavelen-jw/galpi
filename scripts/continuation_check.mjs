import assert from "node:assert/strict";
import { combinedAnswer, continuationParts } from "../web/citations.ts";

const file=(source,location="line 1")=>({source,location,title:"자료"});
const turn=(id,parent,answer,refs)=>({id,parent,answer,refs,status:"interrupted",model:"luna",
  receipts:parent?[{resumeOf:parent}]:[]});
const a=turn("a",null,"첫째 [S2] [S",[file("Da"),file("Db")]);
const b=turn("b","a","1] 둘째 [S1-S2] [S3] ",[file("Dc"),file("Db")]);
const c=turn("c","b","셋째 【S1】 [S1, S2] `[S1]` [S1](https://example.org)\n~~~\n[S1]\n~~~",
  [file("Db","line 2"),file("Da")]);
c.status="completed";
const chain=[a,b,c], saved=JSON.stringify(chain);
const result=combinedAnswer(continuationParts(chain,2));
assert.deepEqual(result.targets.map(t=>[t.turn.id,t.index,t.label]),[
  ["a",1,2],["a",0,1],["b",0,3],["b",1,2],["c",0,4],["c",0,4],["c",1,1]
]);
assert.equal(result.broken,true);
assert.match(result.body,/S3 연결 불가/);
assert.equal(JSON.stringify(chain),saved);
assert.equal(continuationParts([b,c],1),undefined);
assert.equal(continuationParts([a,c],1),undefined);
assert.equal(continuationParts([a,{...b,model:"solar"},c],2),undefined);
assert.equal(continuationParts([a,b,{...c,receipts:[]}],2),undefined);
assert.equal(combinedAnswer([{answer:"일반 ",refs:[]},{answer:"답변",refs:[]}]).body,"일반 답변");

const plainTail="순서대로 확인해야 할 검토 사항과 이전 신청 내역을 다시 확인했습니다.";
const plain=[{answer:plainTail,refs:[]},{answer:"\n"+plainTail+" 이후 내용",refs:[]}];
assert.equal(combinedAnswer(plain).body,plainTail+" 이후 내용");
assert.equal(plain[1].answer,"\n"+plainTail+" 이후 내용");
const changed=plainTail.replace("이전","이번");
assert.equal(combinedAnswer([plain[0],{answer:changed,refs:[]}]).body,plainTail+changed);

const tail="검토 결과입니다. ".repeat(6)+"[S1] 항목";
const echoed=[{answer:"시작 "+tail,refs:a.refs},{answer:"\n\n"+tail+" 마무리",refs:a.refs}];
assert.equal(combinedAnswer(echoed).targets.length,1);
echoed[1].refs=b.refs;
assert.equal(combinedAnswer(echoed).targets.length,2);

const table={...a,answer:"|근거|값|\n|---|---|\n|S1 (line 1)|45|"};
assert.equal(combinedAnswer([table,b]).targets[0].turn,table);
assert.equal(combinedAnswer([{answer:"[S2]",refs:[]}]).body,"[S2]");
console.log("PASS linked turns, split citation, reordered refs, distinct locations, bad numbers, overlap, table and literal text");
