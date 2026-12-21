import assert from "node:assert/strict";
import test from "node:test";
import { composeHint, editingOriginal, literalChange } from "../web/composeHints.ts";
import { reportCopy } from "../web/citations.ts";

test("missing current attachment and local UI questions",()=>{
  for (const q of ["첨부한 보도자료 보고 세 줄로 정리해 줘","첨부한 엑셀에서 출장비 합계 좀 알려줘"]) {
    assert.equal(composeHint(q,false),"missing");
    assert.equal(composeHint(q,true),undefined);
  }
  for (const q of ["지난번 첨부한 문서를 찾아 줘","첨부한 자료를 정리해줘\n1. 현황 2. 일정","첨부 없이 정리해 줘","첨부할 문서의 기준 알려줘"])
    assert.equal(composeHint(q,false),undefined);
  assert.equal(composeHint("파일 첨부를 못 찾겠어요. 지금 이 화면에서 어디 눌러야 돼요?",false),"attach");
  assert.equal(composeHint("오른쪽에 열린 문서를 내 컴퓨터에 한글 파일로 받으려면 어디 눌러야 돼?",true),"download");
  assert.equal(composeHint("원본 다운로드는 어떻게 하나요?",true),"original");
});
test("specific edit requires an explicit pair, with identical units",()=>{
  const q="첨부한 파일에서 정원 36명만 40명으로 바꿔서 한글 파일로 줘.";
  assert.equal(editingOriginal(q),true);
  assert.deepEqual(literalChange(q),{before:"36명",after:"40명"});
  assert.deepEqual(literalChange("2,750원을 2,970원으로 변경"),{before:"2,750원",after:"2,970원"});
  for (const other of ["12명을 15개로 변경","12명을 15명으로 변경 후 4개를 5개로 변경","36명은 예시. 정원 확대 예정"])
    assert.equal(literalChange(other),undefined);
});
test("only remove supplied trailing citations and padding, preserve code",()=>{
  const input="첫 줄 [S1] [S2]  \n두 줄 [S1–S2].  \n[S2](link) [S3]\n```\n[S1]  \n```";
  assert.equal(reportCopy(input,2),"첫 줄\n두 줄.\n[S2](link) [S3]\n```\n[S1]  \n```");
});

import {answerView,documentBody} from "../web/citations.ts";
test("project only provider tokens, retain resolvable handles and substantive English",()=>{
  const tag="\uE200cite\uE202";
  const note="Wait, need to correct the citation format. Use [S1].";
  assert.deepEqual(answerView("결론. "+tag+"turn0search1\uE201 "+note,2),{body:"결론.",broken:true});
  assert.equal(answerView(tag+"S2\uE202S1\uE201",2).body,"[S2][S1]");
  assert.deepEqual(answerView(tag+"S2\uE202S55\uE201",2),{body:"[S2]",broken:true});
  assert.equal(answerView(tag+"S2 자료 검토 중",2).body.trim(),"자료 검토 중");
  assert.equal(answerView("결론 [S1][S31][S2]",2).body,"결론 [S1][S2]");
  for (const text of ["[S2](link)","유효 [S2]","[S31](url)","| [S31] |","김**수","Please use citations in your review.",
    "~~~\n[S31]\n~~~","[보기](https://example.org/a)","코드 \x60[S31]\x60"]) assert.equal(answerView(text,2).body,text);
});
test("separate document notice, preserve ordinary prefaces and empty delivery",()=>{
  const line="현재 이 대화에서는 .hwp 파일을 직접 첨부할 수 없습니다. 아래는 최종안 본문입니다.";
  assert.equal(documentBody(line),"");
  assert.equal(documentBody(line+"\n\n## 보고서\n\n표"),"## 보고서\n\n표");
  const preface="첨부파일 처리 기준\n한글 파일은 첨부할 수 없습니다.";
  assert.equal(documentBody(preface),preface);
});
