// Run with node scripts/document_markdown_check.mjs. Synthetic data only.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { test } from "node:test";
import { literalMarkdown } from "../web/literalMarkdown.ts";

const files=await build({entryPoints:["web/documentMarkdown.ts"],platform:"node",format:"esm",bundle:true,write:false});
const {documentStructure,conversionIssue,documentFallback: project, verifyFallback: verify, plainDocument, basicReport, verifyBasic, rowsAsText} =
  await import("data:text/javascript;base64,"+Buffer.from(files.outputFiles[0].contents).toString("base64"));
const p=text=>({kind:"paragraph",text});
const table="| 구분 | 단계 |\n|---|---|\n| **자료** | 계획 > 확정 |";
test("Korean particles after emphasized percentages survive Onedit document conversion",()=>{
  const raw="# 상담 실적\n\n| 구분 | 달성률 |\n|---|---|\n| 전화 | **90%**를 달성 |\n| 방문 | **105%**를 달성 |\n\n○ **90%**를 넘김";
  const blocks=basicReport(literalMarkdown(raw)).blocks;
  assert.deepEqual(blocks[1].rows,[["구분","달성률"],["전화","90%를 달성"],["방문","105%를 달성"]]);
  assert.equal(blocks[2].text,"○ 90%를 넘김");
});
test("a proposed filename uses a safe title or topic, never table cells or a literal list",async()=>{
  const code=await build({entryPoints:["web/documentName.ts"],platform:"node",format:"esm",bundle:true,write:false});
  const {documentTitle:title}=await import("data:text/javascript;base64,"+Buffer.from(code.outputFiles[0].contents).toString("base64"));
  assert.equal(title(table,"청사 안전점검 결과를 표로 정리해줘."),"청사 안전점검 결과");
  for(const body of ["- 일정\n- 장소","○ 일정\n○ 장소","1. 일정\n2. 장소","접수가 완료됐습니다.",table]){
    assert.equal(title(body,"시민 강좌 운영"),"시민 강좌 운영");
    assert.equal(title(body,"담당 010-1111-2222"),"새 문서");
    assert.equal(title(body,"가상 user@example.org"),"새 문서");
  }
  assert.equal(title("# 청년 정책\n\n본문","복지"),"청년 정책");
  assert.equal(title("# 청년 정책\n\n본문","복지","파일 이름은 ‘청년 지원계획.hwpx’으로 해줘"),"청년 지원계획");
  assert.equal(title(table,"복지","파일명: 취약계층 지원계획\n첨부 참고"),"취약계층 지원계획");
  assert.equal(title("초안입니다.\n\n## **간부 보고자료**\n\n본문","이전 질문"),"간부 보고자료");
  assert.equal(title(table,"다음과 같이 숫자를 확인해줘"),"새 문서");
  assert.equal(title("여러분, 반갑습니다.\n\n함께해 주셔서 감사합니다.","첫 질문","첨부 세 건 중 유효한 계획을 근거로 말씀자료를 450자 이내로 작성해. 교육 일정은 제외해.","말씀자료"),"말씀자료");
  assert.equal(title(table,"시범마을"),"시범마을");
  assert.equal(title(table,"첫 질문","본문과 검토 메모의 인원과 장소를 표로 구분해 줘"),"본문과 검토 메모의 인원과 장소 구분");
  assert.equal(title(table,"첫 질문","첨부한 파일만 보고 예산 내역을 표로 정리해 줘"),"예산 내역");
  assert.equal(title(table,"첫 질문","담당 010-1111-2222"),"새 문서");
  assert.equal(title("## **주민회의 자료** [S1]","주제"),"주민회의 자료");
  assert.equal(title("# 홍길동 01012341234","주민센터 운영"),"주민센터 운영");
  assert.equal(title("## 정책: 검토/예산* 신규?"),"정책 검토 예산 신규");
  assert.equal(title("# CON"),"새 문서");
  assert.equal(title("# "+"가".repeat(100)),"가".repeat(55));
});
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

