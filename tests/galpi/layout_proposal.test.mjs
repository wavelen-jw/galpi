import test from "node:test";
import assert from "node:assert/strict";
import {suggestions,proposalRequest} from "../../web/layoutProposal.ts";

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
