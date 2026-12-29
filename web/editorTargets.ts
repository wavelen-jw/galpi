import type {Binding, Capabilities, OneditHostClient, ReadSelection, Snapshot, State,
  TargetEntry, TargetWindow} from "onedit-ai-host-sdk";
import {same, type SelectionStatus} from "./selectionStatus";
import {hash, requireSame} from "./editorBinding";

export type Pin = { automatic?:boolean; selection?:SelectionStatus; memoBatch?:Entry[]; memo?:string; place?:string; snapshot: Snapshot; read: ReadSelection; mode: "ask" | "edit" };
type Position = {kind: TargetWindow["kind"]; ordinal: number; ref: string};
export type WorkingEdit = {turn:string; target:Position};
type Paragraphs = {start:number; more:boolean; entries:{
  page:number|null; cell:TargetEntry["cell"]; text:string|null; bold:boolean;
}[]};
export type WorkingCopy = {mode:"working"; binding:Binding; sessionId:string; transfer:true;
  body:Paragraphs; cell:Paragraphs};
export type Candidate = {kind:"body"|"cell";ordinal:number;offset:number;text:string};
export const findPageSize=32;
export type Port = {
  kind: "body" | "cell";
  start: number;
  binding: Binding;
  more: boolean;
  entries: TargetEntry[];
};

declare const __ONEDIT_MEMOS__:boolean;
export function memoOptions(author?:string){
  return __ONEDIT_MEMOS__?{memos:true,...(author && author.length<=64?{memoAuthor:author}:{})}:{};
}
export function supportsMemos(caps?:Capabilities){
  return __ONEDIT_MEMOS__ && !!caps && ["memo-v1","memo-range-edit-v1"].every(n=>caps.notes.includes(n))
    && ["selectMemo","listMemos","captureSelection","previewEdits"].every(n=>caps.methods.some(m=>m===n));
}

type Entry={id:string;fieldId:number;section:number;paragraph:number;author:string|null;created?:string|null;quote:string|null;text:string;cell:boolean};
export type MemoPage={binding:Binding;entries:Entry[];more:boolean};
export type MemoChoice={entry:Entry;binding:Binding;batch?:Entry[]};
export function memoPayload({fieldId,section,paragraph,cell,quote,text}:Entry){
  return {fieldId,section,paragraph,cell,quote,text};
}
export class MemoBatch {
  readonly proposals:string[];
  readonly done=new Set<number>();
  readonly excluded=new Set<number>();
  active?:number;
  constructor(readonly turn:string,public binding:Binding,readonly entries:Entry[],answer:string){
    const lines=answer.split("\n").map(v=>v.trim()).filter(Boolean);
    const matches=lines.map(v=>v.match(/^(\d+)[.)]\s+(.+)$/u));
    this.proposals=matches.length===entries.length&&matches.every((m,i)=>m&&Number(m[1])===i+1)?
      matches.map(m=>m![2].trim()):[];
  }
  async fresh(client:OneditHostClient,i:number){
    const expected=JSON.stringify(memoPayload(this.entries[i]));
    const page=await readMemos(client,0,this.binding);
    let found=page.entries;
    let more=page.more;
    while(more && found.length<4096){
      const next=await readMemos(client,found.length,this.binding);
      if(!next.entries.length)throw Error("STALE_DOCUMENT");
      found=found.concat(next.entries);more=next.more;
    }
    const match=found.filter(e=>JSON.stringify(memoPayload(e))===expected);
    if(more||match.length!==1||this.done.has(i)||this.excluded.has(i))throw Error("메모나 원문이 바뀌었습니다. 다시 선택해 주세요.");
    return {entry:match[0],binding:this.binding};
  }
  applied(turn:string,binding:Binding){
    if(this.turn!==turn||this.active===undefined)return;
    this.done.add(this.active);
    this.active=undefined;
    this.binding=binding;
  }
}
// The default public SDK types predate these two optional methods.
export type MemoClient={
  request(method:"editMemo",data:{action:"create",selectionRevision:number,text:string},opt:{binding:Binding}):Promise<unknown>;
  request(method:"listMemos",data:{start:number},opt:{binding:Binding}):Promise<MemoPage>;
  request(method:"selectMemo",data:{id:string},opt:{binding:Binding}):Promise<{state:State}>;
};
export async function selectMemo(client:OneditHostClient,choice:MemoChoice){
  const {entry,binding}=choice;
  if(!entry.quote||!same((await client.request("getState",{})).binding,binding))throw Error("STALE_DOCUMENT");
  const {state}=await (client as unknown as MemoClient).request("selectMemo",{id:entry.id},{binding});
  if(!same(state.binding,binding)||!state.hasSelection)throw Error("STALE_DOCUMENT");
  return state.selectionRevision;
}


export async function readMemos(client:OneditHostClient,start:number,bound?:Binding) {
  const binding=bound??(await client.request("getState",{})).binding;
  const result=await (client as unknown as MemoClient).request("listMemos",{start},{binding});
  requireSame(result.binding,binding);
  return result;
}

