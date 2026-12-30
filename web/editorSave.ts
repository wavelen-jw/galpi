import type {Binding, Export, OneditHostClient, State} from "onedit-ai-host-sdk";
import {errorCode, exportState} from "./checkpoint";
import {same} from "./selectionStatus";
import {hash, requireSame} from "./editorBinding";
import {exportHeader, type HostAccess} from "./editorHost";
import type {DeskItem, DraftLocation} from "./editorReview";

export type Saved = { hostVersion: string; sha256: string; proof: string; name: string; version: number };
export type ExportRef = Pick<Export, "exportId" | "binding" | "sha256" | "exportRevision">;

export async function exportBoundDocument(
  client:OneditHostClient, previous:Binding, purpose:"snapshot"|"download",
  sync:()=>Promise<State>, release:(x:ExportRef)=>Promise<void>, preview=false,
):Promise<Export> {
  const prepare = async (from:Binding) => {
    const state=await exportState(from,sync);
    if(state.composition)throw Error("COMPOSITION_IN_PROGRESS");
    return state.binding;
  };
  const request = (binding:Binding) => client.request("exportDocument", {format:"hwpx",
    ...(preview ? {thumbnail:"first-page-top" as const} : {})}, {binding});
  let binding=await prepare(previous);
  let result:Export;
  try {
    result=await request(binding);
  } catch (error) {
    // No bytes were returned. Only a download can follow a newer local edit
    // once. A save or approval must stay pinned to the original snapshot.
    if (purpose!=="download" || errorCode(error)!=="STALE_DOCUMENT") throw error;
    const next=await prepare(binding);
    if (next.mutationRevision<=binding.mutationRevision) throw error;
    binding=next;
    result=await request(binding);
  }
  requireSame(binding, result.binding);
  if (
    result.exportRevision !== binding.mutationRevision ||
    (await hash(result.bytes)) !== result.sha256 ||
    result.bytes.byteLength !== result.byteLength
  ) {
    await release(result);
    throw Error("editor_export");
  }
  return result;
}

type EditionRequest = ExportRef & {
  sessionId:string; byteLength:number; fileName?:string; destination?:{workspace:string;shared:boolean};
  namedReceipt?:boolean; keepHistory?:boolean; context?:DraftLocation;
};
type Result =
  | {kind:"saved"; saved:Saved}
  | {kind:"unknown"}
  | {kind:"rejected"; detail:string; recovery?:DeskItem & {chat:string}};

// Never replay a formal save. An unknown outcome requires a save-state lookup
// for the same export, including when a gateway loses the server's receipt.
export async function submitEdition(auth:HostAccess, meta:EditionRequest, bytes:ArrayBuffer):Promise<Result> {
  const {sha256}=meta;
  let response: Response;
  try {
    response = await fetch(auth.apiRoot + "/onedit/save", {
      method: "POST",
      body: bytes,
      cache: "no-store",
      redirect: "error",
      headers: {
        ...auth.headers,
        "Content-Type": "application/octet-stream",
        "X-Onedit-Export": exportHeader(meta),
      },
    });
  } catch {
    return {kind:"unknown"};
  }
  if (!response.ok) {
    // Only these app errors confirm rejection before commit. A gateway can
    // return even a 4xx after persistence, so keep the ticket and look it up.
    const problem=await response.json().catch(() => null);
    const detail=problem?.detail;
    const rejected =
      ([409,422].includes(response.status)&&detail==="editor_destination") ||
      (response.status === 409 && (detail === "editor_private_recovery" || detail === "editor_live_conflict" || detail === "editor_save_conflict" || detail === "editor_draft_conflict" || detail === "editor_changed" || detail === "editor_name_exists")) ||
      (response.status === 413 && detail === "editor_size") ||
      (response.status === 422 && (detail === "editor_export" || detail === "editor_filename")) ||
      (response.status === 503 && detail === "editor_index_failed");
    if (!rejected) return {kind:"unknown"};
    return {kind:"rejected",detail,recovery:problem.recovery};
  }
  const saved: Saved | undefined = await response.json().catch(() => undefined);
  if (response.status !== 200 || saved?.sha256 !== sha256 || !saved.hostVersion || !saved.proof)
    return {kind:"unknown"};
  return {kind:"saved",saved};
}

export async function acknowledgeEdition(
  client:OneditHostClient, {exportId,binding,sha256,exportRevision}:ExportRef,
  saved:Saved, live:Binding, canName:boolean, sync:()=>Promise<State>, advancedReceipt:()=>Promise<Saved>,
) {
  const named=canName && same(live,binding);
  if (canName && !named) {
    // Confirm the saved revision only. Never apply an old title to a
    // later edit or reuse a proof that includes a different set of fields.
    const verified=await advancedReceipt();
    if(verified.hostVersion!==saved.hostVersion || verified.sha256!==sha256 ||
      verified.name!==saved.name || verified.version!==saved.version)throw Error("editor_export");
    saved=verified;
  }
  try {
    const ack = await client.request(
      "acknowledgeSave",
      { exportId, sha256, hostVersion: saved.hostVersion, proof: saved.proof,
        ...(named?{fileName:saved.name}:{}) },
      { binding: live },
    );
    if (ack.savedRevision !== exportRevision) throw Error("STALE_DOCUMENT");
  } catch (err) {
    if ((err as { code?: string }).code !== "TIMEOUT") throw err;
    // The iframe may have confirmed the save before its response was lost.
  }
  const after = await sync();
  if (
    after.binding.hostVersion !== saved.hostVersion ||
    after.binding.documentInstanceId !== binding.documentInstanceId ||
    after.binding.mutationRevision < exportRevision
  )
    throw Error("STALE_DOCUMENT");
  return {after,saved};
}

// Optional after the receipt. Neither a failed upload nor a stale export may affect saving.
export function cacheSavedPreview(auth:HostAccess, file:Export, saved:Saved) {
  const image=(file as Export & {thumbnail?:{mime:string;width:number;height:number;base64:string}}).thumbnail;
  if(saved.sha256!==file.sha256||image?.mime!=="image/png"||image.width!==480||
      !(image.height>0&&image.height<=240)||!image.base64||image.base64.length>349528)return;
  void fetch(auth.apiRoot+"/account/library/saved-preview",{
    method:"POST",cache:"no-store",redirect:"error",keepalive:image.base64.length<60000,
    headers:{...auth.headers,"Content-Type":"application/json"},
    body:JSON.stringify({id:saved.hostVersion,sha256:saved.sha256,image:image.base64}),
  }).catch(()=>{ /* The card can still use the server renderer. */ });
}
