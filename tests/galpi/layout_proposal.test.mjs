import test from "node:test";
import assert from "node:assert/strict";
import {suggestions,proposalRequest,positionSummary,previewPositions,repeatCoverage,repeatRule,toggleRepeat} from "../../web/layoutProposal.ts";

const items=["P0_1","P0_2","P0_3","P0_4"].map((id,i)=>({
  id,location:i===3?"구역 1 · 문단 7":"구역 1 · 표 1 · 1행 "+(i+1)+"열",
  hint:"문자",style:"1",length:4,sample:"유출금지"
}));
const scan={handle:"local",sha256:"abc",items};
const slots={P0_1:"신청기간",P0_2:"신청경로",P0_3:"신청방법",P0_4:"본문"};

test("table grouping sends coordinates without free text or custom keys",()=>{
  const text=proposalRequest(items,slots);
  assert.doesNotMatch(text,/유출금지|신청경로/);
  assert.match(text,/\["P0_1","P0_2","P0_3"\]/);
});

test("a shared topic becomes editable alternatives on a mapped table only",()=>{
  const raw=JSON.stringify({groups:{P0_1:"신청",P0_4:"문서"},P0_1:{duplicate:"exclude"}});
  const plan=suggestions(raw,scan,slots);
  assert.deepEqual(plan.slots,slots);
  assert.deepEqual(plan.properties,{P0_1:{duplicate:"exclude",headings:"신청, 신청 정보"}});
  const fresh=suggestions(JSON.stringify({groups:{P0_1:"교육 정보"},P0_1:{key:"장소"},P0_2:{key:"일시"}}),scan);
  assert.equal(fresh.properties.P0_1.headings,"교육, 교육 정보");
});

test("unknown locations, single fields, explicit duplication and unsafe topics are skipped",()=>{
  const raw=JSON.stringify({groups:{P0_1:"교육",X:"교육",P0_2:"<제목>"},P0_1:{duplicate:"keep"}});
  assert.deepEqual(suggestions(raw,scan,slots).properties,{P0_1:{duplicate:"keep"}});
  const one=suggestions(JSON.stringify({groups:{P0_1:"교육"},P0_1:{key:"장소"}}),scan);
  assert.deepEqual(one.properties,{});
});

test("only an explicit supported outline option changes the original alignment",()=>{
  const map=suggestions(JSON.stringify({P0_4:{key:"본문",indent:"outline"},P0_1:{key:"제목",indent:"bogus"}}),scan);
  assert.deepEqual(map.properties,{P0_4:{indent:"outline"}});
});

const positions=Array.from({length:6},(_,i)=>({
  ...items[0],id:"P1_"+i,location:`구역 2 · 표 1 · ${1+Math.floor(i/2)}행 ${1+i%2}열`
}));
const anchor=positions[2];
anchor.repeatTable={headers:["사내전용 머리글","내부 번호"],rows:2,members:positions.map(x=>x.id)};

test("a visible header leads to the blank anchor of that table only",()=>{
  const blank={...anchor,sample:"",length:0};
  const all=[...items,...positions.map(x=>x===anchor?blank:x)];
  assert.deepEqual(previewPositions(all,new Set(["P1_1"])),[positions[1],blank]);
  assert.deepEqual(previewPositions(all,new Set(["P0_2"])),[items[1]]);
  assert.deepEqual(previewPositions(all,new Set()),[]);
});

test("only a manual choice at the anchor enables repeat, including on an unmapped table",()=>{
  assert.deepEqual(toggleRepeat(anchor,{},{}),{
    slots:{P1_2:"전체"},properties:{P1_2:{tableRows:"repeat"}},removed:0
  });
  assert.throws(()=>toggleRepeat(positions[3],{},{}),/editor_table_rows/);
  const {repeatTable,...plain}=anchor;
  assert.equal(proposalRequest(positions),proposalRequest(positions.map(x=>x===anchor?plain:x)));
  const plan=suggestions(JSON.stringify({P1_2:{key:"전체",tableRows:"repeat",rowNumber:"circled"}}),{...scan,items:positions});
  assert.deepEqual(plan.properties,{});
  assert.equal(repeatCoverage(positions,plan.properties).size,0);
});

test("circled row numbering is optional and resets when repetition is disabled",()=>{
  assert.deepEqual(repeatRule(false),{tableRows:"repeat"});
  const rules={P1_2:repeatRule(true),P2_2:repeatRule()};
  assert.deepEqual(rules.P1_2,{tableRows:"repeat",rowNumber:"circled"});
  const off=toggleRepeat(anchor,{P1_2:"전체",P2_2:"전체"},rules);
  assert.deepEqual(off.properties,{P2_2:{tableRows:"repeat"}});
  const on=toggleRepeat(anchor,off.slots,off.properties);
  assert.deepEqual(on.properties,{P1_2:{tableRows:"repeat"},P2_2:{tableRows:"repeat"}});
});

test("repeat replaces header and data bindings only in the selected table and preserves prior state until accepted",()=>{
  const prior={...slots,P1_0:"제목",P1_2:"사업명",P1_3:"비우기",P1_5:"일시"};
  const rules={P0_2:{size:"fixed"},P1_1:{prefix:""},P1_2:{next:"link"},P1_3:{label:"hide"}};
  const next=toggleRepeat(anchor,prior,rules);
  assert.equal(next.removed,4);
  assert.deepEqual(next.slots,{...slots,P1_2:"전체"});
  assert.deepEqual(next.properties,{P0_2:{size:"fixed"},P1_2:{tableRows:"repeat"}});
  assert.equal(positionSummary(next.slots,next.properties),"연결·비우기 4곳 · 행 반복 표 1개");
  assert.equal(prior.P1_3,"비우기");
  assert.equal(rules.P1_2.next,"link");
  const covered=repeatCoverage([...items,...positions],next.properties);
  assert.deepEqual([...covered.values()],["머리글 유지","머리글 유지","행 반복","행 반복","행 반복","행 반복"]);
  const off=toggleRepeat(anchor,next.slots,next.properties);
  assert.deepEqual(off,{slots,properties:{P0_2:{size:"fixed"}},removed:0});
  assert.equal(positionSummary(off.slots,off.properties),"연결·비우기 4곳");
  assert.equal(repeatCoverage(positions,off.properties).size,0);
});
