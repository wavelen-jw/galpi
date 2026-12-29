import {traceId,measureOps,diagnostics} from "./operations";
import {watchSelection,same,type SelectionGate,type SelectionStatus} from "./selectionStatus";
export {same};
import {fetchDraft} from "./draftRetry";
import {answerView,documentBody} from "./citations";
import {documentTitle} from "./documentName";
import { explain, friendly } from "./editorErrors";
export { explain };
import type {
  Approval,
  Binding,
  Capabilities,
  Destination,
  Export,
  OneditHostClient,
  OpenMetadata,
  Prepared,
  Proposal,
  ReadSelection,
  Scope,
  Snapshot,
  State,
  TargetEntry,
  TargetWindow,
} from "onedit-ai-host-sdk";
import { DraftError, errorCode, exportState, releaseHandle, unboundPlaceholder, watchWorkingCopy, type DraftWrite } from "./checkpoint";
import type { Press } from "./pressRelease";
import { formProposal, retained, scanForm, type BlockedForm, type FormCheck, type FormContext, type FormScope, type FormValue } from "./forms";

import { editorMarkdown, REPORT_STYLE, onePageRequested, onePageReview, reportFit, reportProblem, reportSource, type Report } from "./publicReport";
declare const __ONEDIT_RELEASE__: string;
declare const __ONEDIT_HOST_OPEN__:boolean;
declare const __ONEDIT_FIT__: boolean;
// Keep editor entry points available to already open tabs across deployments.
import * as sdkModule from "onedit-ai-host-sdk";
import { literalMarkdown } from "./literalMarkdown";
import { alignTableRules } from "./tableMarkdown";
import * as documentMarkdown from "./documentMarkdown";
import {comparisonSpec,symbolComparison} from "./previewSymbols";
import * as pressModule from "./pressRelease";
type Session = {
  checkpoints?: boolean;
  release: string;
  sessionId: string;
  sessionProof: string;
  permissions: Scope[];
  editorOrigin: string;
  ticket: string;
};
type Plan = { destination: Destination; operationId: string; name: string };
export type DeskItem = {originalName?:string;documentId?:string;slot:string; version:string|null; name:string; touched:number; edition:number|null; turn:string|null; source:string|null; base:string|null};
export type StaleDraft=Pick<DeskItem,"slot"|"source"|"version"> & {expired:boolean};
export type DraftLocation={place:string;scope:string};
type Recovery=Pick<DeskItem,"version"|"slot"|"source"|"turn"|"touched"|"originalName"> & {
  edition?:number|null;
  location:{place:string|null;scope:string|null};
};
type OpenPlan = Plan & { reading?:boolean; versionBase?:boolean; sourceEdition?:number; recovered?:Recovery; file: OpenMetadata; expiresAt: number; template?:string; mapping?:{filled:string[];pending:string[];retained?:string[];mapped?:boolean;resized?:number} };
type Grant = { plugin?:string; operationId: string; reviewId: string; digest: string; expiresAt: number };
export type Link = { latest?:{id:string;name:string;version:number;final:boolean}; id: string; name: string; version: number; turn: string | null };
export type TemplateFile = { layoutMap?:import("./layoutProposal").LayoutMap; bindings?:Record<string,import("./layoutProposal").LayoutMap>; id:string; name:string; version:number; method:string; workspace:string; handle:string; layout?:Press["layout"] };
export type LiteralEdit = {before:string;after:string;turn:string};
type Candidate = {kind:"body"|"cell";ordinal:number;offset:number;text:string};
export type Source = { reading?:boolean; readonly?:boolean; change?:LiteralEdit; resume?:DeskItem; id: string; name: string; template?:TemplateFile; from?:{id:string;answer:string}; openDirect?:boolean };
export type Choice = { answer: string; refs?:import("./chatTypes").Ref[]; receipts?:import("./chatTypes").Turn["receipts"]; id: string; report?: Report; press?:Press; fileTitle?:string; openDirect?:boolean } | Source;
export type Pin = { automatic?:boolean; selection?:SelectionStatus; memoBatch?:Entry[]; memo?:string; place?:string; snapshot: Snapshot; read: ReadSelection; mode: "ask" | "edit" };
type Position = {kind: TargetWindow["kind"]; ordinal: number; ref: string};
export type WorkingEdit = {turn:string; target:Position};
type Paragraphs = {start:number; more:boolean; entries:{
  page:number|null; cell:TargetEntry["cell"]; text:string|null; bold:boolean;
}[]};
type WorkingCopy = {mode:"working"; binding:Binding; sessionId:string; transfer:true;
  body:Paragraphs; cell:Paragraphs};
export type WritingSpec = {key:string; sha256:string} | {reference:string};
export type ModelSelection =
  | {mode:"edit"|"ask";panel:string;snapshot:Snapshot;text:string;transfer:true;adjacent?:{before:string;after:string}}
  | { mode: "compose"; style?: typeof REPORT_STYLE; writing?: WritingSpec }
  | WorkingCopy
  | FormContext
  | { mode: "file"; binding: Binding; sessionId: string }
  | {
      mode: "ask" | "edit";
      binding: Binding;
      sessionId: string;
      snapshot: Snapshot;
      text: string;
      transfer: true;
      adjacent?: { before: string; after: string };
    };
type Check = { grant: Grant; binding: Binding } & (
  | { kind: "create"; plan: Plan; prepared: Prepared; turn: string; hasTitle: boolean; literalRules:number; quoteParagraphs:number; basic?:"table"|"rows"; report?:Report; press?:Press; fitUnavailable?:boolean; defaultAlignment?:boolean }
  | { kind: "open"; plan: OpenPlan; bytes: ArrayBuffer; turn?:string; location?:DraftLocation }
  | { kind: "edit"; turn?:string; proposal: Proposal; place?:string }
  | FormCheck
);
type Review = Check | (BlockedForm & {binding:Binding; grant?:never})
  | {kind:"pressDraft"; press:Press; turn:string; answer:string; binding:Binding; grant?:never; mergeRejected?:boolean}
  | {kind:"reportDraft"; report:Report; binding:Binding; grant?:never; focus?:string;
     previous?:Pick<Prepared,"candidateId"|"expiresAt">};
