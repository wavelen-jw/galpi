import assert from "node:assert/strict";
import test from "node:test";
import { downloadBlob, downloadFile, openingReceipt, postTurn, recoverTranscript, TemporaryReadFailure, readReply, turnEvents, StreamInterrupted, responseNotice, policyFormatNotice } from "../web/turnStream.ts";
import { explain } from "../web/editorErrors.ts";
import { decodeDraft, encodeDraft } from "../web/composerDraft.ts";
import { OpenRefusal } from "../.onedit/current/sdk/dist/ai-host-v1/open.js";

const frame = (type, value) => "data: " + JSON.stringify({type, value}) + "\r\n\r\n";
const start = frame("start", "T1");
const delta = frame("delta", "정정한 문단");
const done = frame("done", { turn: "T1", status: "completed" });
test("a reloaded first send keeps its explicit search scope and receipt until the user changes it",async()=>{
  for(const groups of [undefined,[],["data"],["kosis","law"]])for(const searchMode of [undefined,"conversation","web"]){
    let record="";
    const store={read:()=>record,write:(_,value)=>{record=value;return true;}};
    const claim=({autoSources,searchMode})=>openingReceipt(store).claim("/luna/chats/new/send","a",
      JSON.stringify({text:"첫 질문",files:[],auto_sources:autoSources,
        conversation_only:searchMode==="conversation"||undefined,web_first:searchMode==="web"||undefined}));
    const context={files:[],workspace:"",model:"luna",autoSources:groups,searchMode};
    const first=await claim(context);
    const restored=decodeDraft(encodeDraft("첫 질문",context));
    assert.deepEqual(restored.context.autoSources,groups);
    assert.equal((await claim(restored.context)).id,first.id);
    const changed=await claim({...context,autoSources:groups===undefined?[]:undefined});
    assert.notEqual(changed.id,first.id);
    assert.notEqual((await claim({...context,autoSources:groups===undefined?[]:undefined,
      searchMode:searchMode?undefined:"conversation"})).id,changed.id);
  }
  for(const autoSources of [["unknown"],["law","law"],"data",null]){
    const restored=decodeDraft(JSON.stringify({text:"첫 질문",files:[],workspace:"",autoSources}));
    assert.equal(restored.context.review,"invalid");
    assert.equal(restored.context.autoSources,undefined);
  }
  for(const searchMode of ["unexpected","web",false]){
    assert.equal(decodeDraft(JSON.stringify({text:"질문",files:[],workspace:"",searchMode})).context.review,"invalid");
  }
});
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

