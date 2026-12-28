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
  // Backslash escapes for brackets and parentheses form TeX delimiters
  // before GFM unescaping in Onedit 2.1.13. Encode literal delimiters once.
  const escape = ch => "()[]$".includes(ch) ? "&#"+ch.charCodeAt(0)+";" : "\\"+ch;
  const source = markdown.replace(/^(##|###|○) (.*)$/gm, (_,prefix,text) =>
    (prefix==="###" ? "##" : prefix)+" "+text.replace(/[\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e]/g,escape));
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

// Each GFM table occupies one body paragraph. Verify its shape and every
// cell independently: concatenated text alone cannot detect a shifted value.
function sameBlock(doc, block, index) {
  if (block.kind==="paragraph")
    return doc.getTextRange(0,index,0,doc.getParagraphLength(0,index))===block.text;
  if (block.kind!=="table" || !block.rows?.length) return false;
  const {rowCount,colCount,cellCount}=JSON.parse(doc.getTableDimensions(0,index,0));
  if (rowCount!==block.rows.length || cellCount!==rowCount*colCount) return false;
  return block.rows.every((row,r)=>row.length===colCount && row.every((text,c)=>{
    const cell=r*colCount+c;
    const info=JSON.parse(doc.getCellInfo(0,index,0,cell));
    if (info.row!==r || info.col!==c || info.rowSpan!==1 || info.colSpan!==1 ||
        doc.getCellParagraphCount(0,index,0,cell)!==1) return false;
    const length=doc.getCellParagraphLength(0,index,0,cell,0);
    return doc.getTextInCell(0,index,0,cell,0,0,length)===text;
  }));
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
    if (doc.getSectionCount()!==1 || doc.getParagraphCount(0)!==blocks.length ||
        !blocks.every((b,i)=>sameBlock(doc,b,i))) return {error:"integrity"};
    const svg=doc.renderPageSvg(0);
    if (!svg.includes("<text")) return {error:"layout"};
    // Tables do not expose line counts in the SDK. Ensure no cell contents
    // disappeared when rendering the one page, including text after a table.
    if (blocks.some(b=>b.kind==="table")) {
      const page=new DOMParser().parseFromString(svg,"image/svg+xml");
      const visible=Array.from(page.querySelectorAll("text"),node=>node.textContent).join("");
      const expected=blocks.map(b=>b.kind==="table" ? b.rows.flat().join("") : b.text).join("");
      if (page.querySelector("parsererror") || visible.replace(/\s/g,"")!==expected.replace(/\s/g,""))
        return {error:"integrity"};
    }
  } catch {
    return {error:"integrity"};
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
