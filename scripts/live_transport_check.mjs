// The pinned editor can send a write immediately after the handshake. No
// ambiguous close may cause the transport to replay enter or an edit.
import test from "node:test";
import assert from "node:assert/strict";
import {setImmediate as tick} from "node:timers/promises";

const path = "/r/" + "a".repeat(36) + "/live";
const origin = "wss://editor.test";
let last;
class Native {
  frames = [];
  constructor(){last=this;}
  send(message){this.frames.push(message);}
  close(){}
}
globalThis.window = {WebSocket:Native};
globalThis.location = {host:"editor.test"};
globalThis.CloseEvent = class {constructor(type,{code}){this.code=code;}};
await import("../galpi/onedit/live_transport.js");
const Socket = globalThis.window.WebSocket;

test("only intercepted live sockets can switch, never after open or a policy close",async t=>{
  const request=t.mock.method(globalThis,"fetch",()=>Promise.reject(Error("unexpected")));
  assert.ok(new Socket(origin+"/other") instanceof Native);
  assert.ok(new Socket("wss://other.test"+path) instanceof Native);
  for(const mode of ["opened","cancelled",4003,1008]){
    const s=new Socket(origin+path);
    const native=last;
    s.onopen=()=>{s.send("enter");s.send("edit");};
    if(mode==="opened")native.onopen();
    if(mode==="cancelled")s.close();
    native.onclose({code:typeof mode==="number"?mode:1006});
    await tick();
    assert.equal(s.readyState,3);
    assert.deepEqual(native.frames,mode==="opened"?["enter","edit"]:[]);
  }
  assert.equal(request.mock.callCount(),0);
});

test("a lost HTTPS write receipt never resends data or changes transports",async t=>{
  const calls=[];
  t.mock.method(globalThis,"fetch",async (url,{headers,body,signal})=>{
    assert.equal(url,path);
    const action=headers["X-Galpi-Live"];
    calls.push([action,body]);
    if(action==="enter")return new Response(null,{status:201,headers:{"X-Galpi-Channel":"test"}});
    if(action==="poll")return new Promise((_,reject)=>signal.addEventListener("abort",reject));
    if(action==="close")return new Response(null,{status:204});
    throw Error("lost response");
  });
  const s=new Socket(origin+path);
  s.onopen=()=>{s.send("enter");s.send("edit");s.send("queued");};
  last.onclose({code:1006});
  await tick();
  assert.equal(s.readyState,3);
  assert.deepEqual(calls.map(([action])=>action),["enter","poll","text","close"]);
  assert.equal(calls[2][1],"edit");
  assert.deepEqual(last.frames,[]);
});