test("an accepted chat waits for a visible tab and stops on navigation or denial", async t=>{
  const timeout=AbortSignal.timeout;
  t.mock.method(AbortSignal,"timeout",ms=>ms===15000
    ? AbortSignal.abort(new DOMException("offline","TimeoutError")) : timeout(ms));
  let visible=false, reads=0;
  t.mock.method(globalThis,"setTimeout",(run,ms)=>{
    assert.equal(ms,5000);
    visible=true;
    run();
  });
  const controller=new AbortController();
  const watch=()=>({signal:controller.signal,visible:()=>visible});
  const value=await recoverTranscript(async ()=>{
    assert.ok(visible);
    reads++;
    return "stored";
  },watch);
  assert.equal(value,"stored");
  await assert.rejects(recoverTranscript(async ()=>{
    reads++;
    throw Error("forbidden");
  },watch),/forbidden/);
  controller.abort();
  await assert.rejects(recoverTranscript(async ()=>{reads++;},watch),{name:"AbortError"});
  await assert.rejects(recoverTranscript(async ()=>{reads++;}),{name:"TimeoutError"});
  assert.equal(reads,2);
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

test("unknown opening keeps the same receipt across manual retry and reload only for the same request",async t=>{
  let saved="", elapsed=0, accepted=false;
  const store={read:()=>saved,write:(_,s)=>{saved=s; return true;}};
  const keys=[];
  t.mock.method(performance,"now",()=>elapsed+=16000);
  t.mock.method(globalThis,"fetch",async (_,init)=>{
    keys.push(init.headers.get("X-Galpi-Request"));
    if(!accepted) throw new TypeError("offline");
    return new Response("ok",{headers:{"X-Galpi-Chat":"chat","X-Galpi-Turn":"turn"}});
  });
  const send=(receipt,opts={},account="a",root="/luna")=>postTurn(root+"/chats/new/send",
    {"X-Galpi-Workspace":account,"X-Galpi-Trace":String(keys.length)},
    {text:"첫 질문",model:"luna",files:["item"],workspace:"검토",...opts},
    {common:true,opening:true,preview:false,receipt});
  const receipt=openingReceipt(store);
  await assert.rejects(send(receipt),/접수 여부/);
  assert.match(saved,/^\d{10}-[a-f0-9]{32} [a-f0-9]{64}$/);
  await assert.rejects(send(receipt),/접수 여부/);
  accepted=true;
  const reloaded=openingReceipt(store);
  await send(reloaded);
  assert.deepEqual(keys,[keys[0],keys[0],keys[0]]);
  assert.equal(saved,"");
  await send(reloaded);
  assert.notEqual(keys[3],keys[0]);
  accepted=false;
  for(const args of [[{files:[]}],[{model:"solar"}],[{text:"다른 질문"}],[{workspace:"다른 업무"}],
                     [{},"b"],[{},"a","/solar"]]) {
    await assert.rejects(send(reloaded));
    await assert.rejects(send(reloaded,...args));
    assert.notEqual(keys.at(-1),keys.at(-2));
  }
  await assert.rejects(send(reloaded));
  reloaded.clear();
  await assert.rejects(send(reloaded));
  assert.notEqual(keys.at(-1),keys.at(-2));
});

test("reloading a common model can recover only through a still authorized storage route",async t=>{
  let saved="";
  const store={read:()=>saved,write:(_,s)=>{saved=s;return true;}};
  const luna="/work/luna/api/chats/new/send", solar="/work/solar/api/chats/new/send";
  const seen=[];
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    seen.push([url,init.headers.get("X-Galpi-Request")]);
    throw Error("offline");
  });
  const send=(url,commonOpenings)=>postTurn(url,{"X-Galpi-Workspace":"member"},
    {text:"질문",files:[],model:"solar"},
    {common:true,opening:true,preview:false,receipt:openingReceipt(store),commonOpenings});
  await assert.rejects(send(luna,[luna,solar]));
  await assert.rejects(send(solar,[luna,solar]));
  assert.deepEqual(seen[0],seen[1]);
  await assert.rejects(send(solar,[solar]));
  assert.equal(seen[2][0],"/work/solar/api/chats/new/once/send");
  assert.notEqual(seen[2][1],seen[0][1]);
});

test("an expired opening cannot silently replace the original receipt even if tab storage fails",async t=>{
  const keys=[];
  const receipt=openingReceipt({read:()=>"",write:()=>false});
  t.mock.method(globalThis,"fetch",async (_,init)=>{
    keys.push(init.headers.get("X-Galpi-Request"));
    return Response.json({detail:"expired_request_id"},{status:409});
  });
  for(let i=0;i<2;i++) await assert.rejects(postTurn("/chats/new/send",{},
    {text:"질문",files:[]},{common:true,opening:true,preview:false,receipt}),/만료/);
  assert.deepEqual(keys,[keys[0],keys[0]]);
});

test("the document-only binding cannot send a chat, skill or plugin request",async t=>{
  const sent=[];
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    sent.push(JSON.parse(init.body).model);
    return new Response("ok");
  });
  const options={common:true,preview:false};
  const request={text:"초안",files:["saved-v3"],model:"offline"};
  for(const path of ["/chats/new/send","/chats/C1/send","/skill-studio/run","/plugins/run"]){
    await assert.rejects(postTurn(path,{},request,{
      ...options,opening:path==="/chats/new/send",receipt:{claim(){assert.fail("no opening receipt");}},
    }),/내부 AI.*새로고침/);
  }
  assert.deepEqual(sent,[]);
  for(const model of ["internal_1","solar",undefined])
    await postTurn("/chats/C1/send",{},{...request,model},options);
  assert.deepEqual(sent,["internal_1","solar",undefined]);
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
  await assert.rejects(downloadBlob(new Response(null,{status:503})),/원본 다운로드를 다시/);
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

test("attachment rejection is explicit and reuses the receipt only for the same send",async t=>{
  let elapsed=0;
  const receipt=openingReceipt({read:()=>"",write:()=>true});
  const ids=[];
  t.mock.method(performance,"now",()=>elapsed+=16000);
  t.mock.method(globalThis,"fetch",async (_,init)=>{
    ids.push(new Headers(init.headers).get("X-Galpi-Request"));
    return Response.json({detail:"attachment_storage_unavailable"},{status:503});
  });
  for(const opening of [true,true,false]){
    await assert.rejects(postTurn(opening?"/chats/new/send":"/chats/one/send",{},
      {text:"확인",files:["one"]},{common:true,opening,preview:false,receipt}),/첨부 원본/);
  }
  assert.ok(ids[0]);
  assert.deepEqual(ids,[ids[0],ids[0],null]);
});

