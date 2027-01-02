import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {build} from "esbuild";
import {answerView,citedNumbers,reportCopy} from "../web/citations.ts";

const fixture=JSON.parse(readFileSync(new URL("../tests/galpi/citation_cases.json",import.meta.url),"utf8"));
const {refs}=fixture;
const buildOut=await build({
  // Resolve the shared reader's SDK from the installed kit, as in the web build.
  alias:{"onedit-ai-host-sdk":"./.onedit/current/sdk/dist/index.js"},
  stdin:{resolveDir:process.cwd(),loader:"tsx",contents:
    'import {renderToStaticMarkup} from "react-dom/server";\n'+
    'import {Transcript,warmMarkdown} from "./web/messages";\n'+
    'warmMarkdown(); await new Promise(resolve=>setImmediate(resolve));\n'+
    'export function render(answer,refs,receipts=[]) {\n'+
    '  const turn={id:"T1",question:"질문",status:"completed",answer,refs,attachments:[],receipts};\n'+
    '  return renderToStaticMarkup(<Transcript turns={[turn]} files={new Map()}/>);\n}'},
  platform:"node",loader:{".css":"empty"},define:{"import.meta.env":"{}",__ONEDIT_210__:"true",__ONEDIT_REPORT__:"true",__ONEDIT_FIT__:"true","import.meta.url":JSON.stringify(import.meta.url)},format:"esm",jsx:"automatic",bundle:true,write:false,
  banner:{js:'import {createRequire} from "node:module";const require=createRequire('+JSON.stringify(import.meta.url)+');'},
  // This isolated chat test never mounts workspace or document actions.
  plugins:[{name:"chat-only",setup(b){
    b.onResolve({filter:/^\.\/(documents|WorkspaceNote)$/},a=>({path:a.path,namespace:"stub"}));
    b.onLoad({filter:/.*/,namespace:"stub"},()=>({contents:"export const DocumentActions=null,WorkspaceNote=null,appendNote=null,NoteReview=null;"}));
  }}]
});
const {render}=await import("data:text/javascript;base64,"+Buffer.from(buildOut.outputFiles[0].contents).toString("base64"));

