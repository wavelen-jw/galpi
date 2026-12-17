import type { Binding, OneditHostClient } from "onedit-ai-host-sdk";

// Optional wire-2 extension. The pinned SDK validates both directions at runtime.
// Keep the base client buildable with releases that predate form-fill-v1.
export type FormScope = { section: number; firstBlock: number; lastBlock: number }[];
export type FormContext = { mode: "form"; binding: Binding; sessionId: string; scanId: string; transfer: true };
export type FormValue = { ref: string; value: string; to?:string };
export type FormItem = FormValue & {
  place: string; before: string; calculation?: string; context: string[];
  evidence: { ref: string; title: string; location?: string }[];
};
type FormEdit = {
  targetId: string; op: "fillEmptyCell" | "replaceText"; sourceSha256: string;
  formatDigest: string; replacement: string;
};
type FormRequest = { scanId: string; edits: FormEdit[]; layoutReview?:true; showPreview?:true };
type Box = {page:number;lastPage:number;x:number;y:number;width:number;height:number};
type Change = {before:Box;after:Box};
export type TableChange = Change & {targetId:string;cell:Change};
type Note = { place: string; reason: string; ref?:string; category?:string };
export function retained(items:Note[]) {
  const unchanged=items.filter(i=>i.category==="unchanged").length;
  const pending=items.length-unchanged;
  return {pending, summary:[pending && "보류 "+pending+"건",unchanged && "변경 없음 "+unchanged+"건"].filter(Boolean).join(" · ")};
}
type Draft = { items: FormItem[]; holds: Note[]; unsupported: Note[]; request: FormRequest | null; scanId?:string;
  choices:{ref:string;place:string;before:string}[] };
type Proposal = {
  scanId: string; binding: Binding; proposalId: string; previewDigest: string; expiresAt: number;
  changes: (Omit<FormEdit,"replacement"> & {before:string; after:string})[];
  layout: { beforePages:number; afterPages:number; status:"checked"|"warning"; warnings:string[]; tables?:TableChange[] };
};
type Window = { binding: Binding; scanId: string; nextCursor: string | null; expiresAt: number;
  blocks:{kind:string;editable?:boolean;reason?:string;text?:string|null}[]; blockCounts:{count:number}[] };
type Query = { kind:"form"; count:number } &
  ({scope:{sections:FormScope;cellRanges?:{first:number;last:number}[]}} | {scanId:string;cursor:string});
type Progress={complete?:boolean;nextQuery?:Query;plan?:Draft};
type Extension = {
  request(method:"listTargets", query:Query, options:{binding:Binding}):Promise<Window>;
  request(method:"previewFormEdits", query:FormRequest, options:{binding:Binding}):Promise<Proposal>;
};
type Host = <T>(method: string, body: object) => Promise<T>;
type Attempt = {
  kind:"form"; draft:Draft; turn:string; values:FormValue[]; scanId:string;
  invalidating?:Promise<void>;
};
export type FormCheck = Attempt & {proposal:Proposal; failure?:never};
export type BlockedForm = Attempt & {
  proposal?:never; failure:{message:string; targets:string[]; code:string; batch?:boolean; hint?:string};
};

const reasons:Record<string,string>={
  FIXED_SIZE:"고정된 공간에 작성값이 들어가지 않습니다.",
  PAGE_RESTRICTION:"문서에 설정된 쪽 제한을 지킬 수 없습니다.",
  GRID_CHANGED:"편집 후 표의 행·열 또는 병합 구조가 달라집니다.",
  OVERFLOW:"작성 후 내용이 표시 영역을 벗어납니다.",
  OVERLAP:"작성 후 문서의 일부가 다른 영역과 겹칩니다.",
  CONTENT_LOSS:"작성 후 기존 내용을 온전히 유지할 수 없습니다.",
  UNVERIFIED_LAYOUT:"작성 후의 조판을 안전하게 확인하지 못했습니다.",
};
function rejection(code:string, issue:unknown, edits:FormEdit[], picked:FormValue[]):BlockedForm["failure"] {
  // Only show editor-confirmed diagnostics, using the same destination order as the issued request.
  if(code==="UNSUPPORTED_SELECTION" && issue && typeof issue==="object"){
    const {scope,reason,targetIds,action}=issue as Record<string,unknown>;
    if((scope==="batch"||scope==="target") && typeof reason==="string" && Object.hasOwn(reasons,reason)
      && Array.isArray(targetIds) && targetIds.length && new Set(targetIds).size===targetIds.length
      && (scope==="batch"||targetIds.length===1) && edits.length===picked.length){
      const rows=targetIds.map(id=>picked[edits.findIndex(e=>e.targetId===id)]);
      if(rows.every(Boolean)){
        const hint=reason==="FIXED_SIZE" || reason==="PAGE_RESTRICTION"
          ? "공간이나 쪽수가 정해져 있다면 핵심 내용과 수치·단위를 유지하면서 더 짧게 작성해 보세요."
          : action==="review-replacement" ? "해당 위치에서 내용이 빠지지 않는지 확인하고 작성값이나 적용 범위를 검토하세요."
          : "원본의 표와 주변 배치를 확인하세요. 필요하면 해당 부분을 제외하고 편집기에서 직접 수정하세요.";
        return {code:reason, message:reasons[reason], targets:rows.map(r=>r.to??r.ref), batch:scope==="batch", hint};
      }
    }
  }
  const messages:Record<string,string>={
    CONTENT_LIMIT_EXCEEDED:"편집기가 한 번에 처리할 수 있는 범위를 넘었습니다.",
    UNSUPPORTED_SELECTION:"편집기가 서식이나 조판을 유지할 수 없어 미리보기를 중단했습니다.",
    MIXED_FORMAT_UNSUPPORTED:"한 문단에 서로 다른 글자 서식이 섞여 있습니다.",
  };
  // Earlier SDKs don't identify the cause or target. Never infer it from length or position.
  return {code,targets:[],message:messages[code]};
}