export const findPageSize=32;
export type Port = {
  kind: "body" | "cell";
  start: number;
  binding: Binding;
  more: boolean;
  entries: TargetEntry[];
};
export type Saved = { hostVersion: string; sha256: string; proof: string; name: string; version: number };
type UnknownOperation = { id: string; check: Check };
type ExportRef = Pick<Export, "exportId" | "binding" | "sha256" | "exportRevision">;
export async function checkResponse(r: Response) {
  if (!r.ok) {
    if (r.status===401) throw Error("login_required");
    const data = await r.json().catch(() => ({}));
    throw Error(typeof data.detail === "string" ? data.detail : "온편집 연결을 확인하세요.");
  }
  return r;
}
// The editor session stays bound to the document's storage route even when
// another model answers a question about the same working copy.
export type HostAccess = { memoAuthor?:string; apiRoot: string; headers: Record<string, string> };
export async function hostApi<T>({ apiRoot, headers }: HostAccess, method: string, p: unknown, signal?: AbortSignal): Promise<T> {
  const body=JSON.stringify(p);
  return (
    await checkResponse(
      await fetch(apiRoot + "/onedit/" + method, {
        method: "POST",
        signal,
        headers: { ...headers, "Content-Type": "application/json" },
        body,
        keepalive: method==="studio-checkpoint" && new TextEncoder().encode(body).length<=60_000,
        cache: "no-store",
        redirect: "error",
      }),
    )
  ).json();
}
async function hash(data: ArrayBuffer) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}
function requireSame(a: Binding, b: Binding) {
  if (!same(a, b)) throw Error("STALE_DOCUMENT");
}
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
type MemoClient={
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
export class Editor {
  selection?:SelectionGate;
  client!: OneditHostClient;
  state?: State;
  caps?: Capabilities;
  review?: Review;
  batch?:MemoBatch;
  pin?: Pin;
  staleMode?: Pin["mode"];
  cancelled?: {turn:string;pin:Pin;replacement:string;place?:string};
  lastEdit?: {turn:string;label:"적용됨"|"실행 취소됨"|"다시 적용됨";binding:Binding};
  private forgetCancelled(){
    const snapshot=this.cancelled?.pin.snapshot;
    this.cancelled=undefined;
    if(snapshot)void this.client.request("releaseSnapshot",{snapshotId:snapshot.snapshotId},{binding:snapshot.binding}).catch(()=>{});
  }
  window?: Port;
  operation?: UnknownOperation;
  pendingSave?: ExportRef;
  recoveryRequired = false;
  private unusedExport?: ExportRef;
  private writer?: Awaited<ReturnType<typeof watchWorkingCopy>>;
  private written?: Binding;
  private draftConfirmedAt = "";
  private paused = false;
  needsSave = false;
  staleDraft?:StaleDraft;
  saving?:string;
  private backup?:{item:DeskItem;binding:Binding};
  get privateRecovery(){
    return this.backup && this.state && !this.state.composition && same(this.backup.binding,this.state.binding)
      ? this.backup.item : undefined;
  }
  edited = false;
  draftIssue = "";
  private emptyAt?: Binding;
  get canRestartOpen() {
    return !!this.state && unboundPlaceholder(this.state.binding) && !this.state.composition &&
      !this.name && !this.source && !this.unsaved && !this.review && !this.pin &&
      !this.working && !this.closed && !this.operation && !this.pendingSave && !this.recoveryRequired;
  }
  get untouched() { return !!(this.emptyAt && this.state && !this.state.composition && same(this.emptyAt,this.state.binding)); }
  get unsaved() { return this.needsSave || (!!this.state?.dirty && !this.untouched); }
  // Only after the checkpoint server verified the exact formal file and
  // retired any older draft. Keep raw SDK dirty for operation/exit guards.
  private identicalAt?:Binding;
  private comparedAt?:Binding;
  private get canCompareSaved(){
    return __ONEDIT_210__ && this.caps?.notes.includes("saved-match-v1") &&
      this.caps.methods.includes("releaseExport");
  }
  private get canName(){
    return __ONEDIT_210__ && this.caps?.notes.includes("document-name-v1");
  }
  private async compareSaved({binding,sha256,exportId}:Pick<Export,"binding"|"sha256"|"exportId">) {
    if (!navigator.onLine || !this.versionBase || this.needsSave || this.pendingSave || this.source!==binding.hostVersion ||
        this.sourceHash!==sha256 || this.closed || this.paused) return;
    this.comparedAt=binding;
    try {
      const compared:State & {matchesSaved?:boolean}=await this.client.request("getState",{
        compareSaved:{binding,exportId,sha256,hostVersion:binding.hostVersion},
      });
      if(!compared.matchesSaved || !same(compared.binding,binding)) this.clearSavedMatch(binding);
    } catch {
      // Comparison is optional, unlike draft protection. Still try the checkpoint.
      this.clearSavedMatch(binding);
    }
  }
  clearSavedMatch(binding=this.comparedAt){
    if(!binding || !this.comparedAt || !same(binding,this.comparedAt))return;
    this.comparedAt=this.identicalAt=undefined;
    if(!this.closed)void this.client.request("getState",{compareSaved:{binding,clear:true}}).catch(()=>{});
    this.changed();
  }
  get unchanged(){
    return !!(this.connected && this.identicalAt && this.state && !this.state.composition && !this.draftIssue &&
      !this.needsSave && !this.pendingSave && this.source===this.state.binding.hostVersion &&
      same(this.state.binding,this.identicalAt));
  }
  get draftLabel() {
    if(this.unchanged)return "";
    if (this.draftIssue) return this.draftIssue;
    if (this.state && this.written && same(this.state.binding,this.written) && this.unsaved)
      return this.needsSave && !this.edited ? "편집기의 ‘변경 없음’은 복원 이후 기준입니다." : "임시 저장됨";
    return this.writer && this.unsaved ? "임시 저장 대기 중" : "";
  }
  get canBackUp() { return !!this.writer && !this.writer.stopped; }
  // Search can be explicitly unrestricted while the document still belongs in a folder.
  draftLocation?:DraftLocation;
  private draftSlot?:string;
  private recordedScope?:string;
  private locationUpdate=Promise.resolve();
  changeDraftScope(scope:string) {
    if (!this.draftLocation) return;
    this.draftLocation={...this.draftLocation,scope};
    const writer=this.writer;
    if (!writer || writer.stopped || this.closed) return;
    this.locationUpdate=this.locationUpdate.then(async()=>{
      const ifMatch=writer.version, previous=this.recordedScope, binding=this.state?.binding;
      if (!ifMatch || previous===undefined || previous===scope || !binding ||
          writer!==this.writer || this.closed || this.draftLocation?.scope!==scope) return;
      try {
        const updated=await this.call<{version:string;scope:string}>("checkpoint-place",
          {slot:this.draftSlot,ifMatch,previous,scope,binding});
        if (updated.version!==ifMatch || updated.scope!==scope) throw Error("editor_draft_conflict");
        if (!this.closed && writer===this.writer && writer.version===ifMatch)this.recordedScope=scope;
      } catch {
        if (!this.closed && writer===this.writer && writer.version===ifMatch) {
          this.draftIssue="임시본 검색 범위를 저장하지 못했습니다. 복원할 때 범위를 확인하세요.";
          this.changed();
        }
      }
    });
  }
  private async putDraft(draft:DraftWrite,signal:AbortSignal) {
    const {bytes, ...claims}=draft;
    const context=this.draftLocation;
    const unchanged=this.versionBase && !this.needsSave && !!this.source &&
      draft.binding.hostVersion===this.source && draft.sha256===this.sourceHash;
    const response=await fetchDraft(this.auth.apiRoot+"/onedit/checkpoint",{
      method:"POST", body:bytes, cache:"no-store", redirect:"error", signal,
      headers:{ ...this.auth.headers, "Content-Type":"application/octet-stream",
        "X-Onedit-Export":JSON.stringify({sessionId:this.session.sessionId,...claims,context,...(unchanged?{unchanged:true}:{})})
          .replace(/[^\x20-\x7e]/g,c=>"\\u"+c.charCodeAt(0).toString(16).padStart(4,"0")) },
    },()=>!this.closed&&!this.paused);
    if (response.status===409) {
      const detail=(await response.json().catch(()=>null))?.detail;
      if(detail==="editor_changed")throw new DraftError("REVISION_REJECTED");
      if(detail==="editor_live_conflict")this.draftIssue=friendly.editor_live_conflict;
      if(detail==="editor_draft_conflict"||detail==="editor_live_conflict")
        throw new DraftError("DRAFT_CONFLICT");
    }
    const ack=await (await checkResponse(response)).json();
    if(ack?.unchanged && !unchanged)throw new DraftError("DRAFT_ACK_MISMATCH");
    if(!signal.aborted)this.recordedScope=context?.scope;
    return ack;
  }
  private async pause() {
    const old=this.writer;
    this.writer=undefined;
    this.paused=true;
    await old?.stop();
  }
  private async watch() {
    if (!this.session.checkpoints || this.closed || this.templateCopy || !this.state || this.pendingSave) return;
    try {
      this.paused=false;
      const binding=(await this.sync()).binding;
      const response=await fetchDraft(this.auth.apiRoot+"/onedit/checkpoint-start",{
        method:"POST", cache:"no-store", redirect:"error",
        headers:{...this.auth.headers,"Content-Type":"application/json"},
        body:JSON.stringify({sessionId:this.session.sessionId,binding}),
      },()=>!this.closed&&!this.paused);
      const head:{slot:string;version:string|null}=await (await checkResponse(response)).json();
      if (this.closed || this.paused) return;
      this.draftSlot=head.slot;
      this.recordedScope=this.draftLocation?.scope;
      const writer=await watchWorkingCopy(this.client,{...head,binding,emptyAt:this.emptyAt,
        compare:this.canCompareSaved ? out=>this.compareSaved(out) : undefined,
        put:(data,signal)=>this.putDraft(data,signal),
        notify:notice=>{
          if (this.closed || this.paused) return;
          if (notice.kind==="stored") {
            this.identicalAt=notice.result.version===null && (!this.canCompareSaved ||
              this.comparedAt && same(this.comparedAt,notice.result.binding)) ? notice.result.binding : undefined;
            this.written=notice.result.binding;
            this.draftConfirmedAt=new Date().toLocaleTimeString("ko-KR",{hour12:false,timeZone:"Asia/Seoul"});
            this.draftIssue="";
            if(this.draftLocation && this.draftLocation.scope!==this.recordedScope)
              this.changeDraftScope(this.draftLocation.scope);
          } else if (notice.kind==="stopped" && !["STOPPED","WORKING_COPY_CHANGED","BASE_VERSION_CHANGED"].includes(notice.code)) {
            this.clearSavedMatch();
            const last=this.draftConfirmedAt ? "마지막 임시 저장 확인 "+this.draftConfirmedAt+" · " : "";
            this.draftIssue=last+(notice.code==="DRAFT_CONFLICT" ? this.draftIssue||friendly.DRAFT_CONFLICT :
              "임시 저장 중지 · 최신 입력의 저장을 확인하지 못했습니다. 문서를 저장하거나 다운로드하세요.");
          }
          this.changed();
        },
      });
      if (this.closed || this.paused) { await writer.stop(); return; }
      this.writer=writer;
      this.draftIssue="";
    } catch (error) {
      this.draftIssue=(error as Error).message==="editor_draft_conflict"
        ? friendly.DRAFT_CONFLICT : "임시본 연결 실패 · 문서를 저장하거나 다운로드하세요.";
    } finally { this.changed(); }
  }
  async flushDraft() {
    if (!this.writer || this.writer.stopped) throw Error(this.draftIssue || "임시 저장을 확인하지 못했습니다.");
    try {
      const check=await this.writer.flush();
      await this.locationUpdate;
      const current=await this.sync();
      requireSame(check.binding,current.binding);
    } catch (error) {
      throw Error(this.draftIssue || friendly[errorCode(error)] || "편집이 끝나면 다시 시도하세요. 임시 저장을 확인하지 못했습니다.", {cause: error});
    }
  }
  source?: string;
  sourceHash?: string;
  copyNeedsOpen = false;
  sourceTurn?: string;
  createdPages?: number;
  templateCopy = false;
  name = "";
  // name is the save destination. An earlier edition opens with its own
  // original title, even when the destination must be a separate copy.
  private openedFile?: {name:string;version?:number};
  get displayName() { return this.openedFile?.name ?? this.name; }
  get displayLabel() {
    return this.openedFile?.version ? this.displayName+" · v"+this.openedFile.version : this.displayName;
  }
  versionBase = false;
  private notice = "";
  noticeInDetails = false;
  get message() { return this.notice; }
  set message(text:string) {
    this.notice = text;
    this.noticeInDetails = false;
  }
  invalid = "";
  // Save failures have a longer lifetime than selection/toolbar feedback.
  // A concurrent save is rejected by run(), so at most one writer can finish.
  private failedSave?: {binding:Binding; message:string};
  get saveError(){
    if(this.saving)return undefined;
    const current=this.state?.binding, initial=this.failedSave?.binding;
    return initial && current && initial.documentInstanceId===current.documentInstanceId &&
      initial.workingCopyId===current.workingCopyId && initial.documentId===current.documentId &&
      initial.hostVersion===current.hostVersion ? this.failedSave?.message : undefined;
  }
  working = false;
  openingDirect = false;
  connected = false;
  closed = false;
  private retiring?:Promise<void>;
  private unlisten?: () => void;
  private endMetrics?:ReturnType<typeof diagnostics>;
  private clock = 0;
  private renewing = false;
  private renewedAt = 0;
  private renewWarning = "";
  opened(ms:number) {
    measureOps(this.auth.headers,"editor.open",{durationMs:ms});
  }
  get trace(){return this.auth.headers["X-Galpi-Trace"];}
  private offline = () => this.clearSavedMatch();
  private resume = () => {
    if (document.visibilityState === "visible" && this.connected && (this.unchanged || Date.now()-this.renewedAt >= 60000)) {
      measureOps(this.auth.headers,"editor.resume",{dirty:this.unsaved});
      void this.keepAlive();
    }
  };
  private async keepAlive() {
    if (this.closed || !this.connected || this.renewing) return;
    // Background timers may be throttled. Keep an open document alive, but
    // don't extend an unused preload while its tab is hidden.
    if (!this.chat && document.visibilityState !== "visible") return;
    this.renewing = true;
    const matching=this.unchanged?this.comparedAt:undefined;
    try {
      const result=await this.call<{matching?:boolean}>("renew",matching?{matching}:{});
      if(matching && !result.matching)this.clearSavedMatch(matching);
      this.renewedAt = Date.now();
      if (!this.closed && this.connected && this.renewWarning && this.invalid === this.renewWarning) {
        this.invalid = "";
        this.changed();
      }
      this.renewWarning = "";
    } catch (error) {
      if (this.closed || !this.connected) return;
      if(matching)this.clearSavedMatch(matching);
      if (this.connectionLost(error)) {
        this.connected = false;
        this.invalid = explain(error);
      } else if (!this.invalid) {
        this.invalid = this.renewWarning = "연결 확인이 지연되고 있습니다. 창을 닫지 마세요.";
      }
      this.changed();
    } finally {
      this.renewing = false;
    }
  }
  private finish?: (e?: Error) => void;
  constructor(
    private auth: HostAccess,
    public chat: string,
    readonly session: Session,
    private changed: () => void,
  ) {}
  static async start(auth: HostAccess, chat: string, changed: () => void, signal?:AbortSignal) {
    auth={...auth,headers:{...auth.headers,"X-Galpi-Trace":traceId()}};
    const sdk = sdkModule;
    const info = await hostApi<Session>(auth, "session", {
      chat, ...(!chat ? {preload:true} : {}), release: __ONEDIT_RELEASE__, ...("previewFormEdits" in sdk.methods ? {forms:true} : {}),
    },signal);
    if (info.release !== __ONEDIT_RELEASE__) throw Error("editor_release_changed");
    const u = new URL(info.editorOrigin);
    if (u.origin !== info.editorOrigin || u.protocol !== "https:" || u.origin === location.origin)
      throw Error("편집기 주소를 확인하세요.");
    return new Editor(auth, chat, info, changed);
  }
  async bindChat(chat: string) {
    await this.call("bind-chat", {chat});
    this.chat = chat;
  }
  // The open button requests one empty document only. Never commit a model
  // answer or replace an existing working copy via this shortcut.
  async useBlank() {
    const {binding, dirty}=await this.sync();
    if (dirty || this.name || this.review || !unboundPlaceholder(binding)) throw Error("UNSAVED_CHANGES");
    const plan=await this.call<Plan>("plan",{kind:"create",binding,blank:true});
    const prepared=await this.client.request("prepareDocument",{
      destination:plan.destination, replaceDirty:false,
      ...(this.canName?{fileName:plan.name}:{}),
      spec:{templateId:"public-report",templateVersion:"1",blocks:[{kind:"paragraph",styleId:"body",text:""}]},
    },{binding});
    const [block]=prepared.blocks;
    if (prepared.blocks.length!==1 || block.kind!=="paragraph" || block.text!=="" || prepared.replaceDirty)
      throw Error("INVALID_SPEC");
    const grant=await this.createGrant(plan,binding,prepared);
    await this.commit({kind:"create",plan,prepared,binding,grant,turn:"",hasTitle:false,literalRules:0,quoteParagraphs:0});
  }
  get canFitPage() {
    const notes=(this.caps as {notes?:string[]}|undefined)?.notes;
    return typeof __ONEDIT_FIT__!=="undefined" && __ONEDIT_FIT__ &&
      !!notes?.includes(REPORT_STYLE) && notes.includes("fit-one-page-v1");
  }
  get canFillForm() {
    return (this.session.permissions as string[]).includes("form-fill-v1")
      && ["listTargets","previewFormEdits","applyProposal","discardProposal"].every(
        m => (this.caps?.methods as string[]|undefined)?.includes(m));
  }
  get canLink() {
    return !this.templateCopy && ["listTargets","pinTarget","readSelection","previewEdits","applyProposal"].every(
      m => (this.caps?.methods as string[]|undefined)?.includes(m));
  }
  private call<T>(method: string, body: object = {}) {
    return hostApi<T>(this.auth, method, { sessionId: this.session.sessionId, ...body });
  }
  get printAllowed(){
    return __ONEDIT_HOST_OPEN__ && this.session.permissions.includes("read") && this.session.permissions.includes("edit");
  }
  async recheck() {
    await this.call("renew");
    await this.sync();
    this.message="자료 권한을 확인했습니다. 문서 작업을 계속하세요.";
  }
  private connectionLost(error: unknown) {
    const code = (error as {code?:string;message?:string})?.code || (error as Error)?.message || "";
    return ["editor_session", "editor_access_changed", "login_required"].includes(code);
  }
  connect(frame: HTMLIFrameElement) {
    const { editorOrigin, permissions, sessionId } = this.session;
    return new Promise<void>((resolve, reject) => {
      let waiting = true, retried=false, finished=false;
      let retryTimer:number|undefined;
      const timer = window.setTimeout(
        () => finish(Error("편집기가 준비되지 않았습니다. 연결과 쿠키 설정을 확인하세요.")),
        45000,
      );
      const finish = (e?: Error) => {
        if(finished)return;
        finished=true;
        window.clearTimeout(retryTimer);
        window.clearTimeout(timer);
        window.removeEventListener("message", receive);
        this.finish = undefined;
        if (e) reject(e);
        else resolve();
      };
      this.finish = finish;
      const receive = async (e: MessageEvent) => {
        if (!waiting || this.closed || e.origin !== editorOrigin || e.source !== frame.contentWindow) return;
        if (e.data?.type === "galpi-pending") {
          if(!this.session.ticket)return;
          frame.contentWindow!.postMessage({ type: "galpi-admit", ticket: this.session.ticket }, editorOrigin);
          this.session.ticket = "";
          return;
        }
        if (e.data?.type === "galpi-asset-unavailable") {
          const status=e.data.status;
          if (this.session.ticket || ![502,503,504].includes(status) || retryTimer!==undefined)return;
          measureOps(this.auth.headers,"editor.asset",{assetStatus:status,retry:retried?0:1});
          if (retried)return finish(Error("editor_asset_unavailable"));
          // Only reload the empty editor GET. Admission is single-use and no
          // SDK handshake, document load or editing command has started.
          retried=true;
          retryTimer=window.setTimeout(()=>{
            retryTimer=undefined;
            if(waiting && !this.closed && frame.isConnected)frame.src=editorOrigin+"/ai/editor/";
          },350);
          return;
        }
        if (e.data?.type === "galpi-denied") return finish(Error("editor_admission_denied"));
        if (e.data?.type !== "galpi-ready") return;
        waiting = false;
        try {
          const { OneditHostClient } = sdkModule;
          const { client, connected } = await OneditHostClient.connect(frame, editorOrigin, {
            permissions,
            sessionId,
            sessionProof: this.session.sessionProof,
            checkedOpen: true,
            ...memoOptions(this.auth.memoAuthor),
            ...(this.printAllowed?{print:true}:{}),
          });
          this.session.sessionProof = "";
          if (this.closed || finished) {
            client.close();
            return;
          }
          this.client = client;
          if (!permissions.every((p) => connected.permissions.includes(p)))
            throw Error("편집 권한이 부족합니다.");
          this.unlisten = client.subscribe((evt) => {
            if (evt.event === "session-closed") {
              measureOps(this.auth.headers,"editor.closed",{dirty:this.unsaved,hidden:document.hidden});
              this.connected = false;
              this.invalid = "편집 연결이 종료되었습니다.";
              this.changed();
              return;
            }
            if (evt.event === "resync-required") {
              this.clearSelection(this.pin||this.review||this.window?"상태를 다시 확인했습니다. 수정할 곳을 다시 선택하세요.":"");
              void this.sync().catch((e) => {
                this.invalid = explain(e);
                this.changed();
              });
            } else if (evt.state) this.observe(evt.state);
          });
          this.caps = await client.request("getCapabilities", {});
          if(this.closed || finished)return;
          if (!this.caps.methods.includes("releaseExport"))
            throw Error("편집기와 SDK의 버전이 다릅니다. 연결을 확인하세요.");
          this.endMetrics=diagnostics(client,this.caps.notes,this.auth.headers);
          await this.sync();
          if(this.closed || finished)return;
          this.selection=watchSelection(client,this.caps,this.changed);
          this.connected = true;
          this.renewedAt = Date.now();
          this.clock = window.setInterval(() => void this.keepAlive(), 240000);
          document.addEventListener("visibilitychange", this.resume);
          window.addEventListener("pageshow", this.resume);
          window.addEventListener("online", this.resume);
          window.addEventListener("offline", this.offline);
          this.changed();
          finish();
        } catch (err) {
          finish(err as Error);
        }
      };
      window.addEventListener("message", receive);
      frame.src = editorOrigin + "/galpi-connect";
    });
  }
  close() {
    if (this.closed) return this.retiring;
    this.closed = true;
    void this.pause().catch(()=>{});
    this.finish?.(Error("편집 연결이 취소됐습니다."));
    this.unlisten?.();
    this.selection?.close();
    if(this.endMetrics)void this.endMetrics("close").catch(()=>false).finally(()=>this.client?.close());
    else this.client?.close();
    window.clearInterval(this.clock);
    document.removeEventListener("visibilitychange", this.resume);
    window.removeEventListener("pageshow", this.resume);
    window.removeEventListener("online", this.resume);
    window.removeEventListener("offline", this.offline);
    this.retiring = fetch(this.auth.apiRoot + "/onedit/close", {
      method: "POST",
      headers: { ...this.auth.headers, "Content-Type": "application/json" },
      body: JSON.stringify({ sessionId: this.session.sessionId }),
      keepalive: true,
      redirect: "error",
    }).then(()=>{},()=>{});
    return this.retiring;
  }
  private observe(state: State) {
    if (this.closed) return;
    if(this.comparedAt && (!same(state.binding,this.comparedAt) || state.composition))
      this.comparedAt=this.identicalAt=undefined;
    if (this.state && (!same(state.binding, this.state.binding) ||
      (state.hasSelection && this.state.selectionRevision !== state.selectionRevision))) this.message = "";
    if (this.name && state.dirty && this.state?.binding.documentInstanceId===state.binding.documentInstanceId &&
        state.binding.mutationRevision>this.state.binding.mutationRevision) this.edited=true;
    if(this.cancelled&&!same(this.cancelled.pin.snapshot.binding,state.binding))this.forgetCancelled();
    if(this.lastEdit&&!same({...this.lastEdit.binding,hostVersion:state.binding.hostVersion},state.binding))
      this.lastEdit=undefined;
    this.state = state;
    if (
      (this.candidates && !same(this.candidates.binding,state.binding)) ||
      (this.pin && !same(this.pin.snapshot.binding, state.binding)) ||
      (this.window && !same(this.window.binding, state.binding)) ||
      (this.review && !same(this.review.binding, state.binding))
    ) {
      if (this.pin) this.staleMode=this.pin.mode;
      this.clearSelection(this.working ? "" : "문서가 바뀌었습니다. 필요한 부분을 다시 선택하세요.");
    }
    this.changed();
  }
  clearSelection(message = "") {
    this.candidates=undefined;
    this.pin = undefined;
    this.window = undefined;
    this.review = undefined;
    this.invalid = message;
    this.changed();
  }
  get canCreateMemo(){
    return supportsMemos(this.caps) && this.caps?.methods.some(m=>String(m)==="editMemo") &&
      this.session.permissions.includes("edit") && !this.state?.readonly && !this.operation && !this.pendingSave && !this.review;
  }
  async createMemo(binding:Binding,selectionRevision:number,text:string) {
    const current=await this.sync();
    if (!this.canCreateMemo || !current.hasSelection || current.selectionRevision!==selectionRevision ||
        !same(current.binding,binding)) throw Error("STALE_DOCUMENT");
    await (this.client as unknown as MemoClient).request("editMemo",{action:"create",selectionRevision,text},{binding});
    await this.sync();
  }
  async sync() {
    const s = await this.client.request("getState", {});
    this.observe(s);
    return s;
  }
  async run<T>(action: () => Promise<T>): Promise<T> {
    if (this.working) throw Error("다른 문서 작업이 진행 중입니다.");
    if (this.recoveryRequired) throw Error("RECOVERY_REQUIRED");
    this.working = true;
    this.invalid = "";
    this.message = "";
    this.changed();
    try {
      return await action();
    } catch (e) {
      let error = e;
      if ((e as {code?:string}).code === "PERMISSION_DENIED" || (e as Error).message === "PERMISSION_DENIED") {
        // Distinguish a revoked/expired host session from a denied editor operation.
        // Never repeat the denied operation or replace the current working copy.
        try { await this.call("renew"); }
        catch (failure) { error=failure; }
      }
      if (this.connectionLost(error)) this.connected=false;
      if ((error as {code?:string}).code === "RECOVERY_REQUIRED" ||
          (error as Error).message === "RECOVERY_REQUIRED") this.recoveryRequired=true;
      this.invalid = explain(error);
      throw error;
    } finally {
      this.working = false;
      this.openingDirect = false;
      this.changed();
    }
  }
  async editReport(report: Report, focus?:string) {
    const current=this.review;
    if (current?.kind!=="create" || current.report!==report) throw Error("PREVIEW_EXPIRED");
    await this.cancel();
    requireSame(current.binding,(await this.sync()).binding);
    const {candidateId,expiresAt}=current.prepared;
    this.review={kind:"reportDraft",report,binding:current.binding,focus,previous:{candidateId,expiresAt}};
  }
  async togglePageFit(report: Report) {
    if (!this.canFitPage || report.onePage==="summary") throw Error("report_one_page");
    await this.editReport(report);
    await this.prepare({id:report.id,answer:report.answer,
      report:{...report,onePage:report.onePage ? undefined : "requested"}});
  }
  async prepare(choice: Choice, savedCopy?:Saved, plugin?:string) {
    this.staleDraft=undefined;
    if ("answer" in choice && !plugin && !choice.press && !choice.report && !savedCopy) {
      const methods = choice.receipts?.flatMap(r=>r.writingSkill?[r.writingSkill]:[]) ?? [];
      if (methods.length===1 && methods[0].style==="spoken" &&
          methods[0].delivery!=="revision" && methods[0].delivery!=="multiple" &&
          !choice.receipts?.some(r=>r.writingUnavailable||r.writingSkills?.length)) {
        choice={reading:true,id:choice.id,name:choice.fileTitle||"말씀자료",
          from:{id:choice.id,answer:choice.answer},openDirect:choice.openDirect};
      }
    }
    try { await this.prepareDocument(choice,savedCopy,plugin); }
    catch(error){
      if("resume" in choice && choice.resume?.version)this.rejectStale(choice.resume,error);
      throw error;
    }
  }
  private rejectStale(draft:Pick<DeskItem,"slot"|"source"|"version">,error:unknown){
    const code=(error as Error).message;
    const expired=code==="PREVIEW_EXPIRED" || code==="editor_preview_expired";
    if(this.operation||this.name||this.unsaved||(!expired && code!=="editor_draft_conflict" && code!=="editor_changed"))return;
    // No approval or bytes from the superseded plan may be reused.
    const {slot,source,version}=draft;
    this.staleDraft={slot,source,version,expired};
    const review=this.review;
    this.review=undefined;
    if(review?.grant)void this.call("discard",{reviewId:review.grant.reviewId}).catch(()=>{});
  }
  private async prepareDocument(choice: Choice, savedCopy?:Saved, plugin?:string) {
    this.openingDirect=!!choice.openDirect;
    if (this.operation) throw Error("먼저 이전 적용 결과를 확인하세요.");
    if (this.pendingSave) throw Error("editor_save_pending");
    const draft=this.review?.kind==="reportDraft" ? this.review : undefined;
    const pressDraft=this.review?.kind==="pressDraft" ? this.review : undefined;
    const state = await this.sync(),
      binding = state.binding;
    if (state.dirty || this.needsSave) throw Error("UNSAVED_CHANGES");
    if (draft) requireSame(draft.binding,binding);
    if (pressDraft) {
      requireSame(pressDraft.binding,binding);
      if (!("answer" in choice) || choice.id!==pressDraft.turn || choice.answer!==pressDraft.answer)
        throw Error("STALE_DOCUMENT");
    }
    await this.cancel();
    if ("answer" in choice) {
      const report=choice.report && {...choice.report,
        markdown:editorMarkdown(choice.report.markdown,choice.refs ?? [],!!choice.report.planning)};
      const press=choice.press;
      if (press && report) throw Error("INVALID_SPEC");
      if (press) {
        this.review={kind:"pressDraft",press,turn:choice.id,answer:choice.answer,binding};
        if (!pressDraft && (!choice.openDirect || press.inferredTitle || !press.title.trim() || !press.body.trim() || pressModule.pressOverlap(press)!==undefined)) return;
      }
      const pressTools = press ? pressModule : undefined;
      const spec = press && pressTools?.pressSpec(press);
      const available=choice.refs ?? [];
      const body=plugin ? choice.answer : documentBody(answerView(choice.answer,available).body);
      const copy=plugin || spec || report ? body : editorMarkdown(body,available);
      // The ordinary importer numbers H2 as a chapter. A single leading
      // title should remain an unnumbered title in the exported document.
      const titled=/^##[ \t]+/.test(copy) && !/\n#{1,2}[ \t]+/.test(copy) ? copy.slice(1) : copy;
      const markdown=report ? reportSource(report.markdown) : literalMarkdown(documentMarkdown.documentStructure(titled));
      if (!spec && !markdown.trim()) throw Error("문서로 열 본문이 없습니다.");
      const plain=!spec && !report && (markdown!==choice.answer || choice.answer.includes("\n"))
        ? documentMarkdown.plainDocument(markdown) : undefined;
      let supersedesPreparedId:string|undefined;
      if (report) {
        // Only a local re-preview of this answer can retire its own pending
        // handle. Never carry the old approval, a document ID or a model value.
        const previous=draft?.report.id===choice.id ? draft.previous : undefined;
        this.review={kind:"reportDraft",report,binding,previous};
        if (reportProblem(report.markdown)) return;
        const caps=this.caps as {notes?:string[]}|undefined;
        if (!caps?.notes?.includes(REPORT_STYLE)) throw Error("report_version");
        if (report.onePage==="requested" && !this.canFitPage) throw Error("report_one_page");
        if (caps.notes.includes("supersede-public-report-v1") && previous && previous.expiresAt>Date.now())
          supersedesPreparedId=previous.candidateId;
      }
      const bytes = new TextEncoder().encode(choice.answer);
      if (bytes.byteLength > 524288) throw Error("editor_too_long");
      const title=choice.fileTitle || documentTitle(press?"# "+press.title:report?.markdown ?? copy);
      // A plugin supplies a reviewed draft, never a synthetic model turn.
      const plan = await this.call<Plan>("plan", plugin ? {binding,kind:"create",plugin,title} : {
        binding,
        kind: "create",
        turn: choice.id,
        hash: await hash(bytes.buffer),
        presentation:{
          style:report ? REPORT_STYLE : pressTools ? pressTools.PRESS_STYLE : "document-v1",
          title,
        },
      });
      let fitUnavailable=false, defaultAlignment=false;
      const requestPreview = (markdown:string) => this.client.request(
        "prepareDocument",
        { destination: plan.destination, replaceDirty: false,
          ...(this.canName?{fileName:plan.name}:{}),
          ...(spec || plain ? {spec:spec ?? plain!} : report ? {markdown, reportMode:REPORT_STYLE,
            ...(report.onePage && this.canFitPage && !fitUnavailable ? {fitPage:"uniform-line-spacing" as const} : {}),
            ...(supersedesPreparedId ? {supersedesPreparedId} : {})} : {markdown}) },
        { binding },
      );
      const compareSymbols=(draft:Prepared)=>symbolComparison(this.caps?.notes,draft);
      let literalRules = 0, quoteParagraphs = 0;
      let basic:"table"|"rows"|undefined;
      const prepared = await requestPreview(markdown).catch(async (err:unknown)=>{
        // A rejected request has no candidate or grant. Some aligned columns
        // fail layout despite valid cells. Retry only the table delimiter,
        // preserving the page target and requiring review of the new layout.
        if (!report || (err as {code?:string}).code!=="INVALID_SPEC") throw err;
        const neutral=alignTableRules(markdown,"default");
        if (neutral!==markdown) {
          requireSame(binding,(await this.sync()).binding);
          const draft=await requestPreview(neutral).catch((error:unknown)=>{
            if ((error as {code?:string}).code!=="INVALID_SPEC") throw error;
            return null;
          });
          if (draft) {
            defaultAlignment=true;
            return draft;
          }
        }
        if (report.onePage!=="target" || !this.canFitPage) throw err;
        requireSame(binding,(await this.sync()).binding);
        fitUnavailable=true;
        return requestPreview(markdown);
      }).catch(async (err:unknown) => {
        if ((err as {code?:string}).code!=="INVALID_SPEC") throw err;
        if (plain) throw err;
        if (spec) {
          const grid=spec.blocks.some(b=>"grid" in b);
          if (grid && this.review?.kind==="pressDraft") this.review.mergeRejected=true;
          throw Error(grid ? "press_merge" : "press_layout");
        }
        const {documentFallback,verifyFallback,basicReport,verifyBasic,rowsAsText}=documentMarkdown;
        const copy=documentFallback(markdown);
        if(copy) {
          requireSame(binding,(await this.sync()).binding);
          const draft=await requestPreview(copy.markdown).catch((error:unknown)=>{
            if ((error as {code?:string}).code!=="INVALID_SPEC") throw error;
            return null;
          });
          if(draft) {
            verifyFallback(copy,draft.blocks,compareSymbols(draft)?markdown:undefined);
            literalRules=copy.markers.length;
            quoteParagraphs=copy.paragraphs.length;
            return draft;
          }
        }
        if(report)throw err;
        const simple=basicReport(markdown);
        requireSame(binding,(await this.sync()).binding);
        const asSpec=(spec:typeof simple)=>this.client.request("prepareDocument",
          {destination:plan.destination,replaceDirty:false,spec,...(this.canName?{fileName:plan.name}:{})},{binding});
        let candidate=simple;
        const draft=await asSpec(simple).catch(async (error:unknown)=>{
          if((error as {code?:string}).code!=="INVALID_SPEC")throw error;
          candidate=rowsAsText(simple);
          requireSame(binding,(await this.sync()).binding);
          return asSpec(candidate);
        });
        verifyBasic(comparisonSpec(candidate,compareSymbols(draft)),draft.blocks);
        basic=candidate===simple?"table":"rows";
        return draft;
      }).catch((err:unknown) => {
        if (report) {
          // An unsafe input leaves the previous handle intact. An ambiguous
          // response or an expired handle is never reused.
          if ((err as {code?:string}).code==="INVALID_SPEC") throw Error("report_layout");
          if (this.review?.kind==="reportDraft") this.review.previous=undefined;
        }
        throw err;
      });
      requireSame(binding, (await this.sync()).binding);
      if (report && this.review?.kind==="reportDraft")
        this.review.previous={candidateId:prepared.candidateId,expiresAt:prepared.expiresAt};
      if (plain) documentMarkdown.verifyBasic(comparisonSpec(plain,compareSymbols(prepared)),prepared.blocks);
      if (spec && pressTools) pressTools.verifyPress(comparisonSpec(spec,compareSymbols(prepared)),prepared.blocks);
      else if (!prepared.blocks.length || prepared.blocks.some((b) => b.kind === "table" && !("rows" in b)))
        throw Error("INVALID_SPEC");
      const grant=await this.createGrant(plan,binding,prepared);
      if(plugin)grant.plugin=plugin;
      this.review = {
        kind: "create",
        plan,
        prepared,
        fitUnavailable,
        defaultAlignment,
        basic,
        literalRules,
        quoteParagraphs,
        grant,
        binding,
        turn: choice.id,
        report,
        press,
        hasTitle: /^#{1,6}\s/.test(markdown.trimStart()),
      };
      // The user chose to open this answer as a new document. Keep a review
      // when layout needs attention or a fallback changes the representation.
      if (!plugin && choice.openDirect && !basic && !literalRules && !defaultAlignment &&
          (report || !onePageRequested(choice.receipts) || prepared.layout.pageCount===1) &&
          prepared.layout.overflow === false && !this.creationProblem(this.review,true)) {
        await this.commit(this.review);
        return;
      }
    } else {
      const template=choice.template, reading=choice.reading, from=(template||reading) ? choice.from : undefined;
      const fill=!!from && (template?.method==="document" || template?.method==="document-grid");
      const resume=choice.resume;
      const plan = await this.call<OpenPlan>("plan", { binding, kind: "open",
        ...(reading ? {reading:true,title:choice.name} : resume?.version ? {resume:{slot:resume.slot, version:resume.version}} : {source:choice.id}),
        ...(choice.readonly ? {readonly:true} : {}),
        ...(template ? {template:template.handle, workspace:template.workspace} : {}),
        ...(fill ? {fill:true,layoutMap:template.layoutMap} : {}),
        ...(from ? {turn:from.id, hash:await hash(new TextEncoder().encode(from.answer).buffer)} : {}),
      });
      if (!!plan.reading!==!!reading || plan.template!==template?.handle || !!plan.mapping!==fill) throw Error("editor_template_gone");
      if (savedCopy && (!plan.versionBase || plan.destination.hostVersion!==savedCopy.hostVersion ||
          plan.file.sha256!==savedCopy.sha256 || plan.name!==savedCopy.name))
        throw Error("STALE_DOCUMENT");
      if ((resume?.version || undefined)!==plan.recovered?.version ||
        (plan.recovered && (plan.recovered.slot!==resume?.slot || plan.recovered.source!==resume?.source ||
          (resume?.documentId && plan.destination.documentId!==resume.documentId) ||
          (resume?.base && plan.destination.hostVersion!==resume.base)))) throw Error("editor_draft_conflict");
      const caps = this.caps!,
        format = plan.file.format;
      if (
        !caps.methods.includes("openDocument") ||
        !caps.formats.open.includes(format) ||
        plan.file.scope!==(choice.readonly?"readonly":"edit") ||
        !caps.openPolicy?.scopes.includes(plan.file.scope) ||
        caps.openPolicy.availability !== "guarded"
      )
        throw Error("검증된 파일 열기가 지원되지 않습니다. 기존 문서는 유지됩니다.");
      const url = this.auth.apiRoot + "/files/" + encodeURIComponent(choice.id) + "/download";
      const bytes = await (
        await checkResponse(plan.recovered || fill || reading ?
          await fetch(this.auth.apiRoot+(reading?"/onedit/reading-open":fill?"/onedit/template-open":"/onedit/checkpoint-open"),{method:"POST",redirect:"error",cache:"no-store",
            headers:{...this.auth.headers,"Content-Type":"application/json"},
            body:JSON.stringify({sessionId:this.session.sessionId,operationId:plan.operationId})}) :
          await fetch(url, { headers: this.auth.headers, cache: "no-store", redirect: "error" }))
      ).arrayBuffer();
      if (bytes.byteLength !== plan.file.byteLength || (await hash(bytes)) !== plan.file.sha256)
        throw Error("원본 크기나 해시가 일치하지 않습니다.");
      const { openApprovalDigest } = sdkModule;
      const previewDigest = await openApprovalDigest(
        this.session.sessionId,
        plan.operationId,
        binding,
        plan.file,
        plan.expiresAt,
      );
      requireSame(binding, (await this.sync()).binding);
      const grant = await this.call<Grant>("review", {
        kind: "open",
        binding,
        operationId: plan.operationId,
        preview: { previewDigest, expiresAt: plan.expiresAt },
      });
      this.review = { kind: "open", plan, bytes, grant, binding, turn:from?.id ?? plan.recovered?.turn ?? undefined };
      if (choice.openDirect && !template && !resume?.version) {
        await this.commit(this.review);
        if (choice.change && this.source===choice.id && !this.operation) await this.findChange(choice.change);
      }
    }
    this.changed();
  }
  async cancel() {
    const item = this.review;
    this.review = undefined;
    if (item) {
      if(item.kind==="form") {
        await this.invalidateForm(item);
        await this.call("form-cancel",{binding:item.binding,scanId:item.scanId}).catch(()=>{});
      } else if (item.grant) {
        await this.call("discard", { reviewId: item.grant.reviewId }).catch(() => {});
        if (item.kind === "edit")
          await this.client
            .request("discardProposal", { proposalId: item.proposal.proposalId }, { binding: item.binding })
            .catch(() => {});
      }
    }
    // Keep only the original read handle. The old proposal and approval are unusable.
    if(item?.kind==="edit"&&item.turn&&this.batch?.turn!==item.turn&&this.pin&&item.proposal.targetId===this.pin.snapshot.targetId){
      this.forgetCancelled();
      this.cancelled={turn:item.turn,pin:this.pin,replacement:item.proposal.after,place:item.place};
      this.pin=undefined;
    }
    await this.release();
  }
  async reopen(turn:string){
    const item=this.cancelled;
    if(!item||item.turn!==turn||this.review||this.pin||this.pendingSave||this.operation)throw Error("STALE_DOCUMENT");
    const {pin,replacement,place}=item;
    try{
      requireSame(pin.snapshot.binding,(await this.sync()).binding);
      const current=await this.read(pin.snapshot);
      if(item!==this.cancelled||current.text!==pin.read.text)throw Error("SOURCE_MISMATCH");
      this.cancelled=undefined;
      this.pin=pin;
      await this.propose(pin,replacement,place,turn);
    }catch(err){
      if(this.pin===pin)await this.release();
      if(this.cancelled===item)this.forgetCancelled();
      throw Error("기존 선택을 확인할 수 없습니다. 요청을 복원하고 최신 문서에서 다시 선택하세요.",{cause:err});
    }
  }
  async release() {
    this.staleMode=undefined;
    const snap = this.pin?.snapshot;
    this.pin = undefined;
    this.changed();
    if (snap)
      await this.client
        .request("releaseSnapshot", { snapshotId: snap.snapshotId }, { binding: snap.binding })
        .catch(() => {});
  }
  private async read(snapshot: Snapshot) {
    checkPin(snapshot);
    const read = await this.client.request(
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
  async capture(target?: string,memo?:MemoChoice,requested?:Pin["mode"]) {
    const old = this.pin;
    const gate=target||memo ? undefined : this.selection;
    const selection=gate?.status;
    const state=await this.sync(), {binding}=state;
    if(gate&&(!gate.matches(state)||selection!==gate.status))throw Error("STALE_DOCUMENT");
    const mode=memo?.batch?"ask":memo?"edit":requested??
      (selection&&!selection.canEdit?"ask":selection&&!selection.canAsk?"edit":old?.mode ?? this.staleMode ?? "ask");
    if (target) {
      if (!this.window?.entries.some((v) => v.supported && v.id === target)) throw Error("STALE_DOCUMENT");
      requireSame(binding, this.window.binding);
      await this.call("targets", { method: "pinTarget", query: { id: target }, binding });
    }
    const selected=memo?await selectMemo(this.client,memo):undefined;
    const snap = target
      ? await this.client.request("pinTarget", { id: target }, { binding })
      : gate ? await gate.capture(mode) : await this.client.request("captureSelection", {}, { binding });
    try {
      const read = await this.read(snap);
      requireSame(binding, (await this.sync()).binding);
      if(gate && !gate.matches(snap))throw Error("STALE_DOCUMENT");
      if(memo&&(selected!==snap.selectionRevision||memo.entry.quote!==read.text||!same(memo.binding,snap.binding)))
        throw Error("STALE_DOCUMENT");
      const entry=target && this.window?.entries.find(v=>v.supported && v.id===target);
      const place=entry ? (entry.cell ? "표 "+(entry.cellLocation?entry.cellLocation.table+" · ":"")+entry.cell.row+"행 "+entry.cell.column+"열" : "본문 "+entry.ordinal+"번")
        : [read.context?.before.slice(-28),read.context?.after.slice(0,28)].filter(Boolean).join(" … ");
      this.forgetCancelled();
      this.pin = { read, snapshot: snap, memo:memo?.entry.text, memoBatch:memo?.batch, mode, place, selection };
      this.staleMode=undefined;
      this.window = undefined;
    } catch (err) {
      await this.client
        .request("releaseSnapshot", { snapshotId: snap.snapshotId }, { binding: snap.binding })
        .catch(() => {});
      throw err;
    }
    if (old)
      await this.client
        .request("releaseSnapshot", { snapshotId: old.snapshot.snapshotId }, { binding: old.snapshot.binding })
        .catch(() => {});
    this.changed();
    return this.pin;
  }
  reference?: {turn:string; binding:Binding; positions:{ref:string; kind:"body"|"cell"; ordinal:number; label:string}[]};
  async find(kind: TargetWindow["kind"], start: number, expected?: Binding) {
    const binding = (await this.sync()).binding,
      query = { kind, start, count: 8 };
    if (expected) requireSame(expected,binding);
    // Present a usable page even when most cells in an SDK window are empty.
    const window = await this.targets(binding,query);
    while(window.more && window.entries.length<findPageSize){
      const next=await this.targets(binding,{...query,start:start+window.entries.length,
        count:Math.min(8,findPageSize-window.entries.length)});
      if(!next.entries.length&&next.more)throw Error("STALE_DOCUMENT");
      window.entries.push(...next.entries);
      window.more=next.more;
    }
    requireSame(binding,(await this.sync()).binding);
    this.window = window;
    this.changed();
  }
  async captureEntry(ordinal:number){
    const page=this.window;
    const shown=page?.entries.find(t=>t.ordinal===ordinal);
    if(!page||!shown?.supported)throw Error("STALE_DOCUMENT");
    requireSame(page.binding,(await this.sync()).binding);
    // Earlier pages' opaque handles expire on the next listTargets call.
    const fresh=await this.targets(page.binding,{kind:page.kind,start:ordinal,count:1});
    const entry=fresh.entries[0];
    if(this.window!==page||!entry?.supported||entry.text!==shown.text||
       JSON.stringify(entry.cellLocation)!==JSON.stringify(shown.cellLocation)||
       JSON.stringify(entry.cell)!==JSON.stringify(shown.cell))throw Error("SOURCE_MISMATCH");
    this.window=fresh;
    return this.capture(entry.id);
  }
  private async targets(binding:Binding,query:TargetWindow,exactText?:string) {
    if (!this.caps?.methods.includes("listTargets") || !this.caps.methods.includes("pinTarget"))
      throw Error("문단 조회가 지원되지 않습니다. 편집기에서 선택하세요.");
    if(query.kind==="cell"&&this.caps.notes.includes("cell-info-v1"))query={...query,includeCellInfo:true};
    // The host authorizes the same window without receiving the quoted text.
    const grant = exactText === undefined ? query : {...query, exactTextOnly:true};
    const params = exactText === undefined ? query : {...query, exactText};
    await this.call("targets", { method: "listTargets", query:grant, binding });
    const list = await this.client.request("listTargets", params, { binding });
    requireSame(binding, list.binding);
    if (exactText !== undefined) {
      // Exact results are sparse. The runtime rejects duplicates, even in other cells.
      if(list.entries.length>1 || list.entries.some(t=>!t.supported || t.text!==exactText ||
         t.ordinal<query.start || t.ordinal>=query.start+query.count)) throw Error("SOURCE_MISMATCH");
    } else if (list.entries.some((entry,i)=>entry.ordinal!==query.start+i)) throw Error("STALE_DOCUMENT");
    return { ...list, kind:query.kind, start:query.start };
  }
  private async workingRange(range:string,instance:string) {
    const state=await this.sync(), binding=state.binding;
    if (!this.canLink || state.readonly || state.composition || this.pendingSave || this.review ||
        instance!==binding.documentInstanceId) throw Error("STALE_DOCUMENT");
    if (!/^[1-9]\d{0,4}(?:,[1-9]\d{0,4})?$/.test(range))
      throw Error("본문과 표의 시작 문단 번호를 입력하세요. 예시 1,65");
    const [body,cell=body]=range.split(",").map(Number);
    return {body,cell,binding};
  }
  async captureExact(range:string,instance:string,original:string,requestedKind?:TargetWindow["kind"]) {
    if (!__ONEDIT_210__ || !this.caps?.notes.includes("exact-text-target-v1") ||
        !this.session.permissions.includes("targets-v1") || !this.session.permissions.includes("edit") ||
        !this.session.permissions.includes("read")) throw Error("editor_unknown_target");
    const expected=this.state?.binding;
    if (!expected || this.pin || this.operation || this.closed) throw Error("STALE_DOCUMENT");
    const scope=await this.workingRange(range,instance);
    const {binding}=scope;
    requireSame(expected,binding);
    try {
      // Preserve the same per-lane limit and user-selected starts as workingContext.
      for(const kind of ["body","cell"] as const) {
        if (requestedKind && kind!==requestedKind) continue;
        const stop=Math.min(100001,scope[kind]+64);
        for(let start=scope[kind];start<stop;start+=8) {
          const page=await this.targets(binding,{kind,start,count:Math.min(8,stop-start)},original);
          const hit=page.entries[0];
          if(hit?.supported) {
            this.window=page;
            const pin=await this.capture(hit.id,undefined,"edit");
            if (!same(binding,pin.snapshot.binding) || pin.read.text!==original) {
              if(this.pin===pin) await this.release();
              throw Error("SOURCE_MISMATCH");
            }
            return pin;
          }
          if(!page.more)break;
        }
      }
      throw Error("editor_unknown_target");
    } catch(err) {
      if ((err as {code?:string}).code==="UNSUPPORTED_SELECTION")
        throw Error("editor_unknown_target",{cause:err});
      throw err;
    } finally {
      this.window=undefined;
    }
  }
  async workingContext(range:string,instance:string):Promise<WorkingCopy> {
    const {body,cell,binding}=await this.workingRange(range,instance);
    // Native windows are at most 8 entries. Never send handles to the model or retain them in chat.
    const lane=async (kind:TargetWindow["kind"],start:number):Promise<Paragraphs>=>{
      const entries:Paragraphs["entries"]=[];
      let more=true;
      while (more && entries.length<64 && start+entries.length<=100000) {
        const w=await this.targets(binding,{kind,start:start+entries.length,count:Math.min(8,100001-start-entries.length)});
        if (!w.entries.length && w.more) throw Error("STALE_DOCUMENT");
        entries.push(...w.entries.map(t=>({page:t.page,cell:t.cell,text:t.supported?t.text:null,
                                            bold:t.supported&&t.format.bold})));
        more=w.more;
      }
      return {start,entries,more};
    };
    const result={body:await lane("body",body),cell:await lane("cell",cell)};
    requireSame(binding,(await this.sync()).binding);
    if (!result.body.entries.length && !result.cell.entries.length)
      throw Error("해당 범위에 문단이 없습니다. 시작 번호를 낮춰 주세요.");
    return {mode:"working",sessionId:this.session.sessionId,binding,transfer:true,...result};
  }
  candidates?:{binding:Binding;change:LiteralEdit;matches:Candidate[];partial:boolean};
  async findChange(change:LiteralEdit) {
    if (this.pin || this.review || this.pendingSave || !this.state) return;
    const doc=await this.workingContext("1",this.state.binding.documentInstanceId);
    const matches:Candidate[]=[];
    let partial=false;
    for (const kind of ["body","cell"] as const) {
      partial ||= doc[kind].more;
      for (const [index,{text}] of doc[kind].entries.entries()) {
        if (text===null) { partial=true; continue; }
        for (let i=text.indexOf(change.before); i>=0; i=text.indexOf(change.before,i+change.before.length)) {
          if (/[0-9.,]$/.test(text.slice(0,i)) || /^\d/.test(text.slice(i+change.before.length))) continue;
          if (matches.length>=64) { partial=true; break; }
          matches.push({kind,ordinal:index+1,offset:i,text});
        }
      }
    }
    if (!matches.length) {
      this.message="바꿀 위치를 찾지 못했습니다. 문장을 직접 선택한 뒤 ‘AI로 수정’을 누르세요.";
      return;
    }
    this.candidates={binding:doc.binding,change,matches,partial};
    if (matches.length===1 && !partial) await this.previewChange(matches[0]);
  }
  async previewChange(match:Candidate) {
    const list=this.candidates;
    if (!list?.matches.includes(match)) throw Error("STALE_DOCUMENT");
    const {text,kind,ordinal,offset}=match;
    const {before,after}=list.change;
    this.candidates=undefined;
    requireSame(list.binding,(await this.sync()).binding);
    const w=await this.targets(list.binding,{kind,start:ordinal,count:1});
    const target=w.entries[0];
    if (!target?.supported || target.text!==text || text.slice(offset,offset+before.length)!==before)
      throw Error("SOURCE_MISMATCH");
    this.window=w;
    const pin=await this.capture(target.id);
    if (pin.read.text!==text) throw Error("SOURCE_MISMATCH");
    const result=await this.call<{replacement:string}>("literal-pin",{
      turn:list.change.turn,binding:list.binding,snapshot:pin.snapshot,text,
      offset:[...text.slice(0,offset)].length,
    });
    if (result.replacement!==text.slice(0,offset)+after+text.slice(offset+before.length))
      throw Error("SOURCE_MISMATCH");
    await this.propose(pin,result.replacement,undefined,list.change.turn);
  }
  async proposeWorking(doc:WorkingCopy,edit:WorkingEdit) {
    const {target,turn}=edit;
    const {kind,ordinal}=target;
    requireSame(doc.binding,(await this.sync()).binding);
    const source=doc[kind].entries[ordinal-doc[kind].start];
    const w=await this.targets(doc.binding,{kind,start:ordinal,count:1});
    const t=w.entries[0];
    if (!source || !t?.supported || t.text!==source.text || JSON.stringify(t.cell)!==JSON.stringify(source.cell))
      throw Error("SOURCE_MISMATCH");
    // Only the last native window is valid. Re-pin before using the ordinary, approved edit path.
    this.window=w;
    try {
      const pin=await this.capture(t.id);
      requireSame(doc.binding,pin.snapshot.binding);
      if (pin.read.text!==source.text) throw Error("SOURCE_MISMATCH");
      const {replacement}=await this.call<{replacement:string}>("working-pin",
        {turn,target,binding:doc.binding,snapshot:pin.snapshot});
      const where=t.cell
        ? "표 안 문단 "+ordinal+" · "+t.cell.row+"행 "+t.cell.column+"열" : "본문 문단 "+ordinal;
      await this.propose(pin,replacement,(t.page ? t.page+"쪽 · " : "")+where,turn);
    } catch(err) {
      await this.release();
      if ((err as {code?:string}).code==="UNSUPPORTED_SELECTION")
        throw Error("온편집에서 이 범위의 서식이나 조판 보존을 확인하지 못했습니다. 적용하지 않았습니다. 원문과 대화의 수정안을 확인하세요.", {cause: err});
      throw err;
    } finally {
      this.window=undefined;
    }
  }
  async context(pin: Pin, quoteOnly=false): Promise<ModelSelection> {
    const binding = (await this.sync()).binding;
    if (pin !== this.pin) throw Error("STALE_DOCUMENT");
    requireSame(pin.snapshot.binding, binding);
    const read = await this.read(pin.snapshot);
    const adjacent = read.context;
    if (
      read.text !== pin.read.text ||
      adjacent?.before !== pin.read.context?.before ||
      adjacent?.after !== pin.read.context?.after
    )
      throw Error("SOURCE_MISMATCH");
    return {
      sessionId: this.session.sessionId,
      binding,
      mode: pin.mode,
      text: read.text,
      snapshot: pin.snapshot,
      transfer: true,
      ...(!quoteOnly && adjacent && (adjacent.before || adjacent.after)
        ? { adjacent: { before: adjacent.before, after: adjacent.after } }
        : {}),
    };
  }
  async reviewMemo(i:number) {
    const batch=this.batch;
    if(!batch||this.pin||this.review)return;
    const choice=await batch.fresh(this.client,i);
    const pin=await this.capture(undefined,choice);
    try{
      const {replacement}=await this.call<{replacement:string}>("memo-pin",{
        turn:batch.turn,binding:choice.binding,snapshot:pin.snapshot,memo:memoPayload(choice.entry)
      });
      if(replacement!==batch.proposals[i]||batch!==this.batch)throw Error("STALE_DOCUMENT");
      await this.propose(pin,replacement,undefined,batch.turn);
      batch.active=i;
    }catch(err){if(this.pin===pin)await this.release();throw err;}
  }
  async proposePlugin(plugin:string,replacement:string) {
    const state=await this.sync();
    if(state.readonly || state.composition || this.review || this.operation || this.pendingSave)
      throw Error("개인 문서의 편집 상태를 확인하세요.");
    if(!this.pin && !state.hasSelection)throw Error("온편집에서 바꿀 부분을 선택한 뒤 다시 요청하세요.");
    const previous=this.pin;
    const pin=previous ?? await this.capture();
    try {
      await this.propose(pin,replacement,"플러그인 수정 제안",undefined,plugin);
    } catch(error) {
      if(!previous && this.pin===pin)await this.release();
      throw error;
    }
  }
  async propose(pin: Pin, replacement: string,place?:string,turn?:string,plugin?:string) {
    const binding = (await this.sync()).binding;
    requireSame(pin.snapshot.binding, binding);
    if (this.pin !== pin) throw Error("STALE_DOCUMENT");
    const { snapshot, read } = pin;
    if (
      !replacement.trim() ||
      [...replacement].length > 4000 ||
      replacement.split("\n").length !== read.text.split("\n").length
    )
      throw Error("수정안의 문단 수 또는 길이가 맞지 않습니다. 줄 수를 유지해 다시 요청하세요.");
    if (read.text === replacement) throw Error("수정안이 원문과 같습니다. 문서는 그대로입니다.");
    if(plugin)await this.call("plugin-pin",{
      binding,plugin,snapshot,hash:await hash(new TextEncoder().encode(replacement).buffer),
    });
    const proposal = await this.client.request(
      "previewEdits",
      {
        snapshotId: snapshot.snapshotId,
        targetId: snapshot.targetId,
        replacement,
      },
      { binding },
    ).catch((err:unknown)=>{
      if ((err as {code?:string}).code==="UNSUPPORTED_SELECTION") throw Error("edit_preview");
      throw err;
    });
    try {
      requireSame(binding, (await this.sync()).binding);
      if (
        proposal.before !== read.text ||
        proposal.after !== replacement ||
        proposal.sourceSha256 !== snapshot.sourceSha256 ||
        proposal.targetId !== snapshot.targetId ||
        proposal.formatDigest !== snapshot.formatDigest
      )
        throw Error("SOURCE_MISMATCH");
      const grant = await this.call<Grant>("review", { kind: "edit", binding, preview: proposal });
      if(plugin)grant.plugin=plugin;
      this.review = { kind: "edit", turn, binding, proposal, grant, place:place || pin.place || "선택 위치를 문서에서 확인하세요" };
      this.changed();
    } catch (err) {
      await this.client
        .request("discardProposal", { proposalId: proposal.proposalId }, { binding })
        .catch(() => {});
      throw err;
    }
  }
  async formContext(sections:FormScope, instance:string):Promise<FormContext> {
    const state=await this.sync(), binding=state.binding;
    if (!this.canFillForm || state.readonly || this.pendingSave || this.operation || this.review ||
        state.composition || instance!==binding.documentInstanceId) throw Error("form_stale");
    let scanId:string;
    try {
      const caps=this.caps as {notes?:string[]}|undefined;
      scanId=await scanForm(this.client,this.call.bind(this),binding,sections,
                           caps?.notes?.includes("form-cell-ranges-v1")===true);
    } catch(err) {
      if ((err as {code?:string}).code==="CONTENT_LIMIT_EXCEEDED") throw Error("form_too_large", {cause: err});
      throw err;
    }
    requireSame(binding,(await this.sync()).binding);
    return {mode:"form",sessionId:this.session.sessionId,binding,scanId,transfer:true};
  }
  invalidateForm(item:Extract<Review,{kind:"form"}>) {
    // An edited review is never eligible again, even if the user restores the old value.
    if (!item.grant) return item.invalidating ??= Promise.resolve();
    return item.invalidating ??= Promise.all([
      this.call("discard",{reviewId:item.grant.reviewId}),
      this.client.request("discardProposal",{proposalId:item.proposal.proposalId},{binding:item.binding}),
    ]).then(()=>{}).catch(()=>{ /* New previews supersede old grants on the server. */ });
  }
  async previewForm(binding:Binding, turn:string, values:FormValue[]|null=null) {
    if (!this.canFillForm || this.operation || this.pendingSave) throw Error("form_stale");
    requireSame(binding,(await this.sync()).binding);
    if (this.review?.kind==="form") await this.invalidateForm(this.review);
    const notes=(this.caps as {notes?:string[]}|undefined)?.notes;
    const item=await formProposal(this.client,this.call.bind(this),binding,turn,values,
      notes?.includes("form-layout-review-v1")===true,notes?.includes("form-review-lifecycle-v1")===true);
    if(!item.proposal) {
      requireSame(binding,(await this.sync()).binding);
      this.review={...item,binding};
      this.changed();
      return;
    }
    const {proposal}=item;
    try {
      requireSame(binding,(await this.sync()).binding);
      const grant=await this.call<Grant>("review",{kind:"form",binding,preview:proposal});
      requireSame(binding,(await this.sync()).binding);
      this.review={...item,binding,grant};
      this.changed();
    } catch(err) {
      await this.client.request("discardProposal",{proposalId:proposal.proposalId},{binding}).catch(()=>{});
      throw err;
    }
  }
  private createGrant(plan:Plan, binding:Binding, prepared:Prepared & {fileName?:string}) {
    if(this.canName && prepared.fileName!==plan.name)throw Error("editor_preview_mismatch");
    return this.call<Grant>("review", {
      kind: "create",
      operationId: plan.operationId,
      binding,
      preview: {
        candidateId: prepared.candidateId,
        bytesHash: prepared.bytesHash,
        previewDigest: prepared.previewDigest,
        replaceDirty: prepared.replaceDirty,
        destination: prepared.destination,
        expiresAt: prepared.expiresAt,
        layout: prepared.layout,
        warnings: prepared.warnings,
        ...(this.canName ? {fileName:prepared.fileName} : {}),
        // Host 1.0 appends the complete preview to its digest only for a grid.
        ...(prepared.blocks.some(b=>"grid" in b) ? {blocks:prepared.blocks} : {}),
      },
    });
  }
  async approve(location?:DraftLocation) {
    const item=this.review;
    if (item?.kind==="open" && item.plan.recovered) {
      if (!location) throw Error("저장 위치와 AI 검색 범위를 확인하세요.");
      item.location=location;
      try { return await this.commit(item); }
      catch(error){this.rejectStale(item.plan.recovered,error);throw error;}
    }
    return this.commit(item);
  }
  private creationProblem(item: Extract<Check,{kind:"create"}>, direct=false) {
    if (item.press && item.prepared.layout.overflow !== false) return "press_layout";
    if (!item.report) return;
    const page=onePageReview(item.report,item.prepared.layout,this.canFitPage && !item.fitUnavailable);
    if (page && ((!page.ok && (direct || !page.allowOriginal)) || (direct && page.adjusted))) return "report_one_page";
    const fit=reportFit(item.prepared,item.report.markdown);
    if (!fit.valid || item.prepared.layout.overflow !== false) return "report_fit";
    // A single page can still contain overlong bullets. Pause only the
    // automatic opening, leaving explicit approval and weekly rules intact.
    if (direct && (fit.needsReview || (item.report.onePage!=="summary" && fit.overLimit.length)))
      return "report_review";
  }
  private async commit(item:Review|undefined) {
    if (!item?.grant || this.operation) throw Error("PREVIEW_EXPIRED");
    const problem = item.kind==="create" && this.creationProblem(item);
    if (problem) throw Error(problem);
    const { binding, grant } = item;
    const current = await this.sync();
    requireSame(binding, current.binding);
    if (item.kind !== "edit" && item.kind !== "form" && (current.dirty || this.needsSave))
      throw Error("UNSAVED_CHANGES");
    if (item.kind==="form" && item.invalidating) throw Error("form_stale");
    const op = grant.operationId;
    if (grant.expiresAt <= Date.now()) throw Error("PREVIEW_EXPIRED");
    const approval = await this.call<Approval>("approve", { ...grant, binding, confirmed: true,
      ...(item.kind==="open"&&item.location ? {context:item.location} : {}) });
    this.review = undefined;
    this.operation = { id: op, check: item };
    if(item.kind==="edit"){
      this.pin=undefined;
      this.staleMode=undefined;
    }
    const options = { binding, operationId: op };
    try {
      switch (item.kind) {
        case "create":
          await this.client.request(
            "commitPreparedDocument",
            { candidateId: item.prepared.candidateId, approval },
            options,
          );
          break;
        case "open":
          await this.client.request(
            "openDocument",
            { ...item.plan.file, bytes: item.bytes, approval },
            options,
          );
          break;
        case "form":
        case "edit": {
          const result = await this.client.request(
            "applyProposal",
            { proposalId: item.proposal.proposalId, approval },
            options,
          );
          if (!result.applied) throw Error("수정 사항이 반영되지 않았습니다. 문서를 확인하세요.");
          break;
        }
      }
    } catch (e) {
      if ((e as { code: string }).code === "OUTCOME_UNKNOWN") return this.recover();
      this.operation = undefined;
      if (item.kind==="form" && (e as {code?:string}).code==="TRANSACTION_ROLLED_BACK")
        return this.rolledBack(item);
      await this.release();
      if (item.kind==="open" && item.plan.template && (e as {code?:string}).code==="UNSUPPORTED_UNSAFE_FILE")
        throw Error(explain(e) + " 업무공간에서 원본을 받거나 보도시점 배치만 사용하세요.", {cause: e});
      throw e;
    }
    await this.confirm(item);
  }
  private async rolledBack(item: Extract<Check,{kind:"form"}>) {
    // Only a confirmed rollback to the *same* working revision may retain a draft.
    // Never carry a grant, proposal or operation into the next review.
    const {binding,draft,turn,values,scanId}=item;
    requireSame(binding,(await this.sync()).binding);
    await this.client.request("discardProposal",{proposalId:item.proposal.proposalId},{binding});
    requireSame(binding,(await this.sync()).binding);
    this.review={kind:"form",binding,draft,turn,values,scanId,failure:{
      code:"TRANSACTION_ROLLED_BACK",targets:[],
      message:"일괄 적용에 실패해 편집기가 적용 전 상태로 되돌렸습니다.",
      hint:"작성값과 근거를 유지했습니다. 원본 배치와 적용 범위를 확인하세요.",
    }};
    this.changed();
  }
  private async confirm(item: Check) {
    const newest = await this.sync();
    if (item.kind === "edit" || item.kind === "form") {
      const a = newest.binding,
        b = item.binding;
      if (
        a.documentInstanceId !== b.documentInstanceId ||
        a.workingCopyId !== b.workingCopyId ||
        a.documentId !== b.documentId ||
        a.mutationRevision <= b.mutationRevision
      )
        throw Error("STALE_DOCUMENT");
      if(item.kind==="edit"&&item.turn)this.batch?.applied(item.turn,a);
      if(item.kind==="edit"&&item.turn&&this.batch?.turn!==item.turn)this.lastEdit={turn:item.turn,label:"적용됨",binding:a};
    } else {
      const dest = item.plan.destination;
      if (newest.binding.documentId !== dest.documentId || newest.binding.workingCopyId !== dest.workingCopyId)
        throw Error("STALE_DOCUMENT");
      await this.pause();
      this.written=undefined;
      this.backup=undefined;
      this.draftConfirmedAt="";
      this.edited=false;
      this.needsSave=item.kind==="open" && !!item.plan.recovered;
      if(item.kind==="open" && item.location)this.draftLocation=item.location;
      if(this.needsSave) this.written=newest.binding;
      this.batch=undefined;
      this.name = item.plan.name;
      this.copyNeedsOpen=false;
      this.versionBase = item.kind==="open" && !!item.plan.versionBase;
      this.emptyAt=item.kind==="create" && !item.turn && !item.grant.plugin ? newest.binding : undefined;
      this.sourceTurn = item.turn || undefined;
      this.createdPages = item.kind==="create" && (item.turn || item.grant.plugin) ? item.prepared.layout.pageCount : undefined;
      this.templateCopy = item.kind==="open" && !!item.plan.template;
      this.sourceHash=item.kind==="open" && item.plan.versionBase ? item.plan.file.sha256 : undefined;
      this.source = item.kind === "open" && !item.plan.reading && !this.templateCopy ?
        (item.plan.recovered ? item.plan.recovered.source ?? undefined : dest.hostVersion) : undefined;
      this.openedFile = item.kind==="open" && !item.plan.reading && !this.templateCopy && !item.plan.recovered ?
        {name:item.plan.file.fileName ?? this.name,version:item.plan.sourceEdition} : undefined;
      if (item.kind==="open" && item.plan.file.scope==="readonly") {
        if (!newest.readonly) throw Error("제출본을 읽기 전용으로 열지 못했습니다.");
      } else await this.watch();
    }
    this.operation = undefined;
    this.staleMode = undefined;
    this.clearSelection();
    this.message =
      item.kind === "form" ? "서식 " + item.values.length + "건을 한 번에 적용했습니다. " +
        (item.values.length<item.draft.items.length ? "선택 제외 "+(item.draft.items.length-item.values.length)+"건은 그대로입니다. " : "") +
        (item.draft.holds.length ? retained(item.draft.holds).summary+". " : "") +
        "저장하면 새 판본이 남습니다."
      : item.kind === "edit"
        ? "문서에 반영했습니다. 업무공간에 저장하려면 저장을 누르세요."
        : item.kind === "open"
          ? this.needsSave ? "" : this.templateCopy ? "서식 사본을 열었습니다. 저장하면 새 HWPX로 등록됩니다." : item.plan.file.format==="hwp" ? "HWP 원본은 유지됩니다. 저장하면 새 HWPX 파일이 생깁니다." : "저장한 원본을 열었습니다."
          : this.createdPages ? `새 문서를 만들었습니다 · ${this.createdPages}쪽` : "새 문서를 만들었습니다.";
    this.noticeInDetails = item.kind==="create" || item.kind==="edit" ||
      (item.kind==="open" && !this.templateCopy && item.plan.file.format==="hwpx");
  }
  async recover() {
    const unknown = this.operation;
    if (!unknown) return;
    const op = await this.client.request("getOperation", { operationId: unknown.id });
    if ("status" in op && op.status === "pending") {
      this.message = "아직 처리 중입니다. 잠시 후 결과를 확인하세요.";
      return;
    }
    if (op.receipt?.ok && (!["edit","form"].includes(unknown.check.kind) || op.receipt.result.applied))
      return this.confirm(unknown.check);
    this.operation = undefined;
    if (unknown.check.kind==="form" && op.receipt && !op.receipt.ok && op.receipt.error.code==="TRANSACTION_ROLLED_BACK")
      return this.rolledBack(unknown.check);
    await this.release();
    throw Error(op.receipt && !op.receipt.ok ? op.receipt.error.code : "문서 적용이 취소되었습니다.");
  }
  async history(method: "undo" | "redo", expectedTurn?:string) {
    const { binding } = await this.sync();
    const last=this.lastEdit;
    if(expectedTurn && (last?.turn!==expectedTurn || last.label==="실행 취소됨")) throw Error("STALE_DOCUMENT");
    const result = await this.client.request(method, {}, { binding });
    const current=await this.sync();
    // Only follow the immediately adjacent undo/redo of this exact edit.
    if(last&&result.changed&&current.binding.documentInstanceId===binding.documentInstanceId&&
        current.binding.mutationRevision===binding.mutationRevision+1&&
        (method==="redo")===(last.label==="실행 취소됨")){
      this.lastEdit={turn:last.turn,binding:current.binding,label:method==="undo"?"실행 취소됨":"다시 적용됨"};
    }
    this.clearSelection();
    this.message = result.changed
      ? method === "undo"
        ? "실행을 취소했습니다."
        : "다시 실행했습니다."
      : "변경 사항이 없습니다.";
  }
  async export(purpose: "snapshot" | "download" = "snapshot"): Promise<Export> {
    const previous=this.state?.binding;
    if (!previous) throw Error("STALE_DOCUMENT");
    if (this.unusedExport) await this.releaseExport(this.unusedExport);
    const prepare = async (from:Binding) => {
      const state=await exportState(from,()=>this.sync());
      if(state.composition)throw Error("COMPOSITION_IN_PROGRESS");
      return state.binding;
    };
    const request = (binding:Binding) => this.client.request("exportDocument", {format:"hwpx"}, {binding});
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
      await this.releaseExport(result);
      throw Error("editor_export");
    }
    return result;
  }
  async releaseExport({ exportId, binding: old, sha256, exportRevision }: ExportRef, delivered=false) {
    // Preserve the ticket only, never the file bytes. Retry BUSY on the next export.
    this.unusedExport = { exportId, binding: old, sha256, exportRevision };
    try {
      await releaseHandle(this.client,old,exportId);
    } catch (error) {
      // Continued typing can outlast the cleanup window. Keep this ticket for
      // the next export; a genuine denial must always reach the user.
      if (delivered && errorCode(error)==="EDIT_MOVED") return;
      throw error;
    }
    this.unusedExport = undefined;
  }
  async save(fileName?: string, keepHistory=false,destination?:{workspace:string;shared:boolean}): Promise<Saved> {
    this.saving=fileName && this.versionBase && !keepHistory && fileName!==this.name ? "사본을 저장하고 있습니다." : "저장하고 있습니다.";
    this.changed();
    try { return await this.saveWorkingCopy(fileName,keepHistory,destination); }
    finally { this.saving=undefined;this.changed(); }
  }
  private async saveWorkingCopy(fileName?: string, keepHistory=false,destination?:{workspace:string;shared:boolean}): Promise<Saved> {
    // Do not let a background export consume the receipt for the manual save.
    await this.pause();
    const previous=this.source, name=this.name, binding=this.state?.binding;
    try {
      const saved=await this.saveEdition(fileName,keepHistory,destination);
      this.failedSave=undefined;
      // acknowledgeSave only advances hostVersion. A separate file needs its
      // own canonical document ID, working copy and title from a guarded open.
      if(previous && previous!==saved.hostVersion && name!==saved.name && saved.version===1 && !keepHistory && !this.closed){
        this.copyNeedsOpen=true;
        if(!this.unsaved){
          try{
            await this.prepare({id:saved.hostVersion,name:saved.name,openDirect:true},saved);
            if(!this.copyNeedsOpen)this.message="“"+saved.name+"” 사본을 저장하고 열었습니다.";
          }catch{
            // Preserve any input that arrived between the receipt and open.
          }
        }
        if(this.copyNeedsOpen)this.message="사본은 저장됐습니다. 현재 입력을 보관한 뒤 업무공간에서 사본을 다시 열어 주세요.";
      }
      return saved;
    } catch(error){
      if(binding && !this.closed)this.failedSave={binding,message:explain(error)};
      throw error;
    } finally {
      if (!this.pendingSave && !this.writer && !this.operation) await this.watch();
    }
  }
  private async saveEdition(fileName?: string, keepHistory=false,destination?:{workspace:string;shared:boolean}): Promise<Saved> {
    if (this.pendingSave) return this.checkSave(this.pendingSave);
    const x = await this.export();
    const { bytes, exportId, binding, sha256, exportRevision, byteLength } = x;
    if (byteLength > 30 * 1024 * 1024) {
      await this.releaseExport(x);
      throw Error("editor_size");
    }
    const meta = { sessionId: this.session.sessionId, exportId, binding, sha256, exportRevision, byteLength, fileName, destination,
      ...(this.canName?{namedReceipt:true}:{}),keepHistory:keepHistory||undefined,
      context:this.session.checkpoints ? this.draftLocation : undefined };
    this.pendingSave = { exportId, binding, sha256, exportRevision };
    let response: Response;
    try {
      response = await fetch(this.auth.apiRoot + "/onedit/save", {
        method: "POST",
        body: bytes,
        cache: "no-store",
        redirect: "error",
        headers: {
          ...this.auth.headers,
          "Content-Type": "application/octet-stream",
          "X-Onedit-Export": JSON.stringify(meta).replace(/[\u0080-\uffff]/g, c => "\\u" + c.charCodeAt(0).toString(16).padStart(4,"0")),
        },
      });
    } catch {
      return this.checkSave(this.pendingSave);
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
      if (!rejected) return this.checkSave(this.pendingSave);
      const recovery=problem?.recovery;
      if(detail==="editor_private_recovery" && recovery?.chat===this.chat && recovery.originalName &&
         recovery.source===this.source && recovery.slot && recovery.version && !recovery.base)
        this.backup={item:recovery,binding};
      this.pendingSave = undefined;
      await this.releaseExport(x);
      throw Error(detail);
    }
    const saved: Saved | undefined = await response.json().catch(() => undefined);
    if (response.status !== 200 || saved?.sha256 !== sha256 || !saved.hostVersion || !saved.proof)
      return this.checkSave(this.pendingSave);
    return this.ack(meta, saved);
  }
  private async checkSave(ref: ExportRef) {
    const { exportId, binding, sha256 } = ref;
    return this.ack(ref, await this.call<Saved>("save-state", { exportId, binding, sha256 }));
  }
  private async ack({ exportId, binding, sha256, exportRevision }: ExportRef, saved: Saved) {
    if (saved.sha256 !== sha256) throw Error("editor_export");
    try {
      const live = await this.sync();
      if (live.binding.documentInstanceId !== binding.documentInstanceId) throw Error("STALE_DOCUMENT");
      if (saved.hostVersion===binding.hostVersion && saved.hostVersion===this.source &&
          saved.name===this.name && this.sourceHash===sha256 && this.versionBase && !this.needsSave) {
        // The server verified an unchanged formal file. An SDK save ack
        // must advance hostVersion, so just release and let watch() compare.
        await this.releaseExport({exportId,binding,sha256,exportRevision});
        this.pendingSave=undefined;
        this.message=same(live.binding,binding) ? "저장본과 같아 새 판본을 만들지 않았습니다." :
          "저장 중 추가한 변경은 아직 저장되지 않았습니다.";
        return saved;
      }
      const named=this.canName && same(live.binding,binding);
      if (this.canName && !named) {
        // Confirm the saved revision only. Never apply an old title to a
        // later edit or reuse a proof that includes a different set of fields.
        const verified=await this.call<Saved>("save-state",{exportId,binding,sha256,advanced:true});
        if(verified.hostVersion!==saved.hostVersion || verified.sha256!==sha256 ||
          verified.name!==saved.name || verified.version!==saved.version)throw Error("editor_export");
        saved=verified;
      }
      try {
        const ack = await this.client.request(
          "acknowledgeSave",
          { exportId, sha256, hostVersion: saved.hostVersion, proof: saved.proof,
            ...(named?{fileName:saved.name}:{}) },
          { binding: live.binding },
        );
        if (ack.savedRevision !== exportRevision) throw Error("STALE_DOCUMENT");
      } catch (err) {
        if ((err as { code?: string }).code !== "TIMEOUT") throw err;
        // The iframe may have confirmed the save before its response was lost.
      }
      const after = await this.sync();
      if (
        after.binding.hostVersion !== saved.hostVersion ||
        after.binding.documentInstanceId !== binding.documentInstanceId ||
        after.binding.mutationRevision < exportRevision
      )
        throw Error("STALE_DOCUMENT");
      this.pendingSave = undefined;
      this.source = saved.hostVersion;
      this.sourceHash = saved.sha256;
      this.needsSave=false;
      this.backup=undefined;
      this.draftIssue="";
      this.written=undefined;
      this.draftConfirmedAt="";
      this.templateCopy = false;
      this.name = saved.name;
      this.openedFile = {name:saved.name,version:saved.version};
      this.versionBase = !!this.session.checkpoints;
      this.clearSelection();
      this.message = after.dirty
        ? "저장 중 추가한 변경은 아직 저장되지 않았습니다."
        : "업무공간에 “" + saved.name + "” 파일을 저장했습니다.";
      this.noticeInDetails = !after.dirty;
    } catch {
      throw Error(
        "업무공간에 저장됐으나 편집기 확인에 실패했습니다. 현재 변경 내용을 보관하고 저장본을 확인하세요.",
      );
    }
    return saved;
  }
  async currentFile(): Promise<ModelSelection> {
    if (this.needsSave) throw Error("UNSAVED_CHANGES");
    const { dirty, binding } = await this.sync();
    if (
      !this.source ||
      dirty ||
      binding.hostVersion !== this.source ||
      !this.name.toLowerCase().endsWith(".hwpx")
    )
      throw Error("문서의 현재 판본을 저장하고 다시 참조하세요.");
    return { mode: "file", binding, sessionId: this.session.sessionId };
  }
}