function checkPin(snap: Snapshot) {
  if (snap.expiresAt <= Date.now()) throw Error("PREVIEW_EXPIRED");
}
export async function readSnapshot(client:OneditHostClient, snapshot: Snapshot) {
  checkPin(snapshot);
  const read = await client.request(
    "readSelection",
    {
      snapshotId: snapshot.snapshotId,
      context: { before: 120, after: 120 },
    },
    { binding: snapshot.binding },
  );
  if ((read.context && read.context.readOnly !== true) ||
      (await hash(new TextEncoder().encode(read.text).buffer)) !== snapshot.sourceSha256)
    throw Error("SOURCE_MISMATCH");
  return read;
}

// Only the most recent native window owns usable handles. No caching across
// calls, no SDK target IDs or grant objects in the model-facing paragraphs.
export class TargetReader {
  constructor(
    private readonly client:OneditHostClient,
    private readonly caps:Capabilities|undefined,
    private readonly authorize:(body:object)=>Promise<unknown>,
  ) {}

  async list(binding:Binding,query:TargetWindow,exactText?:string) {
    if (!this.caps?.methods.includes("listTargets") || !this.caps.methods.includes("pinTarget"))
      throw Error("문단 조회가 지원되지 않습니다. 편집기에서 선택하세요.");
    if(query.kind==="cell"&&this.caps.notes.includes("cell-info-v1"))query={...query,includeCellInfo:true};
    // The host authorizes the same window without receiving the quoted text.
    const grant = exactText === undefined ? query : {...query, exactTextOnly:true};
    const params = exactText === undefined ? query : {...query, exactText};
    await this.authorize({ method: "listTargets", query:grant, binding });
    const list = await this.client.request("listTargets", params, { binding });
    requireSame(binding, list.binding);
    if (exactText !== undefined) {
      // Exact results are sparse. The runtime rejects duplicates, even in other cells.
      if(list.entries.length>1 || list.entries.some(t=>!t.supported || t.text!==exactText ||
         t.ordinal<query.start || t.ordinal>=query.start+query.count)) throw Error("SOURCE_MISMATCH");
    } else if (list.entries.some((entry,i)=>entry.ordinal!==query.start+i)) throw Error("STALE_DOCUMENT");
    return { ...list, kind:query.kind, start:query.start };
  }

  async page(binding:Binding, query:TargetWindow) {
    const {start}=query;
    // Present a usable page even when most cells in an SDK window are empty.
    const window = await this.list(binding,query);
    while(window.more && window.entries.length<findPageSize){
      const next=await this.list(binding,{...query,start:start+window.entries.length,
        count:Math.min(8,findPageSize-window.entries.length)});
      if(!next.entries.length&&next.more)throw Error("STALE_DOCUMENT");
      window.entries.push(...next.entries);
      window.more=next.more;
    }
    return window;
  }

  async exact(scope:{binding:Binding;body:number;cell:number}, original:string, requestedKind?:TargetWindow["kind"]) {
    const {binding}=scope;
    // Preserve the same per-lane limit and user-selected starts as workingContext.
    for(const kind of ["body","cell"] as const) {
      if (requestedKind && kind!==requestedKind) continue;
      const stop=Math.min(100001,scope[kind]+64);
      for(let start=scope[kind];start<stop;start+=8) {
        const page=await this.list(binding,{kind,start,count:Math.min(8,stop-start)},original);
        const hit=page.entries[0];
        if(hit?.supported)return {page, targetId:hit.id};
        if(!page.more)break;
      }
    }
    throw Error("editor_unknown_target");
  }

  async paragraphs(binding:Binding,body:number,cell:number) {
    // Native windows are at most 8 entries. Never send handles to the model or retain them in chat.
    const lane=async (kind:TargetWindow["kind"],start:number):Promise<Paragraphs>=>{
      const entries:Paragraphs["entries"]=[];
      let more=true;
      while (more && entries.length<64 && start+entries.length<=100000) {
        const w=await this.list(binding,{kind,start:start+entries.length,count:Math.min(8,100001-start-entries.length)});
        if (!w.entries.length && w.more) throw Error("STALE_DOCUMENT");
        entries.push(...w.entries.map(t=>({page:t.page,cell:t.cell,text:t.supported?t.text:null,
                                            bold:t.supported&&t.format.bold})));
        more=w.more;
      }
      return {start,entries,more};
    };
    return {body:await lane("body",body),cell:await lane("cell",cell)};
  }
}

export function literalMatches(doc:WorkingCopy,before:string) {
  if(!before)throw Error("SOURCE_MISMATCH");
  const matches:Candidate[]=[];
  let partial=false;
  for (const kind of ["body","cell"] as const) {
    partial ||= doc[kind].more;
    for (const [index,{text}] of doc[kind].entries.entries()) {
      if (text===null) { partial=true; continue; }
      for (let i=text.indexOf(before); i>=0; i=text.indexOf(before,i+before.length)) {
        if (/[0-9.,]$/.test(text.slice(0,i)) || /^\d/.test(text.slice(i+before.length))) continue;
        if (matches.length>=64) { partial=true; break; }
        matches.push({kind,ordinal:index+1,offset:i,text});
      }
    }
  }
  return {matches,partial};
}
