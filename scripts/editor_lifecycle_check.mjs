// Exercise the real Editor, including checkpoint.ts, without an iframe, DB or credentials.
import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {getEventListeners} from "node:events";
import {build} from "esbuild";

const result = await build({
  entryPoints:["web/onedit.ts"], platform:"node", format:"esm", bundle:true, write:false,
  define:{"import.meta.url":JSON.stringify(import.meta.url), "import.meta.env":"{}", "__ONEDIT_210__":"true"},
  plugins:[{name:"offline-sdk", setup(builder){
    builder.onResolve({filter:/^onedit-.*-sdk$/}, () => ({
      path:"data:text/javascript,export const methods={},OneditHostClient=null,openApprovalDigest=null;", external:true,
    }));
  }}],
});
const {Editor} = await import("data:text/javascript;base64," + Buffer.from(result.outputFiles[0].contents).toString("base64"));
const digest = text => createHash("sha256").update(text).digest("hex");
const original = "교육 장소 미정";
const revised = "교육 장소 누리관";
const file = new TextEncoder().encode("synthetic working copy");
const saved = {sha256:digest(file), hostVersion:"edition-2", name:"교육.hwpx", version:2, proof:"receipt"};
const denied = detail => Response.json({detail},{status:409});

test("editor admission is bound to the designated origin and window and is sent only once", async t=>{
  const host = Object.assign(new EventTarget(), {setTimeout, clearTimeout});
  const prior = Object.getOwnPropertyDescriptor(globalThis, "window");
  globalThis.window = host;
  t.after(() => {
    if (prior) Object.defineProperty(globalThis, "window", prior);
    else delete globalThis.window;
  });
  const editorOrigin = "https://editor.test";
  const session = {editorOrigin, sessionId:"session", permissions:["read"], ticket:"fixture"};
  const editor = new Editor({apiRoot:"/work", headers:{}}, "", session, () => {});
  const sent = [];
  const frame = {contentWindow:{postMessage:(data,target)=>sent.push({data,target})}};
  const message = (origin,source,type="galpi-pending") =>
    host.dispatchEvent(Object.assign(new Event("message"), {origin,source,data:{type}}));
  const connected = editor.connect(frame);
  assert.equal(frame.src, editorOrigin + "/galpi-connect");
  assert.equal(getEventListeners(host,"message").length,1);
  message("https://other.test",frame.contentWindow);
  message(editorOrigin,{});
  assert.deepEqual(sent,[]);
  assert.equal(session.ticket,"fixture");
  message(editorOrigin,frame.contentWindow);
  message(editorOrigin,frame.contentWindow);
  assert.equal(session.ticket,"");
  assert.deepEqual(sent,[{data:{type:"galpi-admit",ticket:"fixture"},target:editorOrigin}]);
  message(editorOrigin,frame.contentWindow,"galpi-denied");
  await assert.rejects(connected,/editor_admission_denied/);
  assert.equal(getEventListeners(host,"message").length,0);
});

