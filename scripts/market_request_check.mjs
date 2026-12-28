import assert from "node:assert/strict";
import test from "node:test";
import {marketRequest} from "../web/marketRequest.ts";

test("retry an interrupted market read once, never repeat writes or bypass denial",async t=>{
  const controller=new AbortController();
  let calls=0;
  const request=action=>marketRequest("account",{action,view:{offset:36}},controller.signal);
  const mock=t.mock.method(globalThis,"fetch",async (_url,{body})=>{
    calls++;
    assert.equal(JSON.parse(body).view.offset,36);
    if(calls===1)throw new TypeError("lost");
    return Response.json({ok:true});
  });
  assert.equal((await request("market.list")).result.ok,true);
  assert.equal(calls,2);
  mock.mock.mockImplementation(async()=>Response.json({}, {status:503}));
  assert.equal((await request("market.publish")).response.status,503);
  assert.equal(mock.mock.callCount(),3);
  assert.equal((await request("market.list")).response.status,503);
  assert.equal(mock.mock.callCount(),5);
  mock.mock.mockImplementation(async()=>Response.json({}, {status:403}));
  assert.equal((await request("market.list")).response.status,403);
  assert.equal(mock.mock.callCount(),6);
  mock.mock.mockImplementation(async()=>{controller.abort();throw new TypeError("closed");});
  await assert.rejects(request("market.list"));
  assert.equal(mock.mock.callCount(),7);
});
