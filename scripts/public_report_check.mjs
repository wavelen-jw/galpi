// Local, source-level checks. No server, document service or model is required.
import assert from 'node:assert/strict';
import { build } from 'esbuild';
const bundle = await build({entryPoints:['web/publicReport.ts'], platform:'node', format:'esm', bundle:true, write:false});
const {editorMarkdown,archivedReport, publicReport, onePageReview, reportFit, reportProblem, reportTitle, reportSource} = await import('data:text/javascript;base64,'+Buffer.from(bundle.outputFiles[0].contents).toString('base64'));
function render(answer,available=3) {
  const turn={answer,id:'abc',refs:Array(available).fill({source:"D1",title:"운영-초안.md",location:"p1"})};
  const copy=publicReport(turn);
  assert.equal(copy.answer,answer);
  assert.equal(turn.answer,answer);
  return copy;
}
const doc='## 현장 점검\n\n□ **점검 일정**\n\n○ **(대상)** 지역 **30곳**\n\n  - **(계획)** 정오까지\n\n  ※ 변동 가능\n\n| 시기 | 대상 |\n| --- | --- |\n| 9월 | 20곳 |';
assert.equal(render(doc).markdown,doc);
const citations={id:"refs",answer:doc+"\n\n○ 일정 [초안, S1] [S2]",refs:[
  {source:"D1",title:"운영-초안.md",location:"p1"},{source:"D2",title:"회의록",location:"p2"}]};
assert.equal(publicReport(citations).markdown,doc+"\n\n○ 일정 초안");
const sample="○ **(기준)** 예산 [S1] $\\rightarrow$ 확정 [S2].\n  - 기한 [S1][S2]\n| 수치 | 3 $\\times$ 4 [S1] |";
assert.equal(editorMarkdown(sample,citations.refs),"○ **(기준)** 예산 → 확정.\n  - 기한\n| 수치 | 3 × 4 |");
assert.equal(editorMarkdown(sample,[],true),editorMarkdown(sample,citations.refs));
assert.equal(editorMarkdown("조례 제5조 [1] [S1](url) `[S2]` $x^2$\n```\n[S1]\n```",citations.refs),
 "조례 제5조 [1] [S1](url) `[S2]` $x^2$\n```\n[S1]\n```");
assert.equal(editorMarkdown("값 $\\Rightarrow$ $\\div$ $\\uparrow$ $\\downarrow$ $\\leq$ $\\geq$",[]),"값 ⇒ ÷ ↑ ↓ ≤ ≥");
assert.equal(publicReport({...citations,refs:[{location:"unavailable"}]}).markdown,citations.answer);
for(const value of ["item[S1]", "[최종, S1]", "[S1, S99]"]) {
  const input=doc+"\n\n○ 일정 "+value;
  assert.equal(render(input).markdown,input);
}
// Chapters must survive as chapters while square tasks stay nested.
const plan = "## 독서 공간 운영\n\n### 배경\n\n○ 자료 보관\n\n### 이용 개선\n\n□ **열람실 개방**\n\n○ **(대상)** 지역 주민\n\n  - 평일 오전\n\n### 운영일\n\n| 시기 | 결과 |\n| --- | --- |\n| 9월 | 개방 |";
const native = plan.replaceAll("\n### ","\n## ");
assert.equal(render(plan).markdown,plan);
assert.equal(render(plan.replace('## 독서','# 독서')).markdown,plan);
const skipped = plan.replace("## 독서 공간 운영", "# 독서 공간 운영\n\n**담당팀**");
assert.equal(render(skipped).markdown,"#"+skipped);

