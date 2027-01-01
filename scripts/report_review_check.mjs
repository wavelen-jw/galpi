// Run the real host decision and review UI offline with synthetic SDK measurements.
import assert from "node:assert/strict";
import {build} from "esbuild";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
const result=await build({
  stdin:{contents:'export {Editor} from "./web/onedit"; export {creationProblem} from "./web/editorReview"; export {Review} from "./web/DocumentPanels"; export {publicReport} from "./web/publicReport";',resolveDir:process.cwd()},
  platform:"node",format:"esm",loader:{".css":"empty",".md":"text"},jsx:"automatic",bundle:true,write:false,
  define:{"import.meta.url":JSON.stringify(import.meta.url),"import.meta.env":"{}","__ONEDIT_REPORT__":"true","__ONEDIT_FIT__":"true","__ONEDIT_210__":"true"},
  plugins:[{name:"offline",setup(builder){
    builder.onResolve({filter:/^onedit-.*-sdk$/},()=>({path:"data:text/javascript,export const methods={},OneditHostClient=null,openApprovalDigest=null;",external:true}));
    builder.onResolve({filter:/^react(-dom)?(\/jsx-runtime)?$/},({path})=>({path:import.meta.resolve(path),external:true}));
  }}]
});
const {Editor,Review,publicReport,creationProblem}=await import("data:text/javascript;base64,"+Buffer.from(result.outputFiles[0].contents).toString("base64"));
const planning=[{operation:"policy_format",result:"completed"}];
async function preview(body,{receipts=planning,question="",lineCount=1,overflow=false,direct=true,
    fitCap=false,pageFit,pageCount=1,problem,fitError,requests=[],ordinary=false,alignmentError,copies=[],summary=false}={}) {
  const turn={id:"t",answer:"## 계획\n\n"+body,question,receipts};
  const report=publicReport(turn);
  if (summary) report.onePage="summary";
  const e=new Editor({},"c",{},()=>{});
  e.sync=async()=>({binding:{},dirty:false});
  e.call=async()=>({});
  e.caps={notes:fitCap?["public-report-v1","fit-one-page-v1"]:["public-report-v1"]};
  e.client={request:async(name,{markdown,fitPage,spec})=>{
    assert.equal(name,"prepareDocument");
    requests.push(fitPage??"original");
    copies.push(markdown);
    if (alignmentError && markdown?.includes("---:")) throw Object.assign(new Error(alignmentError),{code:alignmentError});
    if (fitError && fitPage) throw Object.assign(new Error(fitError),{code:fitError});
    const blocks=spec ? spec.blocks.map(b=>({kind:"paragraph",text:b.text})) :
      markdown.split("\n").filter(Boolean).map(line=>({kind:"paragraph",text:line.replaceAll("**","")}));
    return {blocks,layout:{overflow,pageCount,pageFit,blockLines:blocks.map((_,index)=>({
      index,lineCount:Array.isArray(lineCount) ? lineCount[index] : lineCount,firstPage:1}))}};
  }};
  let opened=false;
  e.commit=async()=>{opened=true};
  await e.prepare({...turn,report:ordinary?undefined:report,openDirect:direct});
  assert.equal(report.answer,turn.answer);
  if (opened) return "direct";
  assert.equal(e.review.kind,"create");
  assert.equal(creationProblem(e.review,e.canFitPage),problem ?? (overflow ? "report_fit" : undefined));
  const html=renderToStaticMarkup(createElement(Review,{d:{turn:()=>turn},e}));
  assert.equal(/class="primary" disabled/.test(html),overflow || !!problem);
  if (!overflow && !problem) {
    await e.approve();
    assert.equal(opened,true);
  }
  return html;
}
const ambiguous="□ **현장 점검** 담당자가 확인\n\n○ **대상** 대상지 조사";
const review=await preview(ambiguous);
assert.equal(review,await preview(ambiguous,{direct:false}));
assert.match(review,/□ 대제목 1개에 설명/);
assert.match(review,/○ 항목 1개에 굵은 괄호 소제목/);
assert.equal(await preview(ambiguous,{receipts:[]}),review);
const six=Array.from({length:6},(_,i)=>"○ **(대상)** 대상지 "+i).join("\n\n");
for (const receipts of [planning, [{presentation:"public-report-v1"}]]) {
  assert.equal(await preview(six,{receipts}),"direct");
  const notes="※ 하나\n\n※ 둘\n\n※ 셋";
  assert.equal(await preview(notes,{receipts}),"direct");
  assert.equal(await preview(notes+"\n\n※ 넷",{receipts}),"direct");
  assert.equal(await preview(six,{ordinary:true,receipts}),"direct");
}
const customCopies=[];
const customSix=six.replaceAll("○","ㅇ");
assert.equal(await preview(customSix,{question:"ㅇ 여섯 개 유지",copies:customCopies}),"direct");
assert.ok(customCopies[0].includes(customSix));
assert.equal(await preview("○ **(현황)** 기간 확인",{lineCount:3}),"direct");
assert.match(await preview("○ **(현황)** 기간 확인",{overflow:true}),/본문이 영역을 벗어납니다/);
const text="○ **(현황)** 확인 중";
const receipt={...planning[0],method:"policy-report",onePage:true};
const target={fitCap:true,receipts:[receipt]};
const fitted={status:"fitted",adjusted:true,reason:null,minPercent:130,originalPercent:160,
  resultPercent:145,originalPages:2,resultPages:1};
