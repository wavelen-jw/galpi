import assert from "node:assert/strict";
import test from "node:test";
import { downloadBlob, downloadFile, postTurn, recoverTranscript, TemporaryReadFailure, readReply, turnEvents, StreamInterrupted, responseNotice } from "../web/turnStream.ts";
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

test("accepted transcript retries only transient reads", async () => {
  let attempts=0;
  const result=await recoverTranscript(async signal=>{
    assert.equal(signal.aborted,false);
    attempts++;
    if(attempts===1) throw new TypeError("offline");
    if(attempts===2) throw new TemporaryReadFailure();
    return "saved";
  });
  assert.equal(result,"saved");
  assert.equal(attempts,3);
  await assert.rejects(recoverTranscript(async ()=>{
    attempts++;
    throw Error("forbidden");
  }),/forbidden/);
  assert.equal(attempts,4);
});

test("only an opening retries with the same receipt and exact body",async t=>{
  const attempts=[];
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    attempts.push([url,init.headers.get("X-Galpi-Request"),init.body]);
    if(attempts.length===1) return new Response(null,{status:503});
    if(attempts.length===2) throw new TypeError("disconnected");
    return new Response("ok");
  });
  const send=()=>postTurn("/chats/new/send",{},{text:"첫 질문",files:[]},
    {common:true,preview:false,opening:true});
  await send();
  assert.equal(attempts[0][0],"/chats/new/once/send");
  assert.match(attempts[0][1],/^\d{10}-[0-9a-f]{32}$/);
  assert.deepEqual(attempts,[attempts[0],attempts[0],attempts[0]]);
  await send();
  assert.notEqual(attempts[0][1],attempts[3][1]);
});

test("ordinary sends never retry, keyed sends never fall back to a legacy URL",async t=>{
  const urls=[];
  t.mock.method(globalThis,"fetch",async url=>{
    urls.push(url);
    if(url.includes("/once/"))return new Response(null,{status:404});
    throw new TypeError("disconnected");
  });
  for(const [id,opening] of [["C1",false],["new",false],["new",true]])
    await assert.rejects(postTurn("/chats/"+id+"/send",{},{text:"질문",files:[]},
      {common:true,preview:false,opening}));
  assert.deepEqual(urls,["/chats/C1/send","/chats/new/send","/chats/new/once/send"]);
});

test("discard truncated bytes and stop on revoked access or cancellation",async t=>{
  let calls=0;
  t.mock.method(globalThis,"fetch",async ()=>{
    calls++;
    if(calls===1)return new Response("ab",{headers:{"Content-Length":"4"}});
    return new Response(null,{status:[403,401,404][calls-2]});
  });
  for(let i=0;i<3;i++) await assert.rejects(downloadFile("/download",{},downloadBlob),/원본/);
  await assert.rejects(downloadFile("/download",{},downloadBlob,AbortSignal.abort()),{name:"AbortError"});
  assert.equal(calls,4);
});
