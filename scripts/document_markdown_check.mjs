// Run with node scripts/document_markdown_check.mjs. Synthetic data only.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { test } from "node:test";

const files=await build({entryPoints:["web/documentMarkdown.ts"],platform:"node",format:"esm",bundle:true,write:false});
const {documentFallback: project, verifyFallback: verify} =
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