async function fixture(t, {checkpoints=false}={}) {
  const session = {sessionId:"session", permissions:["read","edit"], checkpoints};
  const editor = new Editor({apiRoot:"/work",headers:{}}, "chat", session, () => {});
  editor.name = saved.name;
  editor.source = "edition-1";
  editor.versionBase = true;
  editor.caps = {notes:["document-name-v1"], methods:["getState","exportDocument","releaseExport"],
    formats:{export:["hwpx"]}};
  const state = {dirty:true, hasSelection:true, selectionRevision:1, binding:{
    documentId:"doc", documentInstanceId:"instance", workingCopyId:"copy", mutationRevision:7, hostVersion:editor.source,
  }};
  const move = changes => { state.binding = {...state.binding,...changes}; };
  const calls = [];
  const seen = method => calls.filter(c=>c.method===method).map(c=>c.data);
  const listeners = new Set();
  t.after(() => listeners.forEach(fn=>fn({event:"session-closed"})));
  const sdk = {
    getCapabilities:()=>editor.caps,
    getState:()=>structuredClone(state),
    captureSelection:()=>({
      binding:structuredClone(state.binding), selectionRevision:state.selectionRevision,
      snapshotId:"snap-"+state.selectionRevision, targetId:"target-"+state.selectionRevision,
      sourceSha256:digest(original), formatDigest:"format", expiresAt:Date.now()+60000,
    }),
    readSelection:()=>({text:original}),
    previewEdits:({targetId,replacement})=>({
      targetId, before:original, after:replacement, sourceSha256:digest(original), formatDigest:"format",
      proposalId:"proposal-"+seen("previewEdits").length,
    }),
    discardProposal:()=>({}), releaseSnapshot:()=>({}), releaseExport:()=>({}),
    applyProposal:()=>{move({mutationRevision:state.binding.mutationRevision+1});return {applied:true};},
    exportDocument:(_, {binding})=>({format:"hwpx", binding, exportRevision:binding.mutationRevision,
      exportId:"export-"+seen("exportDocument").length, bytes:file.slice().buffer, byteLength:file.length, sha256:digest(file)}),
    acknowledgeSave:({hostVersion})=>{move({hostVersion});state.dirty=false;return {savedRevision:7};},
  };
  editor.client = {
    subscribe(fn){listeners.add(fn);return ()=>listeners.delete(fn);},
    async request(method,data,options){
      calls.push({method,data});
      return sdk[method](data,options);
    },
  };
  const host = {
    review:()=>({operationId:"op-"+seen("review").length,reviewId:"review-"+seen("review").length,expiresAt:Date.now()+60000}),
    approve:({reviewId})=>({reviewId}),
    discard:()=>({}),
    renew:()=>({}),
    save:()=>saved,
    "checkpoint-start":()=>({slot:"draft",version:"first"}),
    checkpoint:({writeId,sha256})=>({version:"second",writeId,sha256}),
  };
  t.mock.method(globalThis,"fetch",async (url,init)=>{
    assert.match(url,/^\/work\/onedit\//);
    const method = url.split("/").at(-1);
    const data = JSON.parse(new Headers(init.headers).get("X-Onedit-Export") ?? init.body);
    calls.push({method,data});
    const response = host[method](data);
    return response instanceof Response ? response : Response.json(response);
  });
  await editor.sync();
  return {editor,state,move,sdk,host,seen};
}

for (const [field,value] of Object.entries({hostVersion:"another-edition", mutationRevision:8,
  workingCopyId:"another-copy", documentInstanceId:"reopened", documentId:"another-document"})) {
  test("approval cannot cross "+field, async t=>{
    const {editor,move,seen} = await fixture(t);
    const pin = await editor.capture(undefined,undefined,"edit");
    await editor.propose(pin,revised);
    assert.equal(seen("review").length,1);
    move({[field]:value});
    await assert.rejects(editor.approve(),/STALE_DOCUMENT/);
    await assert.rejects(editor.approve(),/PREVIEW_EXPIRED/);
    assert.equal(editor.review,undefined);
    assert.deepEqual(seen("approve"),[]);
    assert.deepEqual(seen("applyProposal"),[]);
  });
}

test("reselecting identical text invalidates the prior handle, cancellation requires fresh approval", async t=>{
  const {editor,state,seen} = await fixture(t);
  const first = await editor.capture(undefined,undefined,"edit");
  state.selectionRevision++;
  const second = await editor.capture(undefined,undefined,"edit");
  await assert.rejects(editor.context(first),/STALE_DOCUMENT/);
  await assert.rejects(editor.propose(first,revised),/STALE_DOCUMENT/);
  assert.deepEqual(seen("previewEdits"),[]);
  await editor.propose(second,revised,undefined,"turn");
  await editor.cancel();
  await assert.rejects(editor.approve(),/PREVIEW_EXPIRED/);
  assert.deepEqual(seen("discardProposal"),[{proposalId:"proposal-1"}]);
  assert.deepEqual(seen("discard").map(x=>x.reviewId),["review-1"]);
  assert.deepEqual(seen("applyProposal"),[]);
  await editor.reopen("turn");
  await editor.approve();
  assert.deepEqual(seen("approve").map(x=>x.reviewId),["review-2"]);
  assert.deepEqual(seen("applyProposal").map(x=>x.proposalId),["proposal-2"]);
  await assert.rejects(editor.approve(),/PREVIEW_EXPIRED/);
});

test("a lost application receipt recovers the original operation without applying twice", async t=>{
  const {editor,seen,sdk,move} = await fixture(t);
  await editor.propose(await editor.capture(undefined,undefined,"edit"),revised);
  sdk.applyProposal = ()=>{throw Object.assign(new Error(),{code:"OUTCOME_UNKNOWN"});};
  sdk.getOperation = ()=>({status:"pending"});
  await editor.approve();
  assert.equal(editor.operation.id,"op-1");
  await assert.rejects(editor.approve(),/PREVIEW_EXPIRED/);
  move({mutationRevision:8});
  sdk.getOperation = ()=>({receipt:{ok:true,result:{applied:true}}});
  await editor.recover();
  assert.equal(editor.operation,undefined);
  assert.deepEqual(seen("getOperation").map(x=>x.operationId),["op-1","op-1"]);
  assert.equal(seen("applyProposal").length,1);
});

test("unconfirmed save retains only its ticket and retries lookup without a second upload", async t=>{
  const {editor,seen,host} = await fixture(t);
  host.save = ()=>{throw new TypeError("offline");};
  host["save-state"] = ()=>denied("editor_save_pending");
  await assert.rejects(editor.save(),/editor_save_pending/);
  assert.equal(editor.unsaved,true);
  assert.equal(editor.pendingSave.exportId,"export-1");
  assert.ok(!("bytes" in editor.pendingSave));
  assert.equal(seen("acknowledgeSave").length,0);
  host["save-state"] = ()=>saved;
  await editor.save();
  assert.equal(editor.pendingSave,undefined);
  assert.equal(editor.unsaved,false);
  assert.equal(editor.displayLabel,"교육.hwpx · v2");
  assert.equal(seen("save").length,1);
  assert.deepEqual(seen("save-state").map(x=>x.exportId),["export-1","export-1"]);
  assert.equal(seen("acknowledgeSave").length,1);
});

for (const conflict of [false,true]) {
  test("a rejected save restarts checkpoints, "+(conflict?"a draft conflict stays visible":"a good draft still needs formal save"), async t=>{
    const {editor,host,seen} = await fixture(t,{checkpoints:true});
    host.save = ()=>denied("editor_save_conflict");
    await assert.rejects(editor.save(),/editor_save_conflict/);
    assert.equal(seen("renew").length,1);
    assert.deepEqual(seen("renew")[0].resumeBinding,editor.state.binding);
    assert.equal(editor.pendingSave,undefined);
    assert.equal(editor.canBackUp,true);
    assert.deepEqual(seen("releaseExport"),[{exportId:"export-1"}]);
    assert.deepEqual(seen("save-state"),[]);
    if(conflict){
      host.checkpoint=()=>denied("editor_draft_conflict");
      await assert.rejects(editor.flushDraft(), e=>e.cause?.code==="DRAFT_CONFLICT");
      assert.equal(editor.canBackUp,false);
      assert.ok(editor.draftIssue);
    }else{
      await editor.flushDraft();
      assert.equal(editor.draftLabel,"임시 저장됨");
      assert.equal(editor.canBackUp,true);
    }
    assert.equal(editor.unsaved,true);
    assert.equal(seen("checkpoint").length,1);
    assert.equal(seen("checkpoint")[0].ifMatch,"first");
    assert.equal(seen("acknowledgeSave").length,0);
    assert.deepEqual(seen("releaseExport").map(x=>x.exportId),["export-1","export-2"]);
  });
}

test("a download can follow one newer edit but a save cannot silently switch revision", async t=>{
  const {editor,sdk,move,seen} = await fixture(t);
  const exportDocument=sdk.exportDocument;
  const interrupt = (_, {binding})=>{
    move({mutationRevision:binding.mutationRevision+1});
    sdk.exportDocument=exportDocument;
    throw Object.assign(new Error("STALE_DOCUMENT"),{code:"STALE_DOCUMENT"});
  };
  sdk.exportDocument=interrupt;
  const out=await editor.export("download");
  assert.equal(out.exportRevision,8);
  await editor.releaseExport(out,true);
  assert.equal(seen("exportDocument").length,2);
  sdk.exportDocument=interrupt;
  await assert.rejects(editor.save(),/STALE_DOCUMENT/);
  assert.equal(seen("exportDocument").length,3);
  assert.equal(seen("save").length,0);
  assert.equal(editor.unsaved,true);
});

test("a late named receipt acknowledges only the saved revision and leaves newer edits dirty", async t=>{
  const {editor,host,sdk,move,seen} = await fixture(t);
  host.save = ()=>{move({mutationRevision:8});return saved;};
  host["save-state"] = ()=>({...saved,proof:"advanced-receipt"});
  sdk.acknowledgeSave = ({hostVersion})=>{move({hostVersion});return {savedRevision:7};};
  await editor.save();
  assert.equal(seen("save")[0].namedReceipt,true);
  assert.equal(seen("save-state")[0].advanced,true);
  const [ack]=seen("acknowledgeSave");
  assert.equal(ack.proof,"advanced-receipt");
  assert.ok(!("fileName" in ack));
  assert.equal(editor.pendingSave,undefined);
  assert.equal(editor.unsaved,true);
  assert.equal(editor.state.binding.mutationRevision,8);
  assert.equal(editor.state.binding.hostVersion,saved.hostVersion);
  await assert.rejects(editor.currentFile(),/저장/);
});

test("cancelling a review while the host approves never applies it", async t=>{
  const {editor,host,seen} = await fixture(t);
  await editor.propose(await editor.capture(undefined,undefined,"edit"),revised);
  host.approve = () => {
    editor.clearSelection();
    return {reviewId:"review-1"};
  };
  await assert.rejects(editor.approve(),/PREVIEW_EXPIRED/);
  assert.equal(seen("approve").length,1);
  assert.deepEqual(seen("discard"),[{sessionId:"session",reviewId:"review-1",operationId:"op-1",binding:editor.state.binding}]);
  assert.deepEqual(seen("applyProposal"),[]);
});

test("a released selection cannot publish a late preview", async t=>{
  const {editor,host,seen} = await fixture(t);
  const pin = await editor.capture(undefined,undefined,"edit");
  const review = host.review;
  host.review = () => {
    editor.clearSelection();
    return review();
  };
  await assert.rejects(editor.propose(pin,revised),/STALE_DOCUMENT/);
  assert.equal(editor.review,undefined);
  assert.deepEqual(seen("discardProposal"),[{proposalId:"proposal-1"}]);
  assert.deepEqual(seen("discard").map(x=>x.reviewId),["review-1"]);
});

test("a snapshot for the wrong working copy is released before reading text", async t=>{
  const {editor,sdk,seen} = await fixture(t);
  const capture = sdk.captureSelection;
  sdk.captureSelection = () => {
    const snap = capture();
    snap.binding.workingCopyId = "different-copy";
    return snap;
  };
  await assert.rejects(editor.capture(undefined, undefined, "ask"), /STALE_DOCUMENT/);
  assert.equal(editor.pin,undefined);
  assert.deepEqual(seen("readSelection"),[]);
  assert.deepEqual(seen("releaseSnapshot"),[{snapshotId:"snap-1"}]);
});

for (const field of ["before","after","formatDigest","targetId","sourceSha256"]) {
  test("an edit preview with mismatched "+field+" is discarded before review", async t=>{
    const {editor,sdk,seen} = await fixture(t);
    const preview = sdk.previewEdits;
    sdk.previewEdits = request => ({...preview(request),[field]:"wrong"});
    const pin = await editor.capture(undefined,undefined,"edit");
    await assert.rejects(editor.propose(pin,revised), /SOURCE_MISMATCH/);
    assert.deepEqual(seen("review"),[]);
    assert.deepEqual(seen("discardProposal"),[{proposalId:"proposal-1"}]);
    assert.equal(editor.review,undefined);
  });
}

test("a lost SDK save response requires the new host edition before clearing dirty state", async t=>{
  const {editor,sdk,host,seen,move,state} = await fixture(t);
  sdk.acknowledgeSave = () => { throw Object.assign(Error("timeout"), {code:"TIMEOUT"}); };
  await assert.rejects(editor.save(), /편집기 확인에 실패/);
  assert.equal(editor.pendingSave.exportId,"export-1");
  assert.equal(editor.unsaved,true);
  const {hostVersion}=saved;
  sdk.acknowledgeSave = () => {
    move({hostVersion});
    state.dirty=false;
    throw Object.assign(Error("timeout"), {code:"TIMEOUT"});
  };
  // Resolve the original receipt without creating another edition.
  host["save-state"]=()=>saved;
  await editor.save();
  assert.equal(editor.pendingSave,undefined);
  assert.equal(editor.source,hostVersion);
  assert.equal(seen("save").length,1);
});

test("only a second lost-session response ends recovery, and only the same revision is downloadable", async t=>{
  const {editor,host,move,seen}=await fixture(t,{checkpoints:true});
  editor.connected=false;
  editor.interrupted=true;
  editor.localCopy={binding:editor.state.binding,bytes:file.buffer};
  host.renew=()=>{throw new TypeError("offline");};
  await assert.rejects(editor.reconnect(),/offline/);
  assert.doesNotMatch(editor.invalid,/종료/);
  assert.ok(editor.canReconnect);
  host.renew=()=>denied("editor_session");
  await editor.reconnect();
  assert.match(editor.invalid,/종료/);
  assert.equal(editor.rescueCopy,file.buffer);
  move({mutationRevision:9});
  await editor.sync();
  assert.equal(editor.rescueCopy,undefined);
  assert.equal(seen("save").length,0);
});

test("a revoked login cannot expose the temporary download", async t=>{
  const {editor,host}=await fixture(t,{checkpoints:true});
  editor.interrupted=true;
  editor.localCopy={binding:editor.state.binding,bytes:file.buffer};
  host.renew=()=>denied("editor_access_changed");
  await assert.rejects(editor.reconnect(),/editor_access_changed/);
  assert.equal(editor.canReconnect,false);
  assert.equal(editor.rescueCopy,undefined);
});