test("report clipboard keeps GFM tables, emphasis, prose and literal references",async()=>{
  const code=await build({entryPoints:["web/reportClipboard.ts"],platform:"node",format:"esm",bundle:true,write:false});
  const {reportClipboard}=await import("data:text/javascript;base64,"+Buffer.from(code.outputFiles[0].contents).toString("base64"));
  const {reportCopy}=await import("../web/citations.ts");
  const raw="|항목|인원|비고|\n|---|---|---|\n|교육|**38명** [S1]|[참고] [S1·S2]|\n\n- 경고 [S1]\n- `[S2]` [S99]";
  const {text,html}=reportClipboard(reportCopy(raw,2));
  assert.equal(text,"항목\t인원\t비고\n교육\t38명\t[참고]\n\n• 경고\n• [S2] [S99]");
  assert.match(html,/<table.*<strong>38명<\/strong>/);
  assert.doesNotMatch(html,/\[S1/);
  const linked=reportClipboard('[정상](https://example.test/report?a=1&b=2) · [내부](https://staff@example.test/document)');
  assert.equal(linked.text,"정상 · 내부");
  assert.equal(linked.html,'<p><a href="https://example.test/report?a=1&amp;b=2">정상</a> · 내부</p>');
  assert.equal(reportClipboard('[자료](https://)').html,"<p>자료</p>");
  assert.equal(reportClipboard('표시 `"&<>`').html,'<p>표시 <code>&quot;&amp;&lt;&gt;</code></p>');
  assert.doesNotMatch(reportClipboard("<img src=x onerror=alert(1)>").html,/<img/);
});

test("Onedit symbol preview validation is gated and preserves the signed inputs", async()=>{
  const code=await build({entryPoints:["web/previewSymbols.ts"],platform:"node",format:"esm",bundle:true,write:false});
  const {symbolComparison,comparisonSpec,expectedSymbols}=await import("data:text/javascript;base64,"+Buffer.from(code.outputFiles[0].contents).toString("base64"));
  const notes=["inline-latex-symbols-v1"], preview={warnings:["LATEX_SYMBOLS"]};
  assert.equal(symbolComparison([],preview),false);
  assert.equal(symbolComparison(notes,{warnings:[]}),false);
  const raw="3 $\\times$ 4, $\\downarrow$ 120명", rendered="3 × 4, ↓ 120명";
  const spec={blocks:[p(raw),{kind:"table",rows:[["단위","$\\rightarrow$"]]}]};
  const original=JSON.stringify(spec);
  const shown=[p(rendered),{kind:"table",rows:[["단위","→"]]}];
  assert.throws(()=>verifyBasic(comparisonSpec(spec,false),shown),/editor_preview_changed/);
  const expected=comparisonSpec(spec,symbolComparison(notes,preview));
  verifyBasic(expected,shown);
  assert.equal(JSON.stringify(spec),original);
  for(const replacement of ["121명","120원","120 감소"," 120명"])
    assert.throws(()=>verifyBasic(expected,[p(rendered.replace("120명",replacement)),shown[1]]),/editor_preview_changed/);
  assert.throws(()=>verifyBasic(expected,[shown[0],{kind:"table",rows:[["→","단위"]]}]),/editor_preview_changed/);
  const commands="rightarrow leftarrow leftrightarrow uparrow downarrow Rightarrow Leftarrow Leftrightarrow times div cdot pm mp le leq ge geq ne neq approx infty".split(" ");
  assert.equal(expectedSymbols(commands.map(c=>"$\\"+c+"$").join("")),"→←↔↑↓⇒⇐⇔×÷⋅±∓≤≤≥≥≠≠≈∞");
  for(const sample of ["\x60$\\times$\x60","$$\\times$$","\\$\\times$","$\\fake$","$\\times","$a \\times b$","$\\text{$\\times$}$","https://example.test/$\\times$","[표](folder/$\\times$)"])
    assert.equal(expectedSymbols(sample),sample);
  const quote="> "+raw+" 및 \x60$\\times$\x60";
  verify(project(quote),[p(rendered+" 및 $\\times$")],quote);
  assert.throws(()=>verify(project(quote),[p(rendered+" 및 ×")],quote),/editor_quote_structure/);
});

test("ordinary document preserves an explicit outline after a list or table",async()=>{
  const {documentStructure,conversionIssue}=await import("data:text/javascript;base64,"+Buffer.from(files.outputFiles[0].contents).toString("base64"));
  const table="| 구분 | 단위 |\n| --- | ---: |\n| 위 <br/> 아래 | 명 |";
  const source="1. 현황\n"+table+"\n※ 대상\nㅇ 안내\n  - 일부\nㅇ 참고";
  const copy=documentStructure(source);
  assert.equal(copy,"1. 현황\n\n"+table+"\n\n※ 대상\n\nㅇ 안내\n\n  - 일부\n\nㅇ 참고");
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
test("Inline code keeps original spacing and leaves rich blocks and formulas alone",()=>{
for(const [input,expected] of [
 ["`2025. 3. 8.`처럼","2025. 3. 8.처럼"],
 ["`기관장`처럼","기관장처럼"],
 ["수신 `○○ 시장`","수신 ○○ 시장"],
 ["수신  `○○` 시장","수신  ○○ 시장"],
 ["`X` / `Y`","X / Y"]
]) assert.equal(plainDocument(input)?.blocks[0].text,expected)
for(const text of ["**굵게** `값`","~~~\nx\n~~~","- 목록","|표|\n|--|\n|값|","문법 `$\\times$`"])assert.equal(plainDocument(text),undefined)
});

test("checklists with GFM tables preserve task states, reject unsafe blocks",()=>{
  const input=[table,table,table,"- [ ] 준비\n- [x] 완료"].join("\n\n");
  const body=documentStructure(input);
  assert.match(body,/☐ 준비/);
  assert.match(body,/☑ 완료/);
  assert.equal(basicReport(body).blocks.filter(b=>b.kind==="table").length,3);
  assert.ok(conversionIssue(input+"\n\n<div>비지원</div>"));
  assert.ok(conversionIssue(input+"\n\n~~~\n- [x] 예시\n~~~"));
});

test("previous editor kits still receive the single-line table projection",async()=>{
  const old=await build({entryPoints:["web/documentMarkdown.ts"],platform:"node",format:"esm",bundle:true,
    define:{__ONEDIT_CELL_BREAKS__:"false"},write:false});
  const previous=await import("data:text/javascript;base64,"+Buffer.from(old.outputFiles[0].contents).toString("base64"));
  const src="| 대상 | 실행 |\n| --- | --- |\n| 목록 | 준비<br>완료 |";
  assert.equal(previous.documentStructure(src),src.replace("<br>"," "));
  assert.match(previous.conversionIssue(src.replace("<br>","<br id=x>")),/HTML/);
});

test("adjacent tables and checklists retain native rows in the structured fallback",()=>{
  const tasks=Array.from({length:20},(_,i)=>"- [ ] 점검 "+i).join("\n");
  const raw=tasks+"\n"+[table,table.replace("계획 > 확정","계획<br>확정"),table].join("\n");
  const copy=documentStructure(raw);
  assert.equal(documentStructure(copy),copy);
  const blocks=basicReport(copy).blocks;
  assert.equal(blocks.filter(b=>b.kind==="table").length,3);
  assert.equal(blocks.filter(b=>b.text?.includes("☐")).length,20);
  assert.equal(blocks[21].rows[1][1],"계획\n확정");
  assert.throws(()=>basicReport(copy.replace("<br>","<br id='x'>")));
});
test("total annotations are distinct from subtotal and rate labels",async()=>{
  const {totalWarnings}=await import("../web/tableTotals.ts");
  function check(label,second="4명"){
    const rows=[["구분","인원"],["동부","2명"],["서부",second],[label,"7명"]];
    return totalWarnings({children:[{type:"element",children:rows.map(row=>({type:"element",tagName:"tr",children:
      row.map(value=>({type:"element",tagName:"td",children:[{type:"text",value}]}))}))}]});
  }
  for(const s of ["합계","합계(오기, 수정 안 함)","총계 （검토）"])assert.equal(check(s).length,1);
  for(const s of ["소계","합계액","합계 비율","누계"])assert.equal(check(s).length,0);
  assert.equal(check("합계(검토)","4건").length,0);
});