const complex={...fitted,adjusted:false,status:"unsupported",reason:"COMPLEX_STRUCTURE",originalPercent:null,resultPercent:null,resultPages:2};
const calls=[];
assert.match(await preview(text,{...target,pageFit:fitted,requests:calls}),/160% → 145%/);
assert.deepEqual(calls,["uniform-line-spacing"]);
assert.equal(await preview(text,{...target,pageFit:{...fitted,status:"unchanged",adjusted:false,originalPages:1,resultPercent:160}}),"direct");
const confirm=await preview(text,{...target,pageCount:2,pageFit:complex});
assert.match(confirm,/복합 구조/);
assert.match(confirm,/현재 2쪽 그대로 승인/);
assert.match(await preview(text,{...target,fitCap:false,pageCount:2}),/자동 맞춤을 사용할 수 없습니다/);
assert.match(await preview("검토 중",{...target,pageCount:2,ordinary:true}),/한 쪽을 요청했지만/);
for(const pageFit of [{...complex,status:"unstable",reason:"PRESERVATION_FAILED"},
    {...complex,status:"unstable",reason:"REOPEN_MISMATCH"},{...complex,adjusted:true},
    {...complex,reason:"LAYOUT_UNSAFE"},{...complex,resultPages:1},undefined]) {
  await preview(text,{...target,pageFit,pageCount:2,problem:"report_one_page"});
}
const rejected=[];
assert.match(await preview(text,{...target,requests:rejected,pageCount:3,fitError:"INVALID_SPEC"}),/현재 3쪽 그대로 승인/);
assert.deepEqual(rejected,["uniform-line-spacing","original"]);
await assert.rejects(preview(text,{...target,fitError:"TIMEOUT"}),/TIMEOUT/);
const aligned=text+"\n\n| 구분 | 시간 | 비교 |\n|---|---:|:---:|\n| A | 4 × 3 = **12** | 12:30 예정 |";
const allowed={...target,pageFit:{...fitted,status:"unchanged",adjusted:false,originalPages:1,resultPercent:160}};
// Measure the prepared copy. The same short test text may occupy 2, 3 or 4
// lines. A one-page fit does not make a 4-line bullet eligible for direct open.
for (const n of [2,3]) assert.equal(await preview(text,{...allowed,lineCount:n}),"direct");
assert.match(await preview(text,{...allowed,direct:false,lineCount:3}),/3줄 예외 1개/);
assert.equal(await preview(text,{...allowed,summary:true,lineCount:4}),"direct");
const mixedLines=[text,"○ **(검토)** 접수","○ **(운영)** 시범"].join("\n\n");
const longPreview=await preview(mixedLines,{...allowed,lineCount:[1,3,4,6]});
assert.match(longPreview,/이미 한 쪽입니다/);
assert.match(longPreview,/4줄 이상 2개 · 첫 항목 1쪽 4줄/);
assert.match(longPreview,/3줄 예외 · 편집/);
assert.match(longPreview,/6줄 · 편집/);
assert.match(longPreview,/줄 수를 다시 확인/);
assert.match(await preview(text,{lineCount:4,receipts:[{presentation:"public-report-v1"}]}),/4줄 이상 1개/);
assert.equal(await preview(text,{lineCount:4,ordinary:true}),"direct");
const copies=[], attempts=[];
assert.equal(await preview(aligned,{...allowed,copies}),"direct");
assert.equal(copies.length,1);
const response=await preview(aligned,{...allowed,alignmentError:"INVALID_SPEC",copies,requests:attempts});
assert.match(response,/기본 정렬/);
assert.deepEqual(copies.slice(1),[copies[0],copies[0].replace("---:|:---:","---|---")]);
assert.deepEqual(attempts,["uniform-line-spacing","uniform-line-spacing"]);
const timedOut=[];
await assert.rejects(preview(aligned,{...allowed,alignmentError:"TIMEOUT",requests:timedOut}),/TIMEOUT/);
assert.equal(timedOut.length,1);
await assert.rejects(preview(aligned+"\n| 자료 | 보존 |",{alignmentError:"INVALID_SPEC"}),/report_layout/);
const ordinary=[];
assert.equal(await preview(text,{fitCap:true,question:"한 쪽",requests:ordinary}),"direct");
assert.deepEqual(ordinary,["original"]);
console.log("PASS planning report direct opening, review warnings and approval with mocked layout");
