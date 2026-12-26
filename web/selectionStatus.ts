import type {Binding, Capabilities, Input, OneditHostClient, Snapshot, State} from "onedit-ai-host-sdk";
import type {Pin} from "./onedit";

// The optional extension is not present in old SDK declarations.
export type SelectionStatus = {canAsk:boolean; canEdit:boolean; askReason:string; editReason:string};
type Checked = Pick<State,"binding"|"selectionRevision"> & {selectionStatus:SelectionStatus};
type Mode = "ask"|"edit";
const reasons:Record<string,string> = {
  NO_SELECTION:"본문이나 셀에서 글을 먼저 선택하세요.",
  MIXED_FORMAT:"서식이 섞여 있습니다. 수정하려면 같은 서식의 글만 선택하세요.",
  MULTIPLE_PARAGRAPHS:"한 문단 안에서 범위를 좁혀 주세요.",
  MULTIPLE_CELLS:"한 셀 안에서 범위를 좁혀 주세요.",
  READ_ONLY:"읽기 전용 문서입니다.",
  PERMISSION_DENIED:"선택한 글을 사용할 권한이 없습니다.",
  COMPOSING:"한글 입력을 마친 뒤 다시 선택하세요.",
  SYNC_REQUIRED:"동기화가 끝난 뒤 다시 선택하세요.",
  BUSY:"현재 작업이 끝나면 다시 선택하세요.",
  LIMIT:"선택한 글이 너무 깁니다. 범위를 줄여 주세요.",
  UNSUPPORTED:"본문이나 셀 안의 글만 다시 선택하세요.",
};
export function restriction(status?:SelectionStatus) {
  if (!status || status.canAsk && status.canEdit) return "";
  const reason = status.canAsk ? status.editReason : status.askReason;
  return (status.canAsk ? "질문만 가능 · " : status.canEdit ? "수정만 가능 · " : "") +
    (reasons[reason] || reasons.UNSUPPORTED);
}
export function same(a: Binding, b: Binding) {
  return a.documentInstanceId === b.documentInstanceId && a.documentId === b.documentId &&
    a.workingCopyId === b.workingCopyId && a.hostVersion === b.hostVersion &&
    a.mutationRevision === b.mutationRevision;
}
function available(s:SelectionStatus, mode:Mode){
  return mode==="ask" ? s.canAsk : s.canEdit;
}
const latestEvents = new Set(["document-changed","selection-changed","operation-progress","saved","resync-required"]);

// No selected text crosses the iframe boundary until an explicit user action.
export function watchSelection(client:OneditHostClient,caps:Capabilities,redraw:()=>void) {
  if (!__ONEDIT_210__ || !caps.notes.includes("selection-status-v1") ||
      !["getState","captureSelection","readSelection","releaseSnapshot"].every(n=>caps.methods.some(m=>m===n)))
    return;
  let current:Checked|undefined;
  let epoch=0, closed=false, failed=false;
  let timer:ReturnType<typeof setTimeout>|undefined;
  async function query(ticket:number){
    try {
      const result = await client.request("getState",{selectionStatus:true} as Input["getState"]) as State & Partial<Checked>;
      if (ticket!==epoch) return;
      const {binding,selectionRevision,selectionStatus}=result;
      if (!selectionStatus) throw Error("selection_status_unavailable");
      current={binding,selectionRevision,selectionStatus};
    } catch {
      if (ticket!==epoch) return;
      failed=true;
    }
    redraw();
  }
  function close(){
    closed=true;
    ++epoch;
    clearTimeout(timer);
    current=undefined;
    unsubscribe();
  }
  const unsubscribe=client.subscribe(event=>{
    if (closed) return;
    if (event.event==="session-closed") {close();redraw();return;}
    if (!latestEvents.has(event.event)) return;
    const ticket=++epoch;
    clearTimeout(timer);
    const previous=current;
    current=undefined;
    failed=false;
    // In a busy shared room, edits with no local selection need no SDK round-trip.
    if (event.state && !event.state.hasSelection && event.event!=="resync-required") {
      current={binding:event.state.binding,selectionRevision:event.state.selectionRevision,
        selectionStatus:{canAsk:false,canEdit:false,askReason:"NO_SELECTION",editReason:"NO_SELECTION"}};
      if(previous?.selectionStatus.askReason!=="NO_SELECTION")redraw();
      return;
    }
    if(previous)redraw();
    timer=setTimeout(()=>void query(ticket),45);
  });
  void query(epoch);

  async function capture(mode:Mode, expected?:Snapshot){
    const checked=current;
    if (!checked || closed) throw Error("STALE_DOCUMENT");
    const {selectionRevision,binding,selectionStatus}=checked;
    if (expected && (expected.selectionRevision!==selectionRevision || !same(binding,expected.binding)))
      throw Error("STALE_DOCUMENT");
    if (!available(selectionStatus,mode)) throw Error(restriction(selectionStatus));
    const params={selectionRevision,...(mode==="ask"?{purpose:"question" as const}:{})};
    const snap=await client.request("captureSelection",params as Input["captureSelection"],{binding});
    if (current!==checked || !same(snap.binding,binding) || snap.selectionRevision!==selectionRevision ||
        expected && (snap.sourceSha256!==expected.sourceSha256 || snap.start!==expected.start || snap.end!==expected.end)) {
      await release(snap);
      throw Error("STALE_DOCUMENT");
    }
    return snap;
  }
  async function release(snap:Snapshot){
    await client.request("releaseSnapshot",{snapshotId:snap.snapshotId},{binding:snap.binding}).catch(()=>{});
  }
  return {
    close,
    get status(){return current?.selectionStatus;},
    get hint(){return current ? restriction(current.selectionStatus) :
      failed ? "선택을 확인하지 못했습니다. 다시 선택하세요." : "선택한 글 확인 중…";},
    get disabled(){return !current || (!current.selectionStatus.canAsk && !current.selectionStatus.canEdit);},
    matches(s:Pick<State,"binding"|"selectionRevision">){
      return !!current && current.selectionRevision===s.selectionRevision && same(current.binding,s.binding);
    },
    capture,
    // A question handle cannot authorize editing. Switch only if the original range is still selected.
    async switchMode(pin:Pin, mode:Mode, context:number, active:()=>boolean){
      const checked=current;
      const snapshot=await capture(mode,pin.snapshot);
      try {
        const read=await client.request("readSelection",{
          snapshotId:snapshot.snapshotId,context:{before:context,after:context},
        },{binding:snapshot.binding});
        if(!active() || checked!==current || read.text!==pin.read.text ||
           read.context && read.context.readOnly!==true)throw Error("STALE_DOCUMENT");
        const old=pin.snapshot;
        Object.assign(pin,{mode,snapshot,read,selection:checked?.selectionStatus});
        await release(old);
      } catch(error) {
        await release(snapshot);
        throw error;
      }
    },
  };
}
export type SelectionGate=NonNullable<ReturnType<typeof watchSelection>>;