test("same-length changed download is never saved and the next GET still checks authorization",async t=>{
  const bytes=new TextEncoder().encode("sample");
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),
    n=>n.toString(16).padStart(2,"0")).join("");
  const headers={"Content-Length":"6","X-Galpi-SHA256":hash};
  let requests=0;
  t.mock.method(globalThis,"fetch",async ()=>{
    requests++;
    if(requests===2) return new Response(null,{status:404});
    return new Response("broken",{headers});
  });
  await assert.rejects(downloadFile("/download",{},downloadBlob),/원본/);
  assert.equal(requests,2);
  assert.equal(await (await downloadBlob(new Response(bytes,{headers}))).text(),"sample");
});

test("verified downloads consume the response once and retain binary bytes, length and type",async t=>{
  for(const bytes of [new Uint8Array(0),new Uint8Array([0,255,10,13,254]),new Uint8Array(65537)]) {
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),
      n=>n.toString(16).padStart(2,"0")).join("");
    const headers={"Content-Length":String(bytes.length),"X-Galpi-SHA256":hash,"Content-Type":"application/octet-stream"};
    const response=new Response(bytes,{headers});
    t.mock.method(response,"blob",()=>{throw Error("unexpected conversion before verification");});
    const result=await downloadBlob(response);
    assert.equal(result.type,headers["Content-Type"]);
    assert.deepEqual(new Uint8Array(await result.arrayBuffer()),bytes);
    headers["Content-Length"]=String(bytes.length+1);
    await assert.rejects(downloadBlob(new Response(bytes,{headers})),/incomplete_download/);
    const decoded=await downloadBlob(new Response(bytes,{headers:{...headers,"Content-Encoding":"gzip"}}));
    assert.equal(decoded.size,bytes.length);
  }
});

test("private transcript progress and denial stay specific to this turn", async () => {
  for (const transcript of [true,false]) {
    const phases = transcript ? frame("phase","source_private")+frame("phase","source_recheck") : "";
    const payload=start+phases+frame("done",{turn:"T1",status:"cancelled",error:"permissions_changed"});
    const stages=[];
    const reply=await readReply(new ReadableStream({start(c){
      c.enqueue(new TextEncoder().encode(payload));c.close();
    }}), {start:()=>{},progress:s=>stages.push(s),text:()=>assert.fail("unexpected answer")});
    assert.equal(stages.some(s=>s.includes("원문 다시 확인")),transcript);
    assert.equal(reply.error, transcript ? "transcript_unavailable" : "permissions_changed");
    assert.equal(responseNotice(reply.error).includes("녹취록"),transcript);
  }
});

test("public lookup progress ends before the first answer token",async()=>{
  for(const [stage,label] of [["public_unverified","근거 미확인"],["public_results","조회 완료"]]){
    const payload=start+frame("tool","search_public")+frame("phase",stage)+delta+done;
    const progress=[];
    await readReply(new Response(payload).body,{start:()=>{},progress:s=>progress.push(s),text:()=>{}});
    const searching=progress.indexOf("공공 자료원 검색 중");
    assert.ok(searching>=0&&progress[searching+1].includes(label));
  }
});

for(const detail of ["chat_capacity","chat_rate_limit"]){
  test(detail+" asks for a manual retry without dropping the opening receipt", async t=>{
    const receipt=openingReceipt({read:()=>"",write:()=>true});
    const keys=[];
    t.mock.method(globalThis,"fetch",async (_,init)=>{
      keys.push(new Headers(init.headers).get("X-Galpi-Request"));
      return Response.json({detail},{status:429,headers:{"Retry-After":"2"}});
    });
    for(const opening of [true,true,false]){
      await assert.rejects(postTurn(opening?"/chats/new/send":"/chats/one/send",{},
        {text:"질문",files:[]},{common:true,opening,preview:false,receipt}),/처리할 수 있는 요청 수에 도달했습니다.*잠시 후 다시 전송/);
    }
    assert.ok(keys[0]);
    assert.deepEqual(keys,[keys[0],keys[0],null]);
  });
}
