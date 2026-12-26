// The host and editor are separate origins in an isolated offline browser.
// A worker can prepare only a new scratch document and export the checked bytes.
import {OneditHostClient, schemaDocument} from "/sdk/index.js";

let client, candidate;
export async function prepare({editor, credentials, markdown}) {
  const frame = document.querySelector("iframe");
  const session = await OneditHostClient.connect(frame, editor, credentials);
  client = session.client;
  const caps = await client.request("getCapabilities", {});
  const method = schemaDocument("request").anyOf.find(p => p.properties?.method?.const==="prepareDocument");
  if (!method?.properties.params.anyOf.some(p=>p.properties?.fitPage?.const==="uniform-line-spacing") ||
      !caps.notes.includes("public-report-v1") || !caps.notes.includes("fit-one-page-v1"))
    return {error:"runtime"};
  const {binding, dirty} = await client.request("getState", {});
  if (dirty) return {error:"integrity"};
  const destination = {documentId:crypto.randomUUID(), workingCopyId:crypto.randomUUID(), hostVersion:"initial"};
  // Only the service's square section captions are formatted. Escape GFM
  // punctuation in each title and sentence so user edits stay literal.
  const source = markdown.replace(/^(##|###|○) (.*)$/gm, (_,prefix,text) =>
    (prefix==="###" ? "##" : prefix)+" "+text.replace(/[\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e]/g,"\\$&"));
  let draft;
  try {
    draft = await client.request("prepareDocument", {
      markdown:source, destination, replaceDirty:false, reportMode:"public-report-v1",
      fitPage:"uniform-line-spacing",
    }, {binding});
  } catch (e) {
    if (e.code==="INVALID_SPEC") return {error:"layout"};
    throw e;
  }
  const {layout,blocks} = draft;
  if (draft.replaceDirty || Object.keys(destination).some(k => draft.destination[k]!==destination[k]))
    return {error:"integrity"};
  const claims = {subjectId:draft.candidateId, digest:draft.previewDigest, kind:"create",
    binding, sessionId:client.sessionId, expiresAt:draft.expiresAt};
  candidate = {draft, binding};
  return {layout, count:blocks.length, claims, destination, operationId:crypto.randomUUID()};
}

export async function exportDraft({approval,operationId}) {
  const {draft,binding}=candidate;
  const {state}=await client.request("commitPreparedDocument",{
    candidateId:draft.candidateId,approval
  }, {binding,operationId});
  const {pageCount}=await client.request("getLayoutReport", {}, {binding:state.binding});
  if (pageCount!==1) return {error:"overflow"};
  const file=await client.request("exportDocument",{format:"hwpx"},{binding:state.binding});
  if (draft.bytesHash!==file.sha256) return {error:"integrity"};
  // Independently reopen the same HWPX in a fresh copy of the pinned native
  // engine. The SDK's overflow measurement covers exactly this hash.
  const data = new Uint8Array(file.bytes);
  const {HwpDocument,default:init}=await import("/rhwp.js");
  await init({module_or_path:"/rhwp_bg.wasm"});
  const doc=HwpDocument.openExternalDocument(data,"hwpx");
  try {
    if (doc.pageCount()!==1) return {error:"overflow"};
    const {blocks}=draft;
    if (blocks.every(b=>b.kind==="paragraph") &&
        (doc.getParagraphCount(0)!==blocks.length ||
         blocks.some((b,i)=>doc.getTextRange(0,i,0,doc.getParagraphLength(0,i))!==b.text)))
      return {error:"integrity"};
    if (!doc.renderPageSvg(0).includes("<text")) return {error:"layout"};
  } finally {
    doc.free();
  }
  const encoded=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(new Blob([data]));
  });
  return {encoded,sha:file.sha256};
}
