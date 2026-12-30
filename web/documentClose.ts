import type {Editor} from "./onedit";

// The browser cannot await a checkpoint on unload. Warn for composition and
// in-flight operations even if the last saved edition matched the working copy.
export function needsUnloadWarning(e:Editor) {
  return !!((e.unsaved && !e.unchanged) || e.working || e.operation || e.pendingSave || e.state?.composition);
}

export function closeCondition(e:Editor|null, starting:boolean) {
  if(starting || e?.working)return "busy";
  if(e?.operation || e?.pendingSave)return "unknown";
  if(!e?.unsaved)return "ready";
  return e.canBackUp ? "checkpoint" : "discard";
}

// Undo may still be waiting for an automatic checkpoint. Compare again after
// flush and require a fresh review if the document changed during the wait.
export async function confirmDraftClose(e:Editor, issue:(message:string)=>void, confirm:(message:string)=>boolean) {
  const matched=e.unchanged;
  e.closingDraft=true;
  try {
    await e.run(()=>e.flushDraft());
  } finally {
    e.closingDraft=false;
  }
  if(matched && !e.unchanged){
    issue("문서 상태가 바뀌었습니다. 변경 내용을 확인한 뒤 다시 닫으세요.");
    return false;
  }
  return e.unchanged || confirm("변경 내용을 계정 임시본으로 남기고 닫을까요? 정식 저장은 문서에서 저장을 눌러 주세요.");
}