assert.equal(reportSource(render(plan).markdown),native);
assert.equal(reportSource(native),native);
assert.equal(render(plan.replace('## 독서','# 독서').replaceAll('\n### ','\n## ')).markdown,plan);
for (const subhead of ["#### 열람실 개방","#### **열람실 개방**","### □ 열람실 개방","### **□ 열람실 개방**"]) {
  assert.equal(render(plan.replace("□ **열람실 개방**",subhead)).markdown,plan);
}
const numbered = "## 안내\n\n### 1. 접근\n\n### 2. 예약";
// Native H2 numbering replaces the requested digits with Roman numerals.
for (const input of [
  numbered,
  numbered.replaceAll(". "," "),
  numbered.replaceAll(". ",") "),
  "## 안내\n\n### 2. 점검\n\n○ 일정",
  "## 안내\n\n### 1. 점검\n\n□ **시설**\n\n○ 현장 확인\n\n### 2. 조치\n\n| 대상 | 시기 |\n| --- | --- |\n| 시설 | 내일 |",
]) {
  assert.equal(reportSource(render(input).markdown),input);
  assert.equal(reportSource(input),input);
}
assert.equal(reportSource("## 안내\n\n### 2. 점검\n\nㅇ 일정"),"## 안내\n\n### 2. 점검\n\nㅇ 일정");
assert.equal(render(numbered.replaceAll("### ","## ")).markdown,numbered);
assert.equal(reportSource("## 안내\n\n### 2028 계획\n\n### 2029 결과"),"## 안내\n\n## 2028 계획\n\n## 2029 결과");
assert.equal(reportSource("## 시설\n\n### 3 권역\n\n| 구분 | ### 라벨 |"),"## 시설\n\n## 3 권역\n\n| 구분 | ### 라벨 |");
assert.equal(reportSource("## 시설\n\n### 1 권역\n\n### 5 권역"),"## 시설\n\n## 1 권역\n\n## 5 권역");
const header='## 일정\n\n| 시기 | 확인 사항 |\n| --- | --- |\n';
const timeline=header+'| 모의시험<br>2027.1.4 | **접수**<br />결과 |';
const flat=render(timeline).markdown;
assert.equal(flat,timeline.replace('<br>',' ').replace('<br />',' '));
assert.equal(render(flat).markdown,flat);
assert.equal(reportProblem(flat),"");
for(const line of ['일반<br>문장','| 표가<br>아님 |','| 가<br id=x>나 | 셋 |','| 가<br onerror=x>나 | 셋 |',
    '| 가<br><br>나 | 셋 |','| 가<img>나 | 셋 |','| 가`<br>`나 | 셋 |','| 가\\<br>나 | 셋 |']) {
  const input=(line.includes('셋')?header:'## 일반\n\n')+line;
  assert.equal(render(input).markdown,input);
  assert.ok(reportProblem(render(input).markdown));
}
const calendar = "## 일정\n\n○ **12. 21.(월) | 접수**\n\n○ 12.23. 회의\n\n  - 2027. 1. 4. 배정\n\n| 날짜 | 업무 |\n|---|---|\n| 12. 23. | 설명 |";
const labelled = render(calendar).markdown;
assert.equal(labelled,calendar.replace('12. 21.(월)','[12. 21.(월)]').replace('12.23.','[12.23.]').replace('2027. 1. 4.', '[2027. 1. 4.]'));
assert.equal(render(labelled).markdown, labelled);
for(const span of ['12. 3.~4.', '12.25.~27.', '2027. 1. 11.~2. 26.', '2026. 12. 31.(목) ~ 2027. 1. 1.(금)']) {
  assert.equal(render("## 일정\n\n  - "+span+" 추진").markdown,"## 일정\n\n  - ["+span+"] 추진");
}
for (const date of ['12월 21일','2026년 12월 24일(목)','2027년 1월 4~8일','2027년 1월 11일~2월 26일','2027년 3월']) {
  for (const label of ['', ' 진행 일정']) {
    const input='## 보고\n\n○ **'+date+label+'** 접수';
    const copy=render(input).markdown;
    assert.equal(copy,input.replace(date, '['+date+']'));
    assert.equal(render(copy).markdown,copy);
  }
}
for (const literal of ['○ 2027년 3월 확대','○ **3명** 참석','○ **1월 35일** 오류','○ **13월 1일** 오류',
  '○ **12월간** 집계', '○ **12월 1일자** 공고', '○ **(일정)** 12월 1일', '  - **12월 2일** 검토']) {
  const doc='## 안건\n\n'+literal;
  assert.equal(render(doc).markdown,doc);
}
for(const word of ['1. 항목','3.14% 증가','12. 35. 범위 밖','12. 21.5 오기', '2027년 1월 4일','12. 1.2. 버전','100억 원']) {
  const line="## 본문\n\n○ "+word;
  assert.equal(render(line).markdown,line);
}
for (const date of ['9월','12월 1일','2028년 2월','1월 4~8일','2028년 1월 11일~2월 26일']) {
  const raw='## 안내\n\n○ '+date+' 현장 확인\n\n  - '+date+' 보충\n\n| 일정 | '+date+' |';
  const protectedCopy=raw.replace('○ '+date,'○ ['+date+']').replaceAll('~','\\~');
  assert.equal(reportSource(raw),protectedCopy);
  assert.equal(reportSource(protectedCopy),protectedCopy);
}
// A digit in the first run swallows the literal circle in public-report-v1.
// Numeric runs and calendar headings are protected only on the editor copy.
for (const value of ['4명 참석','3.14% 증가','13월 보고','2월부터 추진','12월간 검토','3월 35일 검토']) {
  const raw='## 계획\n\n○ '+value;
  const copy=reportSource(raw);
  assert.equal(copy,raw.replace(/^○ (\S+)/m,'○ [$1]'));
  assert.equal(reportSource(copy),copy);
  assert.equal(render(raw).answer,raw);
}
for (const value of ['동계 2월 검토','(3월) 확인','[4월] 보고','[2주](https://example.org)','**(계획)** 2주 검토']) {
  const raw='## 계획\n\n○ '+value;
  assert.equal(reportSource(raw),raw);
}
assert.equal(render('```gfm\n'+doc+'\n```').markdown,doc);
assert.equal(render(doc.replace(/^##/,'#')).markdown,doc);
assert.equal(render(doc.replace('□ **점검 일정**','## 점검 일정')).markdown,doc);
assert.equal(render(doc.replace('**(대상)**','(대상)').replace('**(계획)**','(계획)')).markdown,doc);
const fields=doc.replace('**(대상)**','**대상**:').replace('**(계획)**','**계획**：');
assert.equal(render(fields).markdown,doc);
assert.equal(render(render(fields).markdown).markdown,doc);
for(const value of ['○ **10:30** 이후', '○ **A**:B', '○ **기간(안)**: 12월',
  '  ※ **일정**: 기관별 확정', '○ **(구분)** 대안 **A**: 참고']) {
  const s=doc+'\n\n'+value;
  assert.equal(render(s).markdown,s);
}
const fieldCell=doc.replace('9월 |','**접수**: 9월 |');
assert.equal(render(fieldCell).markdown,fieldCell);
assert.equal(render(doc.replace('지역','[S1][S2] 지역').replace('30곳**','30곳** (S03)')).detached.length,3);
assert.equal(render(doc.replace('정오까지','정오까지 [S1][S02]')).markdown,doc);
assert.equal(render(doc.replace('9월 |','9월 (S01) |')).markdown,doc);
for (const id of ["(S01)", "[S1]"]) {
  const encoded=doc.replace('9월 |',id+' |');
  const copy=render(encoded);
  assert.equal(copy.markdown,encoded);
  assert.deepEqual(copy.uncertain,[id]);
  assert.deepEqual(copy.detached,[]);
}
assert.equal(render(doc+'\n\n## 작성자 메모\n문장을 다듬었습니다.').markdown,doc);
assert.equal(render(doc+'\n\n## 작성자 메모\n\n문장을 다듬었습니다.\n\n□ **지원 한계**').markdown,doc+'\n\n□ **지원 한계**');
assert.equal(render(doc+'\n\n## 작성자 메모\n\n○ 한계와 안내').markdown,doc+'\n\n○ 한계와 안내');
for (const tag of ['한계', '안내', '작성 안내', '근거', '자료 출처']) {
  const q=render(doc+'\n\n## '+tag+'\n\n○ 대상은 참여자에 한함');
  assert.deepEqual(q.uncertain,['## '+tag]);
  assert.ok(q.markdown.endsWith('○ 대상은 참여자에 한함'));
}
const law = '※ 근거: 제5조에 따른 의결';
assert.ok(render(doc+'\n\n'+law).markdown.endsWith(law));
assert.deepEqual(render(doc+'\n\n'+law).uncertain, [law]);
assert.equal(render(doc.replace('| 시기 | 대상 |\n| --- | --- |\n| 9월 | 20곳 |', '시기 | 대상\n--- | ---\n9월 | 20곳')).markdown,doc);
assert.equal(render(doc+'\n\n○ 배치 A | B').markdown,doc+'\n\n○ 배치 A | B');
assert.equal(render(doc+'\n\n---\n\n※ 원칙').markdown,doc+'\n\n  ※ 원칙');
for (const line of ['○ **(한계)** 예산이 부족하면 사업 범위를 줄인다.', '○ 현장 안내는 11월까지 진행한다.', '○ 예산 항목 (S01) 적용', '○ 종류(S01)', '○ `[S1]`', '○ [S1](https://example.org/)', '○ 자료 [S2-S99]', '○ 미분류 [S4]']) {
  assert.equal(render(doc+'\n\n'+line).markdown,doc+'\n\n'+line);
}
assert.equal(render('문장 (S01)',0).markdown,'문장 (S01)');
assert.equal(reportTitle(doc),'현장 점검');
assert.equal(reportTitle("## "+"가".repeat(95)+"𠀀부록"),"가".repeat(95)+"𠀀");
assert.equal(reportProblem(doc),'');
const periods = "○ ’25.11.~’26.3. 운영, 1~2월 접수\n\n| 구간 | 1~10% 및 20%~30% |";
assert.equal(reportSource(periods),periods.replaceAll("~","\\~"));
assert.equal(reportSource(reportSource(periods)),reportSource(periods));
const domains="○ 접수~검수 절차 개시(7월~) 및 **A~B** 구간 운영";
assert.equal(reportSource(domains), domains.replaceAll("~","\\~"));
assert.equal(reportSource(reportSource(domains)),reportSource(domains));
assert.equal(reportSource("○ **25%**임"),"○ **[25%]**&#51076;");
assert.equal(reportSource("○ **1단계 배정** 이후\n\nㅇ 2주 후\n\n○ **48시간**을 기준으로"),
  "○ **[1단계] 배정** 이후\n\nㅇ [2주] 후\n\n○ **[48시간]**&#51012; 기준으로");
assert.equal(reportSource("**신청**은 **1.2.**부터"),"**신청**은 **1.2.**&#48512;터");
assert.equal(reportSource("공무원**(본부)**만"),"공무&#50896;**(본부)**&#47564;");
assert.equal(reportSource("`**25%**임`"),"`**25%**임`");
for(const other of ["~~낡은 안~~", "1~~2","1\\~2","https://test.invalid/1~2","`4~5`"]) assert.equal(reportSource(other),other);
const square={blocks:[{kind:'paragraph',text:'1. 제목'}],layout:{blockLines:[{index:0,lineCount:1,firstPage:1}]}};
assert.equal(reportFit(square,"□ **1. 제목**").valid,false);
assert.equal(render("## 제목\n\n○ 4 . 5 . 기준 [S1].").markdown,"## 제목\n\n○ 4 . 5 . 기준.");
for (const bad of ['문서제목','## 문서제목','## 제목\n<div>본문</div>','## 제목\n```gfm\n본문\n```']) assert.ok(reportProblem(bad));
const fit=(blockLines)=>reportFit({blocks:[{kind:'paragraph',text:'제목'},{kind:'paragraph',text:' ○ 확인'},{kind:'table',rows:[['표']] }],layout:{blockLines}});
const metrics=[{index:0,lineCount:1,firstPage:1},{index:1,lineCount:2,firstPage:1},{index:2,lineCount:null,reason:'TABLE'}];
assert.equal(fit(metrics).overTarget.length,0);
assert.equal(fit(metrics).bullets.length,1);
assert.equal(fit(metrics.slice().reverse()).valid,false);
assert.equal(fit(undefined).valid,false);
for(const n of [3,4,6]){
  metrics[1].lineCount=n;
  const review=fit(metrics);
  assert.equal(review.valid,true);
  assert.deepEqual(review.overTarget.map(b=>b.count),[n]);
  assert.deepEqual(review.overLimit.map(b=>b.count),n>3 ? [n] : []);
  assert.equal(review.threeLines,n===3 ? 1 : 0);
}
for(const n of [0,null,1.9,NaN]){
  metrics[1].lineCount=n;
  assert.equal(fit(metrics).valid,false);
  assert.deepEqual(fit(metrics).overTarget,[]);
  assert.deepEqual(fit(metrics).overLimit,[]);
}
const rendered=reportFit({
  blocks:["제목","○ (결정) 안건","○ (권고) 기본안",null,"○ (운영) 시범","  - 예외","  ※ 확인"]
    .map(text=>text===null ? {kind:"table",rows:[["기한","2주"]]} : {kind:"paragraph",text}),
  layout:{pageCount:1,overflow:false,blockLines:[1,2,4,null,6,3,3].map((lineCount,index)=>
    ({index,lineCount,firstPage:lineCount===null ? null : 1}))}
});
assert.equal(rendered.valid,true);
assert.deepEqual(rendered.overLimit.map(b=>[b.page,b.index,b.count]),[[1,2,4],[1,4,6]]);
assert.equal(rendered.threeLines,2);
const runs=(seq)=>reportFit({
  blocks:Array.from(seq,(mark,i)=>mark==="|" ? {kind:"table",rows:[["표"]]} : {kind:"paragraph",text:mark+" 항목"+i}),
  layout:{blockLines:Array.from(seq,(_,index)=>({index,lineCount:1,firstPage:1}))}
});
for (const mark of ["□","○","-","※","ㅇ"]) {
  const fit=runs(mark.repeat(12));
  assert.equal(fit.needsReview,false);
  assert.equal(fit.bullets.length,12);
}
assert.equal(render("## 추진\n\nㅁ 대상\n\nㅇ 범위").markdown, "## 추진\n\n□ **대상**\n\n○ 범위");
const method={kind:"builtin",key:"policy-report",style:"public-report"};
const formatted={operation:"policy_format",result:"completed",method:"policy-report",onePage:true};
const project=(answer,receipt=formatted)=>publicReport({id:"new",answer,receipts:[receipt]});
assert.equal(project(doc).planning,true);
assert.equal(project(doc).onePage,"target");
assert.equal(project(doc,{...formatted,method:"event-plan"}).planning,false);
assert.equal(project(doc,{...formatted,method:"public-report"}).onePage,"target");
for (const row of [{onePage:true},{...formatted,result:"failed"},{...formatted,onePage:false}])
  assert.equal(project("## 한 쪽으로 작성\n\n○ 한 쪽",row).onePage,undefined);
assert.equal(project("**별첨**\n\n# 운영 방안\n\n## 검토\n\n○ 대상").markdown,
  "## **별첨** 운영 방안\n\n### 검토\n\n○ 대상");
assert.equal(project("추진 결과\n\n1. 현황\n\n○ 점검").markdown,"## 추진 결과\n\n1. 현황\n\n○ 점검");
for(const intro of ["아래와 같습니다.","ㅇ 현황","○ 사업","사례 | 현황","1. 검토"])
  assert.ok(!project(intro+"\n\n○ 적용").markdown.startsWith("## "));
const grid="| 방법 | 기간 | 인원 |\n|---|---|---:|\n| **운영** | 2주 | 5명 |\n| 검토 | 3주 | 2명 |";
for (const rule of ["|---|---|---:|---:|","|---|---|"]) {
  const raw="## 검토\n\n"+grid.replace("|---|---|---:|",rule);
  const fixed=render(raw);
  assert.equal(fixed.answer,raw);
  assert.equal(fixed.markdown,"## 검토\n\n"+(rule.length>10?grid:grid.replace("---:","---")));
}
for (const tail of ["| 4열 | 빈 | 셀 | 남김 |","| 2열 | 남김 |","| 코드 | `a|b` | 유지 |","| 가 | 나 \\| 다 | 라 |"]) {
  const ragged="## 점검\n\n"+grid.replace("---:|","---:|---:|")+"\n"+tail;
  assert.equal(render(ragged).markdown,ragged);
}
const turn={id:"plan",answer:"## 추진\n\nㅇ 대상\n\nㅇ 범위",question:"각 장마다 ㅇ 2개를 유지",receipts:[{writingSkill:method}]};
const custom=publicReport(turn);
assert.equal(custom.markdown,turn.answer);
assert.equal(custom.planning,true);
assert.equal(reportSource("ㅇ 3월 접수"),"ㅇ [3월] 접수");
for (const receipt of [{reportMethodSha256:"hash"},{operation:"policy_format",result:"completed"}])
  assert.equal(publicReport({...turn,receipts:[receipt]}).planning,true);
for (const receipt of [{requestedWriting:method},{writingSkill:{...method,delivery:"revision"}},{writingSkill:{...method,delivery:"multiple"}},
    {operation:"policy_format",result:"failed"},{presentation:"public-report-v1"},
    {writingSkill:{...method,key:"event-plan"}},{writingSkills:[method,{...method,key:"event-plan"}]}])
  assert.equal(publicReport({...turn,receipts:[receipt]}).planning,false);
function inspect(copy,blocks) {
  return reportFit({
    blocks:blocks.map(text=>typeof text==="string" ? {kind:"paragraph",text} : text),
    layout:{blockLines:blocks.map((_,index)=>({index,lineCount:1,firstPage:1}))}
  },copy.markdown);
}
const customFit=inspect(custom,["ㅇ 대상","ㅇ 범위"]);
assert.equal(customFit.valid,true);
assert.equal(customFit.needsReview,false);
assert.equal(inspect(custom,["○ 대상","○ 범위"]).missing,true);
const mixed="□ **자료 관리** 담당자가 원본과 대조";
const noLabel="○ **항목** 자료 보관";
const unclear=publicReport({...turn,answer:["## 제목",mixed,noLabel,"○ 담당자 확인"].join("\n\n")});
assert.equal(unclear.markdown,unclear.answer);
const paragraphs=["□ 자료 관리 담당자가 원본과 대조","○ 항목 자료 보관","○ 담당자 확인"];
const check=inspect(unclear,paragraphs);
assert.deepEqual(check.issues.map(i=>i.kind),["mixed","label","label"]);
assert.ok(check.needsReview && check.valid);
assert.equal(inspect({...unclear,planning:false},paragraphs).needsReview,true);
const clear="## 제목\n\n□ **자료 관리**\n\n○ **(항목)** □ 표시를 확인\n\n| 대상 | 기호 |\n| --- | --- |\n| ○ | □ |";
const corrected=inspect({...unclear,markdown:clear},["□ 자료 관리","○ (항목) □ 표시를 확인",{kind:"table",rows:[["○","□"]]}]);
assert.ok(corrected.valid && !corrected.needsReview);
assert.equal(corrected.bullets.length,2);
const tableEdit="## 제목\n\n대상 | 기호\n--- | ---\n○ 대상 | □ 확인\n□ **제목** 내용 | ○";
const tableFit=inspect({...unclear,markdown:tableEdit},[{kind:"table",rows:[["○ 대상","□ 확인"],["□ 제목 내용","○"]]}]);
assert.ok(tableFit.valid && !tableFit.needsReview);
// A one-page request is local to this preview. A previous SDK may still open a
// summary already on one page, but can never report that it changed the spacing.
const plain=render(doc);
const weekly={...plain,onePage:"summary"};
const page={pageCount:1,overflow:false};
const pageFit={status:"fitted",adjusted:true,reason:null,minPercent:130,originalPercent:160,
  resultPercent:157,originalPages:2,resultPages:1};
const review=(fields,layout={})=>onePageReview(weekly,{...page,pageFit:{...pageFit,...fields},...layout},true);
assert.equal(onePageReview(plain,page,true),null);
assert.equal(onePageReview(weekly,page,false),null);
assert.equal(onePageReview(weekly,{...page,pageCount:2},false).ok,false);
assert.equal(onePageReview(weekly,page,true).ok,false);
assert.equal(onePageReview({...plain,onePage:"requested"},page,false).ok,false);
assert.ok(review({}).ok);
assert.match(review({}).title,/160% → 157%/);
assert.ok(review({status:"unchanged",adjusted:false,originalPages:1,originalPercent:null,resultPercent:null}).ok);
for (const invalid of [{adjusted:false},{resultPercent:160},{resultPercent:129},{resultPercent:157.5},
    {minPercent:158},{originalPages:1},{resultPages:2},{status:"unknown"},{reason:"LAYOUT_UNSAFE"},
    {status:"unsupported",reason:"COMPLEX_STRUCTURE"},{status:"unfit",reason:"MINIMUM_REACHED"},
    {status:"unstable",reason:"REOPEN_MISMATCH"},{status:"unstable",reason:"PRESERVATION_FAILED"}])
  assert.equal(review(invalid).ok,false);
for (const layout of [{overflow:true},{overflow:null},{pageCount:2},{pageFit:undefined}])
  assert.equal(review({},layout).ok,false);
console.log('PASS public report projection, provenance, table, GFM, length, layout and fit approval checks');

const legacy = {id:"old",status:"completed",answer:plan.replace("○ 자료 보관","○ **(현황)** 자료 보관"),receipts:[{writingMode:"auto"}]};
assert.equal(archivedReport(legacy).markdown, legacy.answer);
assert.equal(archivedReport({...legacy,status:"incomplete"}), undefined);
for (const receipt of [{writingUnavailable:true}, {writingMode:"off"}, {documentMode:"working"}, {writingSkill:{key:"speech"}}, {operation:"policy_format"}])
  assert.equal(archivedReport({...legacy,receipts:[...legacy.receipts,receipt]}), undefined);
for (const answer of [plan,doc,legacy.answer+"\n## 부록",legacy.answer+"\n\n---\n\n후기",legacy.answer+"\n~~~"])
  assert.equal(archivedReport({...legacy,answer}), undefined);

// Strong labels may include the marker itself. The safety check must
// still catch a changed, deleted, added or reordered outline item.
const inside=render("## 개요\n\n**ㅇ (요지)** 조건\n\n**□ 내용**\n\n**○ (검토)** 변경");
const blocks=["ㅇ (요지) 조건","□ 내용","○ (검토) 변경"];
assert.ok(inspect(inside,blocks).valid);
for(const draft of [blocks.slice(1),blocks.toReversed(),blocks.concat("ㅇ 추가"),["○ (요지) 조건",...blocks.slice(1)]])
  assert.ok(inspect(inside,draft).missing);
assert.equal(render(header+"| 자료 <br/> 추가 | 확인 |").markdown,header+"| 자료 추가 | 확인 |");
const linked="○ 자료 [S1] 참조 [S2]\n\n[S1]: https://example.org";
assert.equal(editorMarkdown(linked,[],true),linked.replace(" [S2]",""));
assert.equal(render(linked).markdown,linked.replace(" [S2]",""));
