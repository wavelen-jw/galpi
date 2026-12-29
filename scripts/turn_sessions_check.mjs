import assert from "node:assert/strict";
import test from "node:test";
import {TurnSessions} from "../web/turnSessions.ts";
import {readReply,StreamInterrupted} from "../web/turnStream.ts";

const snapshot=(id="a",turn="T1",status="running")=>({id,head:turn,turns:[{id:turn,status}]});
function watch(manager,request,chat="a") {
  const output=[];
  const sink=value=>output.push(value);
  return {output,feed:manager.view(request,chat,{start:sink,progress:sink,text:sink})};
}

test("only a confirmed running head can resume buffered text, and only once",()=>{
  const manager=new TurnSessions();
  const first=manager.begin("가",false,1);
  assert.equal(manager.begin("중복",false,2),undefined);
  const {feed,output}=watch(manager,first);
  assert.equal(manager.leave(),false);
  feed.start("T1");
  feed.text("앞");
  assert.ok(manager.leave());
  feed.progress("수신 중");
  feed.text(old=>old+"뒤");
  assert.deepEqual(output,["T1","앞"]);
  for(const other of [snapshot("b"),snapshot("a","T2"),snapshot("a","T1","completed"),{...snapshot(),head:"T2"}]){
    assert.equal(manager.rejoin(other),undefined);
  }
  const other=manager.begin("나",true,10);
  assert.equal(manager.rejoin(snapshot()),undefined);
  assert.equal(manager.current,other);
  assert.equal(manager.current.retry,true);
  assert.ok(manager.end(other));
  assert.equal(manager.finish(other),"foreground");
  assert.equal(manager.rejoin(snapshot()),first);
  assert.equal(manager.current.answer,"앞뒤");
  assert.equal(manager.current.step,"수신 중");
  feed.text("재작성");
  assert.deepEqual(output,["T1","앞","재작성"]);
  assert.equal(manager.end(first),true);
  assert.equal(manager.leave(),false);
  assert.equal(manager.finish(first),"foreground");
  assert.equal(manager.finish(first),"stale");
});

test("late completion, editor cleanup and account replacement cannot claim a newer request",()=>{
  const manager=new TurnSessions();
  const first=manager.begin("첫 요청",false,1);
  const {feed,output}=watch(manager,first);
  feed.start("T1");
  manager.leave();
  assert.equal(manager.end(first),false);
  assert.equal(manager.rejoin(snapshot()),undefined);
  const next=manager.begin("다음 요청",false,2);
  assert.equal(manager.finish(first),"background");
  assert.equal(manager.current,next);
  const old=watch(manager,next);
  manager.clear();
  const fresh=manager.begin("새 계정",false,3);
  old.feed.start("T1");old.feed.text("다른 계정");
  feed.text("지난 답변");
  assert.equal(manager.finish(next),"stale");
  assert.equal(manager.current,fresh);
  assert.deepEqual(old.output,[]);
  assert.deepEqual(output,["T1"]);
});

test("the SSE reader can finish out of order without publishing into the visible answer",async()=>{
  const manager=new TurnSessions();
  const enc=new TextEncoder();
  function open(chat,id){
    const request=manager.begin(chat,false,1);
    const {feed,output}=watch(manager,request,chat);
    let send,close;
    const body=new ReadableStream({start(c){
      send=(type,value)=>c.enqueue(enc.encode("data:"+JSON.stringify({type,value})+"\n\n"));
      close=()=>c.close();
    }});
    const done=readReply(body,feed).finally(()=>manager.end(request));
    send("start",id);
    return {request,send,done,close,output};
  }
  const a=open("a","T1");
  a.send("delta","문구");
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(manager.leave());
  const b=open("b","T2");
  b.send("delta","별개");
  a.send("delta"," 누적");a.send("done",{turn:"T1",status:"completed"});a.close();
  await a.done;
  assert.equal(manager.finish(a.request),"background");
  assert.equal(a.request.answer,"문구 누적");
  assert.ok(!a.output.includes("문구 누적"));
  assert.equal(manager.current,b.request);
  b.close();
  await assert.rejects(b.done,StreamInterrupted);
  assert.equal(manager.finish(b.request),"foreground");
  assert.equal(manager.current,undefined);
  assert.equal(b.request.answer,"별개");
});

test("leaving an accepted transcript wait cancels reads and prevents a stale rejoin",()=>{
  const manager=new TurnSessions();
  const request=manager.begin("first",false,1);
  // The server sent acceptance headers but no start frame.
  assert.equal(manager.end(request),true);
  const wait=manager.watch(request,"a","T1");
  assert.equal(manager.leave(),true);
  assert.equal(wait.aborted,true);
  assert.equal(manager.rejoin(snapshot()),undefined);
  const next=manager.begin("second",false,2);
  assert.equal(manager.finish(request),"background");
  assert.equal(manager.current,next);
  assert.throws(()=>manager.watch(request,"a","T1"));
  manager.end(next);
  const second=manager.watch(next,"b","T2");
  manager.clear();
  assert.equal(second.aborted,true);
  assert.equal(manager.finish(next),"stale");
});
