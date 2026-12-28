import assert from "node:assert/strict";
import test from "node:test";
import { readReply, turnEvents, StreamInterrupted, responseNotice, policyFormatNotice } from "../web/turnStream.ts";
import { explain } from "../web/editorErrors.ts";
import { OpenRefusal } from "../.onedit/current/sdk/dist/ai-host-v1/open.js";

const frame = (type, value) => "data: " + JSON.stringify({type, value}) + "\r\n\r\n";
const start = frame("start", "T1");
const delta = frame("delta", "정정한 문단");
const done = frame("done", { turn: "T1", status: "completed" });
async function collect(text) {
  const body = new ReadableStream({start(controller) {
    for (const byte of new TextEncoder().encode(text)) controller.enqueue(Uint8Array.of(byte));
    controller.close();
  }});
  const events = [];
  for await (const event of turnEvents(body)) events.push(event);
  return events;
}
test("split Korean text and CRLF, only one terminal frame", async () => {
  const events = await collect(start + delta + done + done);
  assert.equal(events.length, 3);
  assert.equal(events[1].value, "정정한 문단");
  assert.equal((await collect((start + done).replaceAll("\r", ""))).length, 2);
});
test("disconnect, wrong turn, duplicate start and malformed event", async () => {
  for (const text of [start + delta, start + frame("done", {turn: "T2"}), start + start,
                      delta + done, start + "data: {\n\n", start + frame("delta", null)])
    await assert.rejects(collect(text), StreamInterrupted);
});
test("checked-open-v1 keeps distinct image errors and hides unknown details", () => {
  for (const code of ["OPEN_IMAGE_PIXEL_LIMIT","OPEN_IMAGE_TOTAL_LIMIT","OPEN_INVALID_IMAGE","OPEN_INVALID_XML"]) {
    const wire = new OpenRefusal(code).toWire();
    assert.equal(explain(wire), wire.message);
  }
  assert.doesNotMatch(explain({code:"UNSUPPORTED_UNSAFE_FILE",message:"secret"}), /secret/);
  assert.doesNotMatch(responseNotice("secret"), /secret/);
  assert.match(responseNotice("provider_rate_limit"), /잠시/);
  assert.match(policyFormatNotice("policy_citations_changed"), /근거 번호.*1차 원고/);
});

test("retry replaces buffered text and done flushes the new answer", async () => {
  const body = new ReadableStream({start(controller) {
    const frames = start + delta + delta + frame("retry", "") + delta + frame("delta", "입니다") + done;
    controller.enqueue(new TextEncoder().encode(frames));
    controller.close();
  }});
  let text = "", progress;
  const result = await readReply(body, {
    start: id => assert.equal(id,"T1"),
    progress: value => { progress=value; },
    text: update => { text=typeof update==="function" ? update(text) : update; },
  });
  assert.equal(result.turn,"T1");
  assert.equal(text,"정정한 문단입니다");
  assert.equal(progress,"대화 저장 확인 중");
});

test("report progress reports counts only and keeps draft text out of the final message",async()=>{
  const payload=start+frame("phase","policy_content")+frame("writing_progress",{stage:"draft",chars:830})+
    frame("phase","policy_format")+frame("writing_progress",{stage:"format",chars:1250})+delta+done;
  const stages=[];
  let output="";
  await readReply(new ReadableStream({start(c){c.enqueue(new TextEncoder().encode(payload));c.close();}}),
    {start:()=>{},progress:s=>stages.push(s),text:f=>{output=typeof f==="string"?f:f(output);}});
  assert.ok(stages.some(s=>s.includes("1/2")&&s.includes("830자")));
  assert.ok(stages.some(s=>s.includes("2/2")&&s.includes("1,250자")));
  assert.equal(output,"정정한 문단");
});

test("two-stage writing reports the current step, with only the final answer visible", async () => {
  const events = start + frame("phase","policy_content") + frame("tool","read") +
    frame("phase","policy_format") + frame("phase","policy_format_retry") +
    frame("retry","") + delta + done;
  const body = new ReadableStream({start(controller) {
    controller.enqueue(new TextEncoder().encode(events));
    controller.close();
  }});
  const labels=[];
  let text="";
  await readReply(body,{
    start:()=>{}, progress:l=>labels.push(l),
    text:update=>{ text=typeof update==="function" ? update(text) : update; },
  });
  assert.equal(text,"정정한 문단");
  assert.equal(labels[1],"1/2 내용 작성 중");
  assert.match(labels[2],/^1\/2 .*원문 읽는 중/);
  assert.equal(labels[3],"2/2 Gemma 4 편집 중");
  assert.ok(labels.slice(4,-1).every(label=>label==="2/2 Gemma 4 편집 재시도 중"));
  assert.equal(labels.at(-1),"대화 저장 확인 중");
});

test("a stored first draft is recoverable without presenting it as the final answer", () => {
  const turn={answer:"",initialDraft:"작성한 원고"};
  assert.match(policyFormatNotice("time_budget",turn),/시간이 초과.*최초 원고 보기.*복구/);
  assert.match(policyFormatNotice("document_editor_unavailable",turn),/Gemma 4.*최초 원고 보기/);
  assert.doesNotMatch(policyFormatNotice("internal_detail",turn),/internal_detail|원고를 표시/);
  assert.doesNotMatch(policyFormatNotice("permissions_changed",{answer:""}),/원고 보기|원고를 표시/);
});
