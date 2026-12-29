import assert from "node:assert/strict";
import test from "node:test";
import {MEMORY_IMPORT_PROMPT, MEMORY_SECTIONS, parseMemoryImport} from "../web/memoryImport.ts";

test("the prompt lists the five sections in order and its example cannot become a real memory", ()=>{
  let previous = -1;
  for (const [i, label] of MEMORY_SECTIONS.entries()) {
    const position = MEMORY_IMPORT_PROMPT.indexOf(`${i+1}. ${label}`);
    assert.ok(position > previous);
    previous = position;
  }
  assert.match(MEMORY_IMPORT_PROMPT, /가져온 위치: <name>/);
  assert.deepEqual(parseMemoryImport(MEMORY_IMPORT_PROMPT).items, []);
});

test("Korean imports separate five kinds of memories from quotes, dates and provenance", ()=>{
  const result = parseMemoryImport([
    "알고 있는 내용을 정리했습니다.", "* 머리글",
    "1. 인구통계 정보", "* 사용자의 이름은 별빛입니다.",
    '    * 증거: 사용자가 "별빛이라고 불러 줘"라고 말했습니다. 날짜: [2026-04-09].',
    "2. 관심분야 및 선호 사항", "- 사용자는 매주 수영합니다.",
    "3. 인간관계", "• 사용자의 동료는 노을입니다.",
    "4. 날짜가 지정된 이벤트, 프로젝트, 계획", "1) 2026-11-02 연수 시작",
    "5. 요청 사항", "1. 요약은 세 줄로 써 줘.",
    "    - 근거: “요약은 세 줄로 써 줘.”","    - 날짜: 2026-09-21",
    "가져온 위치: ChatGPT", "- 출처 이후 문장",
  ].join("\r\n"));
  assert.equal(result.source, "ChatGPT");
  assert.equal(result.skipped, 0);
  assert.deepEqual(result.items, [
    {section:1, body:"사용자의 이름은 별빛입니다.", evidence:'사용자가 "별빛이라고 불러 줘"라고 말했습니다.',date:"2026-04-09"},
    {section:2, body:"사용자는 매주 수영합니다.", evidence:"", date:""},
    {section:3, body:"사용자의 동료는 노을입니다.", evidence:"", date:""},
    {section:4, body:"2026-11-02 연수 시작", evidence:"", date:""},
    {section:5, body:"요약은 세 줄로 써 줘.", evidence:"“요약은 세 줄로 써 줘.”", date:"2026-09-21"},
  ]);
});

test("copied Markdown headings, mixed punctuation and inline evidence retain user wording", ()=>{
  const result = parseMemoryImport([
    "## **2. 관심 분야 및 선호사항**", "- **글쓰기**에 관심이 있습니다. **증거:** “글쓰기를 좋아합니다.” 날짜：2026-12-05.",
    "> ### 요청사항", "> + ‘검토 필요’로 표시해 줘.", ">    - **증거**: ‘표시해 줘.’",
    "**가져온 위치:** Claude.",
  ].join("\n"));
  assert.deepEqual(result, {source:"Claude", skipped:0, items:[
    {section:2, body:"글쓰기에 관심이 있습니다.", evidence:"“글쓰기를 좋아합니다.”", date:"2026-12-05"},
    {section:5, body:"‘검토 필요’로 표시해 줘.", evidence:"‘표시해 줘.’", date:""},
  ]});
});

test("unsupported headings, empty sections and orphaned evidence do not leak into memory", ()=>{
  assert.deepEqual(parseMemoryImport("메모\n- 내용\n  - 증거: 인용").items, []);
  const result = parseMemoryImport([
    "1. 인구통계 정보", "- 해당 사항 없음", "    - 증거: 이전",
    "# 2. 관심분야 및 선호 사항", "- 확인된 정보가 없습니다.", "3. 인간관계", "* [미상]",
    "4. 날짜가 지정된 이벤트·프로젝트·계획", "- 2026년 가을 축제",
    "## 메모", "- 잘못된 항목", "## 5. 요청사항", "- 증거: 잘못된 인용", "- 날짜: [2026-05-01]",
  ].join("\n"));
  assert.deepEqual(result, {source:"", skipped:3, items:[
    {section:4, body:"2026년 가을 축제", evidence:"", date:""},
  ]});
});

test("rendered text without bullet markers requires evidence and keeps literal quoted formatting", ()=>{
  const result = parseMemoryImport([
    "5. 요청 사항: 저장된 규칙", "임의의 서문", "중요한 숫자를 굵게 표시합니다.", "",
    "**증거:** 사용자가 “**숫자**만 강조해 줘”라고 말했습니다. **날짜:** [2026-12-27].",
    "임의의 맺음말", "가져온 위치：Gemini",
  ].join("\n"));
  assert.deepEqual(result, {source:"Gemini", skipped:2, items:[
    {section:5,body:"중요한 숫자를 굵게 표시합니다.",evidence:"사용자가 “**숫자**만 강조해 줘”라고 말했습니다.",date:"2026-12-27"},
  ]});
});