test("issued citation buttons and source panel use the same prose",()=>{
  for (const [text,expected] of fixture.cases) {
    const html=render(text,refs);
    assert.deepEqual([...citedNumbers(text,refs)],[...new Set(expected)],text);
    assert.deepEqual(Array.from(html.matchAll(/aria-label="근거 S(\d+) 원문 보기"/g),m=>Number(m[1])),expected,text);
    assert.deepEqual(Array.from(html.matchAll(/<strong>S(\d+)<\/strong>/g),m=>Number(m[1])),[...new Set(expected)].sort((a,b)=>a-b),text);
  }
});
test("validated label is visible, report copy keeps it, plain copy has the original token",()=>{
  const text="설명 [초안, S6].";
  assert.match(render(text,refs),/초안 <button/);
  assert.equal(reportCopy(text,refs),"설명 초안.");
  assert.equal(answerView(text,refs).body,text);
  assert.equal(reportCopy("item[S1] [S8]",refs),"item[S1] [S8]");
  assert.equal(citedNumbers("[초안, S6]",6).size,0);
  const inventory="item[S80] [S30](url) [S1]";
  assert.equal(answerView(inventory,refs).body,inventory);
});
test("uncited web search material stays available outside the citation count",()=>{
  const list=[refs[0],{source:"W1",title:"참고",location:"web"}];
  const html=render("근거 [S1]",list);
  assert.match(html,/근거 1곳/);
  assert.match(html,/웹 검색 자료 1곳/);
  assert.doesNotMatch(html,/근거 S2 원문 보기/);
  assert.doesNotMatch(render("근거 [S2]",list),/웹 검색 자료/);
});
test("display only separates an unambiguous pipe table from an ordered heading",()=>{
  const input="2. 사업비\n| 항목 | 첫해 | 합계 |\n|---|---:|---:|\n| 장비 | 10 | 10 |";
  const html=render(input,[]);
  assert.match(html,/<li value="2">사업비<\/li>/);
  assert.match(html,/<table>/);
  assert.match(html,/<td[^>]*>10<\/td>/);
  assert.equal(answerView(input,[]).body,input);
  assert.equal(reportCopy(input,[]),input);
  const shortRule=input.replace("---:|---:","---:");
  assert.match(render(shortRule,[]),/<table>/);
  assert.equal((render(shortRule,[]).match(/<td[ >]/g)??[]).length,3);
  assert.equal(reportCopy(shortRule,[]),shortRule);
  for (const example of ["~~~text\n"+input+"\n~~~", input.replace("장비 | 10","장비"),shortRule.replace("장비 | 10","장비")])
    assert.doesNotMatch(render(example,[]),/<table>/);
});
test("planning method and revision have distinct chat paragraph previews",()=>{
  const answer="□ 계획\n○ 현황";
  const writingSkill={kind:"builtin",key:"policy-report"};
  assert.match(render(answer,[],[{writingSkill}]),/<p>□ 계획<\/p>\s*<p>○ 현황<\/p>/);
  assert.match(render(answer,[],[{writingSkill:{...writingSkill,delivery:"revision"}}]),/<p>□ 계획<br\/>○ 현황<\/p>/);
});
test("soft breaks before outline items survive in ordered sections",()=>{
  const text=[1,2,3].map(i=>i+". 부분\n  ㅇ **확인** [S1]\n  ㅇ 대안").join("\n");
  const html=render(text,refs);
  assert.deepEqual([...html.matchAll(/<li value="(\d+)"/g)].map(m=>m[1]),["1","2","3"]);
  assert.equal((html.match(/<br\/>/g)??[]).length,6);
  assert.equal((html.match(/근거 S1 원문 보기/g)??[]).length,3);
  assert.equal(answerView(text,refs).body,text);
  assert.doesNotMatch(render("~~~text\n"+text+"\n~~~",refs),/<br\/>/);
  assert.doesNotMatch(render("일반\nㅇㅇ 확인",refs),/<br\/>/);
});

test("emphasis and citations survive punctuation before a Korean particle",()=>{
  const input="**40%(잠정)**를 적용, **25%**만 [S1]\n\n" +
    "| 구분 | 비율 |\n| --- | ---: |\n| 미정 | **15%**까지 |";
  const html=render(input,refs);
  assert.match(html,/<strong>40%\(잠정\)<\/strong>를/);
  assert.match(html,/<strong>25%<\/strong>만/);
  assert.match(html,/<strong>15%<\/strong>까지/);
  assert.equal((html.match(/근거 S1 원문 보기/g)??[]).length,1);
  assert.equal(answerView(input,refs).body,input);
});

test("table cell break is visible and notes do not become empty rows",()=>{
  const input="2. 건수\n| 항목 | 수 |\n| --- | ---: |\n| 오전 <br /> 오후 | 3 |\n※ 중복 제외\n○ 검토 중";
  const html=render(input,[]);
  assert.match(html,/<td>오전 <br\/> 오후<\/td>/);
  assert.match(html,/<\/table>[\s\S]*※ 중복 제외/);
  assert.equal((html.match(/<tr>/g)??[]).length,2);
  assert.doesNotMatch(render(input.replace("<br />","<br id=x>"),[]),/<br id=/);
  assert.equal(reportCopy(input,[]),input);
});

test("single math symbols are display-only and totals compare complete columns",()=>{
  const raw="진행 $\\rightarrow$ 결과 · `$\\times$`";
  assert.match(render(raw,[]),/진행 → 결과/);
  assert.match(render(raw,[]),/<code>\$\\times\$<\/code>/);
  assert.equal(answerView(raw,[]).body,raw);
  const table="|항목|예산|\n|---|---|\n|가|1,200만 원|\n|나|1,100만 원|\n|합계|2,400만 원|";
  assert.match(render(table,[]),/세부 합은 2,300만원/);
  for(const alt of ["1,200만 원","1,100원","","해당 없음"])
    assert.doesNotMatch(render(table.replace("1,100만 원",alt),[]),/세부 합은/);
});
