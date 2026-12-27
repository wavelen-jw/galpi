import assert from "node:assert/strict";
import {cleanQuote, exactSpan, parseDraft, ruleText, setEvidence, withAvailable} from "../web/skillDraft.ts";

const sources={
  T1:{type:"turn",chat:"C1",id:"t1",role:"request"},
  D1:{type:"file",id:"d1",name:"안내문"},
  P1:{type:"direct",text:"제출 기한은 공휴일을 제외하고 계산해"},
};
const sample=[
  "# 접수 안내","사용 시점: 주민 접수를 안내할 때","","## 지침",
  "- 문의처를 표시합니다. [T1, D1] «T1|담당자 연락처를 마지막에» «D1|별관 열람실»",
  "- 기한을 계산합니다. [P1]","«P1|공휴일을 제외하고 계산해»",
  "- 확인된 내용만 씁니다. [T1] [D9] «D9|잘못된 출처»",
  "- 지정한 서식의 필수 열을 확인합니다. [D1] «D1|목차\n차례»",
  "- 서식을 확인합니다. [D1] «D1|누락된 따옴표",
].join("\n");
const draft=parseDraft(sample,sources);
const [first,second,third,fourth]=draft.rules;
assert.deepEqual(first.refs,["T1","D1"]);
assert.deepEqual(first.quotes,{T1:"담당자 연락처를 마지막에",D1:"별관 열람실"});
assert.deepEqual(second.quotes,{P1:"공휴일을 제외하고 계산해"});
assert.deepEqual(third.refs,["T1"]);
assert.deepEqual(fourth.quotes,{D1:"목차 차례"});
assert.equal(draft.rules.length,5);
assert.doesNotMatch(draft.rules.map(ruleText).join("\n"),/«|»|T1|담당자|별관|공휴일|잘못된|차례|따옴표/);
const abbreviated=parseDraft([
  "# 수량 대조","사용 시점: 물품 비교","","## 지침",
  "- 수량을 구분한다. [T1] «비공개 장부 37개»",
  "- 입력 단위를 쓴다. [T1, P1] «비공개 3개»",
  "- 결과는 표로 쓴다. [D1]","«비공개 양식»",
  "- 확인한 값만 쓴다. [T1] «비공개 미완료",
].join("\n"),sources);
assert.deepEqual(abbreviated.rules.map(r=>r.quotes),[{T1:"비공개 장부 37개"},{},{D1:"비공개 양식"},{}]);
assert.doesNotMatch(abbreviated.rules.map(ruleText).join("\n"),/비공개|«|»|T1|D1|P1/);
const old={...first,status:"confirmed"};
const relinked=setEvidence(old,"D1","P1","기한은 공휴일을 제외");
assert.equal(relinked.status,"pending");
assert.deepEqual(relinked.refs,["T1","P1"]);
assert.equal(relinked.quotes.D1,undefined);
assert.equal(setEvidence(relinked,"P1").quotes.P1,undefined);
assert.equal(setEvidence(setEvidence(old,"T1"),"D1").refs.length,0);
assert.equal(old.quotes.D1,"별관 열람실");

const pool=withAvailable(sources,{
  T1:{...sources.T1,role:"final"},T2:{...sources.T1},
  P1:{type:"direct",text:"다른 설명"},D1:{...sources.D1,id:"d2"}
});
assert.equal(pool.T1.role,"request");
assert.equal(pool.T2.role,"final");
assert.equal(pool.D1.id,"d1");
assert.equal(pool.D2.id,"d2");
assert.equal(pool.P2.text,"다른 설명");
assert.equal(Object.keys(pool).length,6);
const body="제외 ".repeat(1000)+"[양식] + (1.3%)\n  기한은  3일입니다.";
const quote="[양식] + (1.3%) 기한은 3일";
const span=exactSpan(body,quote);
assert.equal(cleanQuote(body.slice(span.start,span.end)),quote);
assert.equal(exactSpan(body,"기한은 4일"),undefined);
assert.equal(exactSpan(body,""),undefined);
assert.equal(exactSpan(body,"제외 ".repeat(100)),undefined);
console.log("PASS skill review citations, prompt isolation, source identity and exact matching");
