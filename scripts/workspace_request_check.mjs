import assert from "node:assert/strict";
import test from "node:test";
import {workspaceRequest} from "../web/workspaceRequest.ts";

const base = "/work/solar/api";
const auth = Object.freeze({"X-Galpi-Workspace": "synthetic"});
const request = (...args) => workspaceRequest(base, auth, true, false, ...args);

test("GET and POST keep the selected home, its credentials and JSON payload", async t => {
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ok: true}));
  assert.deepEqual(await request("/chats"), {ok: true});
  const local = {Authorization: "Bearer fixture"};
  const data = {name: "가상 자료", version: 3};
  await workspaceRequest("/api", local, false, undefined, "/chats", "POST", data);
  assert.deepEqual(fetch.mock.calls.map(c => c.arguments), [
    [base + "/chats", {method: "GET", headers: {...auth, "Content-Type": "application/json"},
      signal: undefined, body: undefined}],
    ["/api/chats", {method: "POST", headers: {...local, "Content-Type": "application/json"},
      signal: undefined, body: JSON.stringify(data)}],
  ]);
});

test("only metadata reads and file moves get the built-in 20 second deadline", async t => {
  const timeout = t.mock.method(AbortSignal, "timeout", () => new AbortController().signal);
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({}));
  const bounded = [
    ["/files/doc/versions"], ["/files/doc/index"], ["/workspace-bin"], ["/workspace-hub?scope=all"],
    ["/files/doc/versions/compare", "POST"], ["/account/library/search", "POST"],
    ["/files/doc/workspace", "PUT", {workspace: "next"}],
  ];
  for (const args of bounded) {
    await request(...args);
    assert.deepEqual(timeout.mock.calls.at(-1).arguments, [20000]);
    assert.equal(fetch.mock.calls.at(-1).arguments[1].signal, timeout.mock.calls.at(-1).result);
  }
  assert.equal(fetch.mock.calls.at(-1).arguments[1].body, '{"workspace":"next"}');
  for (const args of [["/workspace-hub"], ["/files/doc/versions", "POST"], ["/chats/doc/workspace", "PUT"]]) {
    await request(...args);
    assert.equal(fetch.mock.calls.at(-1).arguments[1].signal, undefined);
  }
  assert.equal(timeout.mock.callCount(), bounded.length);
  assert.equal(fetch.mock.callCount(), bounded.length + 3);
});

test("caller signal replaces the deadline and cancellation never retries", async t => {
  const reason = new DOMException("cancelled", "AbortError");
  const signal = AbortSignal.abort(reason);
  const timeout = t.mock.method(AbortSignal, "timeout");
  const fetch = t.mock.method(globalThis, "fetch", async (_, options) => {
    assert.equal(options.signal, signal);
    options.signal.throwIfAborted();
  });
  for (const method of ["GET", "PUT"]) {
    const path = method === "GET" ? "/workspace-bin" : "/files/doc/workspace";
    await assert.rejects(request(path, method, undefined, signal), err => err === reason);
  }
  assert.equal(timeout.mock.callCount(), 0);
  assert.equal(fetch.mock.callCount(), 2);
});

test("read timeout covers headers and response body, move timeout is passed through", async t => {
  const timeout = new DOMException("elapsed", "TimeoutError");
  t.mock.method(AbortSignal, "timeout", () => AbortSignal.abort(timeout));
  const fetch = t.mock.method(globalThis, "fetch", async (_, {method, signal}) => {
    if (method === "POST") return {ok: true, json: async () => signal.throwIfAborted()};
    signal.throwIfAborted();
  });
  const timedOut = {message: "파일 정보를 불러오는 데 시간이 걸립니다. 잠시 후 다시 시도하세요.", cause: timeout};
  await assert.rejects(request("/files/doc/index"), timedOut);
  await assert.rejects(request("/files/doc/versions/compare", "POST"), timedOut);
  await assert.rejects(request("/files/doc/workspace", "PUT"), err => err === timeout);
  assert.equal(fetch.mock.callCount(), 3);
});

test("version, move, scope and decision conflicts preserve distinct notices and never replay", async t => {
  let detail;
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({detail}, {status: 409}));
  const cases = [
    ["/files/doc/versions", "POST", "history_draft", "온편집에 임시본이 있습니다. 먼저 저장하고 다시 시도해 주세요."],
    ["/files/doc", "DELETE", "original_unavailable", "원본 파일을 확인할 수 없어 복원하지 않았습니다."],
    ["/files/doc/workspace", "PUT", "history_draft", "미저장 임시본을 먼저 저장하세요."],
    ["/files/doc/workspace", "PUT", "history_changed", "버전이 변경되어 이동하지 않았습니다. 최신 버전을 확인한 뒤 다시 이동하세요."],
    ["/files/doc/workspace", "PUT", "work_link_changed", "파일 위치가 이미 변경됐습니다. 현재 위치를 확인하세요."],
    ["/chats/one/workspace", "PUT", "work_files_need_same_scope", "업무공간에서 이 대화에 첨부하거나 저장한 파일의 업무 범위를 먼저 맞춰 주세요."],
    ["/decisions", "POST", "changed", "원문, 업무 연결 또는 이전 결정이 달라졌습니다. 목록을 확인하고 다시 선택하세요."],
  ];
  for (const [path, method, code, message] of cases) {
    detail = code;
    await assert.rejects(request(path, method), {message});
  }
  assert.equal(fetch.mock.callCount(), cases.length);
});

test("hosted session, local token, demo quota and storage failure use the correct messages", async t => {
  let status;
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({detail: "storage_unavailable"}, {status}));
  const cases = [
    [401, true, false, "로그인 시간이 지나거나 계정이 바뀌었습니다. 새로고침 후 다시 접속하세요."],
    [401, false, false, "접속 정보를 확인해 주세요."],
    [403, true, true, "이 작업에 필요한 권한을 확인해 주세요."],
    [429, true, true, "테스트 웹의 요청 한도에 도달했습니다. 저장된 대화와 예시는 계속 볼 수 있습니다."],
    [429, true, false, "요청을 완료하지 못했습니다 (429). 다시 시도해 주세요."],
    [503, true, false, "저장소에 연결하지 못했습니다. 잠시 후 처리 결과를 확인해 주세요."],
  ];
  for (const [code, hosted, demoEnabled, message] of cases) {
    status = code;
    await assert.rejects(workspaceRequest(base, auth, hosted, demoEnabled, "/chats"), {message});
  }
  assert.equal(fetch.mock.callCount(), cases.length);
});

test("only transient transcript GET failures qualify for accepted turn recovery", async t => {
  const {TemporaryReadFailure}=await import("../web/turnStream.ts");
  let status=503;
  const fetch=t.mock.method(globalThis,"fetch",async()=>Response.json({},{status}));
  for(status of [502,503,504])await assert.rejects(request("/chats/C1"),TemporaryReadFailure);
  for(const [path,method,code] of [["/chats/C1","GET",403],["/chats/C1/send","POST",503],["/files","GET",503]]){
    status=code;
    await assert.rejects(request(path,method),e=>!(e instanceof TemporaryReadFailure));
  }
  assert.equal(fetch.mock.calls.length,6);
});
