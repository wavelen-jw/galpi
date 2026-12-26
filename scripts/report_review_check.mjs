// Run the real host decision and review UI offline with synthetic SDK measurements.
import assert from "node:assert/strict";
import {build} from "esbuild";
import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
const result=await build({
  stdin:{contents:'export {Editor} from "./web/onedit"; export {Review} from "./web/DocumentPanels"; export {publicReport} from "./web/publicReport";',resolveDir:process.cwd()},
  platform:"node",format:"esm",loader:{".css":"empty"},jsx:"automatic",bundle:true,write:false,
  define:{"import.meta.url":JSON.stringify(import.meta.url),"import.meta.env":"{}","__ONEDIT_REPORT__":"true"},
  plugins:[{name:"offline",setup(builder){
    builder.onResolve({filter:/^onedit-.*-sdk$/},()=>({path:"data:text/javascript,export const methods={},OneditHostClient=null,openApprovalDigest=null;",external:true}));
    builder.onResolve({filter:/^react(-dom)?(\/jsx-runtime)?$/},({path})=>({path:import.meta.resolve(path),external:true}));
  }}]
});
const {Editor,Review,publicReport}=await import("data:text/javascript;base64,"+Buffer.from(result.outputFiles[0].contents).toString("base64"));
const planning=[{operation:"policy_format",result:"completed"}];
async function preview(body,{receipts=planning,question="",lineCount=1,overflow=false,direct=true}={}) {
  const turn={id:"t",answer:"## 계획\n\n"+body,question,receipts};
  const report=publicReport(turn);
  const e=new Editor({},"c",{},()=>{});
  e.sync=async()=>({binding:{},dirty:false});
  e.call=async()=>({});
  e.caps={notes:["public-report-v1"]};
  e.client={request:async(name,{markdown})=>{
    assert.equal(name,"prepareDocument");
    const blocks=markdown.split("\n").filter(Boolean).map(line=>({kind:"paragraph",text:line.replaceAll("**","")}));
    return {blocks,layout:{overflow,pageCount:1,blockLines:blocks.map((_,index)=>({index,lineCount,firstPage:1}))}};
  }};
  let opened=false;
  e.commit=async()=>{opened=true};
  await e.prepare({...turn,report,openDirect:direct});
  assert.equal(report.answer,turn.answer);
  if (opened) return "direct";
  assert.equal(e.review.kind,"create");
  assert.equal(e.creationProblem(e.review),overflow ? "report_fit" : undefined);
  const html=renderToStaticMarkup(createElement(Review,{d:{turn:()=>turn},e}));
  assert.equal(/class="primary" disabled/.test(html),overflow);
  return html;
}
const ambiguous="□ **현장 점검** 담당자가 확인\n\n○ **대상** 대상지 조사";
const review=await preview(ambiguous);
assert.equal(review,await preview(ambiguous,{direct:false}));
assert.match(review,/□ 대제목 1개에 설명/);
assert.match(review,/○ 항목 1개에 굵은 괄호 소제목/);
assert.equal(await preview(ambiguous,{receipts:[]}),"direct");
const six=Array.from({length:6},(_,i)=>"○ **(대상)** 대상지 "+i).join("\n\n");
assert.match(await preview(six),/○ 항목이 6개 연속/);
assert.match(await preview("※ 하나\n\n※ 둘\n\n※ 셋"),/※ 항목이 3개 연속/);
assert.equal(await preview(six.replaceAll("○","ㅇ"),{question:"ㅇ 여섯 개 유지"}),"direct");
assert.equal(await preview("○ **(현황)** 기간 확인",{lineCount:3}),"direct");
assert.match(await preview("○ **(현황)** 기간 확인",{overflow:true}),/본문이 영역을 벗어납니다/);
console.log("PASS planning report direct opening, review warnings and approval with mocked layout");
