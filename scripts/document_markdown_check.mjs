// Run with node scripts/document_markdown_check.mjs. Synthetic data only.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { test } from "node:test";

const files=await build({entryPoints:["web/documentMarkdown.ts"],platform:"node",format:"esm",bundle:true,write:false});
const {documentFallback: project, verifyFallback: verify, basicReport, verifyBasic, rowsAsText} =
  await import("data:text/javascript;base64,"+Buffer.from(files.outputFiles[0].contents).toString("base64"));
const p=text=>({kind:"paragraph",text});
const table="| 구분 | 단계 |\n|---|---|\n| **자료** | 계획 > 확정 |";
test("quoted disclaimer keeps strong text, headings, list, table and original",()=>{
  const answer="# 자료 정리\n\n> **유의 사항:** 협의 중입니다.\n\n## 계획\n\n- **기한:** 2월\n\n"+table;
  const saved=answer;
  const copy=project(answer);
  assert.equal(answer,saved);
  assert.equal(copy.markdown,answer.replace("> **","**"));
  assert.deepEqual(copy.paragraphs,["유의 사항: 협의 중입니다."]);
  verify(copy,[p("자료 정리"),p("유의 사항: 협의 중입니다."),p("I. 계획"),{kind:"table",rows:[]}]);
});
test("quote boundaries, multiple blocks, lazy lines and CRLF",()=>{
  const copy=project("도입\r\n>**첫째**\r\n이어서\r\n>\r\n> 둘째\r\n## 다음\r\n\r\n  > 셋째");
  assert.deepEqual(copy.paragraphs,["첫째\n이어서","둘째","셋째"]);
  assert.equal(copy.markdown,"도입\n\n**첫째**\n이어서\n\n둘째\n\n## 다음\n\n셋째");
  verify(copy,[p("도입"),p("첫째 이어서"),p("둘째"),p("다음"),p("셋째")]);
});
test("explicit hard breaks keep both sides",()=>{
  const copy=project("> **안내**  \n> 다음 달 개관");
  assert.equal(copy.markdown,"**안내**  \n다음 달 개관");
  verify(copy,[p("안내\n다음 달 개관")]);
  assert.throws(()=>verify(copy,[p("안내다음 달 개관")]),/editor_quote_structure/);
});
test("comparison symbols and escaped punctuation stay literal",()=>{
  const copy=project("# 결과\n\n> **조건:** 가 > 나\n\n\\> 원래 기호\n\n"+table);
  assert.equal(copy.markdown,"# 결과\n\n**조건:** 가 > 나\n\n\\> 원래 기호\n\n"+table);
  verify(copy,[p("결과"),p("조건: 가 > 나"),p("> 원래 기호")]);
  for(const s of ["\\> 주의","3 > 2","단위\n---","    > 들여쓴 코드",table]) assert.equal(project(s),undefined);
});
test("literal thematic breaks are checked together with quotes",()=>{
  const copy=project("> 안내\n\n---\n\n일정\n\n***\n\n"+table);
  assert.deepEqual(copy.markers,["---","***"]);
  assert.equal(copy.markdown,"안내\n\n\\-\\-\\-\n\n일정\n\n\\*\\*\\*\n\n"+table);
  verify(copy,[p("안내"),p("---"),p("일정"),p("***")]);
  assert.throws(()=>verify(copy,[p("안내"),p("***"),p("---")]),/INVALID_SPEC/);
});
test("unsupported structures are never silently discarded",()=>{
  for (const s of ["> > 더 안쪽","> - 일정","> # 문단","> "+table.replaceAll("\n","\n> "),"> ~~~\n> 보존\n> ~~~","> <b>본문</b>"])
    assert.throws(()=>project(s),/editor_quote_structure|INVALID_SPEC/);
  assert.equal(project("~~~\n> 예시\n~~~\n\n---"),undefined);
  assert.equal(project("\x60\x60\x60md\n> 예시\n\x60\x60\x60"),undefined);
});
test("missing, reordered, duplicated and table-only matches cannot validate",()=>{
  const copy=project("> 가\n>\n> 나\n>\n> 나");
  for (const blocks of [[p("나"),p("나"),p("가")],[p("가"),p("나")],[{kind:"table",rows:[["가","나","나"]]}]])
    assert.throws(()=>verify(copy,blocks),/editor_quote_structure/);
  verify(copy,[p("가"),p("나"),p("나")]);
});
test("UTF-8 document limit is rechecked after expansion",()=>{
  assert.throws(()=>project("가".repeat(174760)+"\n\n-----"),/editor_too_long/);
});

