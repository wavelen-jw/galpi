import type {Binding} from "onedit-ai-host-sdk";
import {DraftError, type DraftAck, type DraftWrite} from "./checkpoint";
import {fetchDraft} from "./draftRetry";
import {checkResponse, exportHeader, type HostAccess} from "./editorHost";
import type {DraftLocation} from "./editorReview";

export async function startCheckpoint(auth:HostAccess, sessionId:string, binding:Binding, active:()=>boolean) {
  const response=await fetchDraft(auth.apiRoot+"/onedit/checkpoint-start",{
    method:"POST", cache:"no-store", redirect:"error",
    headers:{...auth.headers,"Content-Type":"application/json"},
    body:JSON.stringify({sessionId,binding}),
  },active);
  const head:{slot:string;version:string|null}=await (await checkResponse(response)).json();
  return head;
}

export async function putCheckpoint(
  auth:HostAccess, sessionId:string, draft:DraftWrite, context:DraftLocation|undefined,
  unchanged:boolean, signal:AbortSignal, active:()=>boolean,
):Promise<DraftAck> {
  const {bytes,...claims}=draft;
  const response=await fetchDraft(auth.apiRoot+"/onedit/checkpoint",{
    method:"POST", body:bytes, cache:"no-store", redirect:"error", signal,
    headers:{...auth.headers, "Content-Type":"application/octet-stream",
      "X-Onedit-Export":exportHeader({sessionId,...claims,context,...(unchanged?{unchanged:true}:{})})},
  },active);
  if (response.status===409) {
    const detail=(await response.json().catch(()=>null))?.detail;
    if (detail==="editor_changed") throw new DraftError("REVISION_REJECTED");
    if (detail==="editor_draft_conflict" || detail==="editor_live_conflict")
      throw new DraftError("DRAFT_CONFLICT",{cause:detail});
  }
  const ack:DraftAck=await (await checkResponse(response)).json();
  if (ack?.unchanged && !unchanged) throw new DraftError("DRAFT_ACK_MISMATCH");
  return ack;
}