export function parseScope(input: string): FormScope {
  const list = input.split(",").map(s => {
    const match=/^([1-9]\d*)(?::([1-9]\d*)(?:-([1-9]\d*))?)?$/.exec(s.trim());
    if (!match) throw Error("구역 번호 또는 구역:시작-끝 형식으로 입력하세요.");
    const section=Number(match[1]), firstBlock=Number(match[2]||1);
    const lastBlock=Number(match[3]||match[2]||Number.MAX_SAFE_INTEGER);
    if (![section,firstBlock,lastBlock].every(Number.isSafeInteger) || firstBlock>lastBlock)
      throw Error("블록 범위를 확인하세요.");
    return {section,firstBlock,lastBlock};
  }).sort((a,b)=>a.section-b.section);
  if (new Set(list.map(s=>s.section)).size!==list.length) throw Error("각 구역은 한 번만 지정하세요.");
  return list;
}

async function collect(client:OneditHostClient, call:Host, binding:Binding, query:Query, granted=false) {
  const ext=client as unknown as Extension;
  for (;;) {
    if(!granted) await call("targets",{binding,method:"listTargets",query,...("scope" in query ? {grant:true}:{})});
    const window:Window=await ext.request("listTargets",query,{binding});
    const result=await call<Progress>("form-window",{binding,window});
    if (result.complete) return {window,plan:result.plan};
    // A new range was authorized by the host against this exact session and working copy.
    if (result.nextQuery) { query=result.nextQuery; granted=true; continue; }
    if (!window.nextCursor) throw Error("form_scan_invalid");
    granted=false;
    query={kind:"form",scanId:window.scanId,cursor:window.nextCursor,count:8};
  }
}

export async function scanForm(client:OneditHostClient, call:Host, binding:Binding, sections:FormScope,
                               cellRanges=false) {
  const scan=(scope:FormScope)=>collect(client,call,binding,{kind:"form",scope:{sections:scope},count:8});
  try {
    return (await scan(sections)).window.scanId;
  } catch (error) {
    if (!cellRanges || sections.length!==1 || (error as {code?:string}).code!=="CONTENT_LIMIT_EXCEEDED") throw error;
    const range={...sections[0]};
    // A table in a HWP occupies its own block after a control-only anchor.
    // Never silently skip a paragraph, another table or an unknown block.
    if(range.firstBlock!==range.lastBlock){
      const {window}=await scan([{...range,lastBlock:range.firstBlock}]);
      const anchor=window.blocks[0];
      if(window.blocks.length!==1 || anchor.kind!=="paragraph" || anchor.editable!==false ||
          anchor.reason!=="CONTROL" || anchor.text!==null ||
          Math.min(range.lastBlock,window.blockCounts[0].count)!==range.firstBlock+1) throw error;
      range.lastBlock=++range.firstBlock;
    }
    const scope={sections:[range],cellRanges:[{first:1,last:128}]};
    return (await collect(client,call,binding,{kind:"form",scope,count:8})).window.scanId;
  }
}

export async function formProposal(client:OneditHostClient,call:Host, binding:Binding, turn:string,
                                   values:FormValue[]|null, layoutReview=false, reviewLifecycle=false):Promise<FormCheck|BlockedForm> {
  const result=await call<Draft|{nextQuery:Query}>("form-plan",{binding,turn,values,...(layoutReview?{layoutReview:true}:{})});
  const draft="nextQuery" in result ? (await collect(client,call,binding,result.nextQuery,true)).plan : result;
  if (!draft) throw Error("form_scan_invalid");
  const picked=values??draft.items.map(({ref,value})=>({ref,value}));
  const scanId=draft.request?.scanId??draft.scanId;
  if (!scanId) throw Error("form_stale");
  const attempt:Attempt={kind:"form",draft,turn,values:picked,scanId};
  if (!draft.request)
    return {...attempt,failure:{message:"적용할 작성값이 없습니다.",code:"held",targets:[]}};
  // Only the lifecycle extension allows host approval or discard while the frame's
  // page comparison is open. This display flag doesn't change the authorized edits.
  if (reviewLifecycle && layoutReview && draft.request.layoutReview) draft.request.showPreview=true;
  try {
    const proposal=await (client as unknown as Extension).request("previewFormEdits",draft.request,{binding});
    return {...attempt,proposal};
  } catch (error) {
    const code=(error as {code?:string})?.code;
    if (code!=="UNSUPPORTED_SELECTION" && code!=="MIXED_FORMAT_UNSUPPORTED" && code!=="CONTENT_LIMIT_EXCEEDED") throw error;
    await call("form-cancel",{binding,scanId,turn,keepDraft:true});
    const issue=draft.request.layoutReview?(error as {formIssue?:unknown}).formIssue:null;
    return {...attempt,failure:rejection(code,issue,draft.request.edits,picked)};
  }
}