test("table fallback preserves visible cells, dates and subitems in order",()=>{
  const raw="# 일정\n\n- 2028. 1. 4. 점검\n  - 담당자 확인\n\n○ 4~8일\n○ 11~19일\n\n"+table;
  const spec=basicReport(raw);
  assert.deepEqual(spec.blocks.slice(0,-1).map(b=>b.text),["일정","- 2028. 1. 4. 점검","- 담당자 확인","○ 4~8일","○ 11~19일"]);
  assert.deepEqual(spec.blocks.at(-1).rows,[["구분","단계"],["자료","계획 > 확정"]]);
  const preview=spec.blocks.map(b=>b.text ? p(b.text) : {kind:"table",rows:b.rows});
  verifyBasic(spec,preview);
  assert.throws(()=>verifyBasic(spec,preview.slice(1)));
  assert.throws(()=>verifyBasic(spec,preview.toReversed()));
  const alt=rowsAsText(spec);
  assert.equal(alt.blocks.at(-1).text,"구분  자료  |  단계  계획 > 확정");
  verifyBasic(alt,alt.blocks.map(b=>p(b.text)));
  const changed=structuredClone(preview);
  changed.at(-1).rows[1][1]="확정";
  assert.throws(()=>verifyBasic(spec,changed));
});

test("basic preview rejects ambiguous and unsupported input",()=>{
  for(const raw of ["~~삭제~~","[문구](https://example.com)","<div>코드</div>","- [ ] 확인","![사진](a.png)","    hidden()"])
    assert.throws(()=>basicReport(raw+"\n\n"+table));
  assert.throws(()=>basicReport("단일 문장"));
  assert.throws(()=>rowsAsText(basicReport(table.replace("단계","구분"))));
});

test("only a subtitle may acquire Onedit’s heading marker",()=>{
  const spec=basicReport("# 제목\n\n## 일정\n\n보존\n\n"+table);
  const preview=[p("제목"),p("□ 일정"),p("보존"),{kind:"table",rows:spec.blocks.at(-1).rows}];
  verifyBasic(spec,preview);
  assert.throws(()=>verifyBasic(spec,preview.with(2,p("□ 보존"))));
  assert.throws(()=>verifyBasic(spec,preview.with(1,p("□ 변경"))));
});

test("ordinary document preserves an explicit outline after a list or table",async()=>{
  const {documentStructure,conversionIssue}=await import("data:text/javascript;base64,"+Buffer.from(files.outputFiles[0].contents).toString("base64"));
  const table="| 구분 | 단위 |\n| --- | ---: |\n| 위 <br/> 아래 | 명 |";
  const source="1. 현황\n"+table+"\n※ 대상\nㅇ 안내\n  - 일부\nㅇ 참고";
  const copy=documentStructure(source);
  assert.equal(copy,"1. 현황\n\n"+table.replace(" <br/> "," ")+"\n\n※ 대상\n\nㅇ 안내\n\n  - 일부\n\nㅇ 참고");
  assert.equal(documentStructure(copy),copy);
  assert.equal(conversionIssue(source),"");
  for (const raw of ["일반<br>문장","|비고<br/>확인|",table.replace("<br/>","<br onload=x>"),
    table.replace("<br/>","<a>"),table.replace("<br/>","<br><br>"),table+"\n\n<div>"]) {
    assert.match(conversionIssue(raw),/HTML/);
  }
  for(const raw of ["- 첫째\n  - 하위\n- 둘째","ㅇㅇ 유지\n※ 비고","~~~md\n"+source+"\n~~~",
      "단계 | 중간\n--- | ---\n○ 내용 | 검토\n○ 다음 | 유지",table.replace("<br/>","\x60<br/>\x60")])
    assert.equal(documentStructure(raw),raw);
});
