import {RevisionText} from "./RevisionText";
import {connectionError,connectionTimedOut,LiveTiming} from "./liveTiming";
import {LiveEditorFrame} from "./LiveEditorFrame";
import {editorSandbox} from "./editorFrame";
import {watchLiveFrame} from "./liveFrame";
import {accessChanged} from "./accessChange";
import {announceLiveTab,listenForLeave} from "./liveTab";
import {traceId,measureOps,diagnostics} from "./operations";
import {MemoPicker,BatchDialog} from "./MemoPicker";
import {MemoBatch,memoPayload,memoOptions,selectMemo,supportsMemos,type MemoChoice} from "./onedit";
import {EditorStatus} from "./EditorStatus";
import {SubmissionBar,type CollectionInfo,type LiveSync,type SavedPoint,type SubmissionSession} from "./Submission";
import {watchSelection,type SelectionGate} from "./selectionStatus";
import * as sdk from "onedit-live-sdk";
import {useEditorFocus,useHostSave} from "./useHostSave";
import {useLayoutEffect,useRef,useState} from "react";
import {flushSync} from "react-dom";
import type {OneditHostClient,State,Proposal,Approval,Capabilities} from "onedit-live-sdk";
import {request, type TeamClient, type PanelTarget} from "./Teams";
import {Icon,Modal} from "./ui";
import {same, type Editor, type Pin} from "./onedit";

type Live = {
  documentId:string; room:string; role:"viewer"|"editor"; actor:string;
  generation:number; edition:number; revision:number; head:number; pending:number;
  status:"connecting"|"online"|"reconnecting"|"revoked"|"ended"|"restored"|"error";
  sync?:LiveSync;
  peers:{actor:string;name:string;cursor:boolean}[];
};
type Admission = Pick<Live,"role"|"room"|"edition"> & {
  collection?:CollectionInfo;
  canCopySaved?:boolean; canFinalize?:boolean; previousOperation?:string; savedPoint?:number; savedRevision?:number;
  previousApply?:"committed"|"unknown";
  generation:string;linkGeneration:number;ticket:string;sessionProof:string;
};
type Change = {proposal:Proposal;operationId:string;turn:string;renewed:boolean};
const labels = {connecting:"연결 중",online:"동기화됨",reconnecting:"동기화 확인 중 · 재연결 중",revoked:"권한 변경",ended:"공동편집 종료",restored:"버전 변경",error:"연결 끊김"};
const staleMessage="문서 또는 선택이 바뀌었습니다. 최신 원문을 다시 선택해 주세요.";
function checkText(text:string,rich:boolean,original?:string){
  if(original===text)throw Error("선택한 원문과 수정안이 같습니다. 다른 변경을 요청하세요.");
  if(rich){
    const lines=text.split("\n");
    if(lines.length>64||Array.from(text).length>4000||text.includes("\r")||lines.some(l=>!l.trim()))
      throw Error("빈 문단 없이 본문이나 한 셀 안에서 64문단·4,000자 이내로 다시 시도하세요.");
    if(original!==undefined && lines.length!==original.split("\n").length)
      throw Error("수정안의 문단 수가 달라 적용하지 않았습니다. 기존 문단 수를 유지해 다시 요청하세요.");
  }else if(!text.trim()||/[\r\n]/.test(text)||Array.from(text).length>1024)
    throw Error("공동편집은 한 문단 안에서 1,024자까지 수정할 수 있습니다. 범위를 줄여 다시 시도하세요.");
}
function detail(e:unknown,rich:boolean){
  const code = (e as {code?:string})?.code;
  if(code==="UNSUPPORTED_SELECTION"||code==="EMPTY_SELECTION")
    return rich?"빈 문단·개체·중첩표를 제외하고 본문 또는 한 셀 안의 글을 선택해 주세요.":"본문이나 한 셀에서 같은 서식의 한 문단 안을 선택해 주세요.";
  if(code==="BUSY")return "한글 입력과 동기화가 끝난 뒤 다시 시도해 주세요.";
  if(code==="INVALID_APPROVAL")return "승인이 만료되었습니다. 최신 문안을 다시 검토해 주세요.";
  if(!code && e instanceof Error && /[가-힣]/.test(e.message))return e.message;
  return staleMessage;
}

// This object belongs to one mounted iframe. No credential or selection is persisted in the browser.
export class SharedEditor {
  readonly sessionId=crypto.randomUUID();
  readonly path:string;
  private client?:OneditHostClient;
  readonly timing:LiveTiming;
  private joined=false;
  private loaded=false;
  get blankFinished(){return this.loaded||this.closing||this.expired||!!this.error;}
  private admissionRequest?:Promise<Admission|undefined>;
  stage="편집기 준비 중";
  private since=performance.now();
  private endMetrics?:ReturnType<typeof diagnostics>;
  private startedAt=this.since;
  private connectingHost=false;
  private lastSample=0;
  private pendingSince=0;
  private advance(next:string){
    const now=performance.now();
    performance.measure("공동편집 · "+this.stage,{start:this.since,end:now});
    this.since=now;
    this.stage=next;
    this.redraw();
  }
  private admission?:Pick<Admission,"room"|"role"|"generation"|"edition"|"linkGeneration">;
  private version:string;
  private savedNumber:number;
  private readingCheckpoint=false;
  private markSaved(r:SavedPoint){
    this.version=r.source;
    this.savedNumber=r.number;
    this.checkpoint={number:r.number,point:r.point,revision:r.revision};
  }
  async refreshCheckpoint(){
    const live=this.live, saved=this.checkpoint;
    if(!live || !this.ready || this.busy || this.readingCheckpoint || document.hidden ||
       (saved && live.head===saved.point && live.revision===saved.revision))return;
    const base=this.version;
    this.readingCheckpoint=true;
    try{
      const r=await this.rpc("checkpoint");
      if(!r.source || this.closing || this.ended || this.busy || this.version!==base ||
         r.number<this.savedNumber || (r.number===this.savedNumber && saved))return;
      this.markSaved(r);
      this.redraw();
    }catch{ /* Keep the last confirmed version. A refresh never performs a write. */ }
    finally{this.readingCheckpoint=false;}
  }
  private checkpoint?:{point:number;revision:number;number:number};
  get synchronizedSave(){
    const s=this.checkpoint, live=this.live;
    return !!s&&this.ready&&!this.leaveBlocked&&!this.unknown&&!this.previousOperation&&
      live?.head===s.point&&live.revision===s.revision;
  }
  get savedVersion(){return this.savedNumber;}
  get versionStatus(){
    const saved=this.checkpoint, live=this.live;
    if(!live||this.ended||!this.target.extended||this.leaveBlocked)return "";
    if(!saved)return "마지막 저장본 v"+this.savedNumber;
    const changed=this.pending||live.head!==saved.point||live.revision!==saved.revision;
    return changed ? "마지막 저장본 v"+saved.number+" · 이후 변경 있음" : "정식 저장본 v"+saved.number+" 저장됨";
  }
  private head?:number;
  get changedSinceSelection(){return !!this.pin && this.head!==this.live?.head;}
  private stale=false;
  live?:Live;
  busy=false;
  closing=false;
  error="";
  notice="";
  selectionHint=false;
  selection?:SelectionGate;
  canEdit=false;
  rich=false;
  memoEnabled=false;
  reviewMemos=false;
  get memoClient(){return this.memoEnabled&&this.canEdit?this.client:undefined;}
  hostOpen=false;
  get printAllowed(){return !!(this.target.hostOpen&&this.target.allowPrint&&!this.target.downgraded);}
  submission?:SubmissionSession;
  canCopySaved=false;
  canSave=false;
  canFinalize=false;
  previousOperation?:string;
  batch?:MemoBatch;
  pin?:Pin;
  review?:Change;
  unknown?:{pin:Pin;review:Change};
  constructor(readonly target:PanelTarget,private access:TeamClient,private redraw:()=>void,clickedAt=performance.now()){
    this.access={...access,onExpired:()=>this.expire(),headers:{...access.headers,"X-Galpi-Trace":traceId()}};
    this.timing=new LiveTiming(clickedAt,values=>measureOps(this.access.headers,"live.startup",{
      ...values,entryRole:target.owner?1:2,
    }));
    this.reviewMemos=!!target.reviewMemos;
    this.path="/"+target.team+"/docs/"+target.doc.id;
    this.version=target.doc.head;
    this.savedNumber=target.doc.number;
  }
  get trace(){return this.access.headers["X-Galpi-Trace"];}
  get account(){return this.access.headers["X-Galpi-Workspace"];}
  refresh(){this.redraw();}
  get ended(){return !!this.live && ["ended","revoked","restored"].includes(this.live.status);}
  composing=false;
  get pending(){return this.composing||!!this.live?.pending;}
  get backupNeeded(){
    return this.target.liveSync && (this.pending || !!this.live?.sync?.parked);
  }
  get syncMessage(){
    const sync=this.live?.sync;
    if(this.ended&&this.backupNeeded)return "미반영 입력이 있습니다. 편집기에서 입력 백업을 받은 뒤 닫으세요.";
    if(sync?.reviewRequired)return "편집 내용 확인 필요";
    if(sync?.recoveryPending)return "임시본 선택 필요";
    if(this.pending){
      const detail=sync && [sync.queued && "전송 대기 "+sync.queued,sync.awaitingAck && "응답 대기 "+sync.awaitingAck,
        sync.receiving && "반영 대기 "+sync.receiving].filter(Boolean).join(" · ");
      const prefix=this.live?.status==="reconnecting"?"재연결 중":"입력 동기화 중";
      return detail?prefix+" · "+detail:prefix;
    }
    return sync?.parked?"미반영 문구 "+sync.parked+"건 · 입력 백업 가능":"";
  }
  async asViewer(){
    if(this.live?.status!=="revoked"||this.live.role!=="editor"||this.backupNeeded||this.pending||this.unknown||this.previousOperation||this.closing)return;
    const {team,doc}=this.target;
    const data=await request(this.access,"/"+team+"?focus="+doc.id).catch(()=>null);
    const current=data?.docs?.[0];
    if(this.closing||!data?.panel||!["read","view"].includes(data.role)||
       current?.id!==doc.id||current.generation!==this.admission?.generation)return;
    return new SharedEditor({...data.panel,team,doc:current,downgraded:true},this.access,this.redraw);
  }
  expired=false;
  private canStop=false;
  private stopping=false;
  stopNotice="";
  private async suspend(){
    const client=this.client as (OneditHostClient & {suspendLive?:(reason:"auth-expired")=>Promise<{
      queued:number;awaitingAck:number;parked:number;backup:string;reviewRequired:boolean;composing:boolean;
    }>})|undefined;
    if(!this.canStop||!client?.suspendLive||this.stopping)return;
    this.stopping=true;
    this.stopNotice="전송 중지 확인 중";
    try{
      const r=await client.suspendLive("auth-expired");
      this.stopNotice="전송 중지 · 대기 "+r.queued+" · 응답 미확정 "+r.awaitingAck+" · 별도 보관 "+r.parked+
        (r.composing?" · 조합 중":"")+(r.reviewRequired?" · 검토 필요":"")+
        (r.backup==="saved"?" · 이 기기에 임시 보관됨":r.backup==="empty"?" · 백업 대상 없음":" · 백업 미확인, 창을 유지하세요");
    }catch{this.stopNotice="전송 중지와 백업을 확인하지 못했습니다. 창을 유지하세요.";}
    finally{this.redraw();}
  }
  expire(){
    if(this.closing||this.expired)return;
    this.timing.finish("error");
    this.expired=true;
    this.admissionRequest=undefined;
    this.selection?.close();
    void this.suspend();
    accessChanged();
    this.redraw();
  }
  get ready(){return !this.expired&&!this.composing && !this.closing && this.live?.status==="online" && !this.live.pending;}
  get deadline(){
    return this.pin && Math.min(this.pin.snapshot.expiresAt,this.review?.proposal.expiresAt??Infinity);
  }
  get invalid(){return !!this.pin && (!this.ready||this.stale||this.deadline!<=Date.now());}
  private rpc(action:string,fields:object={}){
    return request(this.access,this.path+"/panel/"+action,"POST",{sessionId:this.sessionId,...fields});
  }
  private matches(pin:Pin,state:State){
    const original=pin.snapshot.binding;
    // The live engine revalidates the original paragraph range. Only the revision may move.
    return same(original,this.rich&&!pin.memo?{...state.binding,mutationRevision:original.mutationRevision}:state.binding);
  }
  private panelView(){
    const live=this.live;
    if(!live || live.status!=="online" || this.pin || this.batch || this.unknown || this.review)return;
    // Keep the exact version for save, exit and selection validation. A peer's
    // next character rarely changes the visible host controls or the chat.
    return JSON.stringify([live.peers,live.pending,live.sync,this.composing,this.stage,
      this.error,this.notice,this.selectionHint,this.leaveBlocked,this.versionStatus]);
  }
  private update(state:State & {live?:Live}){
    if(this.closing||this.ended)return;
    const before=this.panelView();
    const v=state.live, a=this.admission;
    if(!v || !a || a.room!==v.room || v.documentId!==this.target.doc.id || v.role!==a.role ||
       v.generation!==a.linkGeneration || v.edition!==a.edition){
      this.live=undefined;
      this.timing.finish("error");
      this.error="공동 작업본이 바뀌었습니다. 창을 닫고 다시 열어 주세요.";
      this.client?.close();
    }else{
      if(v.status==="revoked"||v.status==="error")this.timing.finish("error");
      if(v.status==="revoked"&&this.live?.status!=="revoked")
        accessChanged();
      if(v.status==="online" && this.stage==="동기화 연결 중")this.advance("동기화됨");
      if(state.hasSelection||v.pending||v.revision!==this.live?.revision||v.status!=="online")this.selectionHint=false;
      if(v.head!==this.live?.head||v.status!=="online")this.notice="";
      if (!v.pending && !state.composition) this.leaveBlocked=false;
      this.composing=!!state.composition;
      const now=performance.now();
      if(v.status==="online" && !this.lastSample){
        this.lastSample=now;
        this.timing.start("displayMs");
        measureOps(this.access.headers,"live.enter",{durationMs:now-this.startedAt,peers:v.peers.length});
      }
      if(this.live?.status==="online" && ["reconnecting","error","revoked"].includes(v.status))
        measureOps(this.access.headers,"live.drop",{pending:v.pending});
      if(v.pending && !this.pendingSince)this.pendingSince=now;
      const elapsed=this.pendingSince?now-this.pendingSince:0;
      const slow=!v.pending && elapsed>=2000;
      if(slow || (this.lastSample && now-this.lastSample>=30000)){
        this.lastSample=now;
        measureOps(this.access.headers,slow?"live.slow":"live.sync",{durationMs:elapsed,
          peers:v.peers.length,pending:v.pending,queued:v.sync?.queued??0,awaitingAck:v.sync?.awaitingAck??0,
          receiving:v.sync?.receiving??0,parked:v.sync?.parked??0});
      }
      if(!v.pending)this.pendingSince=0;
      this.live=v;
      if(this.ended){
        this.error="";
        this.review=undefined;
        this.pin=undefined;
      }
    }
    if(!this.ended && this.pin && (!this.live || (!this.rich&&(!this.ready||this.live.head!==this.head)) || !this.matches(this.pin,state))){
      this.stale=true;
      this.error="공동 문서가 변경됐습니다. 최신 원문을 다시 선택해 주세요.";
    }
    if(before===undefined || before!==this.panelView())this.redraw();
  }
  private async job(fn:()=>Promise<void>){
    if(this.busy||this.closing)return;
    this.busy=true;this.error="";this.notice="";this.selectionHint=false;this.redraw();
    try{await fn();}
    catch(e){
      if(this.connectingHost&&!this.live)this.timing.sdkFailure(e);
      if(!this.live&&this.loaded&&connectionTimedOut(e)){
        this.timing.finish("timeout");
        this.error="공동 문서 연결 시간이 초과됐습니다. 다시 연결해 주세요.";
      }else if(this.connectingHost&&!this.client){
        this.error=connectionError(e);
      }else if((e as {code?:string})?.code==="NO_SELECTION")this.selectionHint=true;
      else this.error=detail(e,this.rich);
    }
    finally{this.busy=false;if(!this.closing)this.redraw();}
  }
  // Only a mounted, explicitly opened document can start an admission. A
  // speculative frame must never create a room or take another tab's seat.
  // Keep one request through a retry of the *blank* frame. Redemption and
  // the SDK handshake still require that frame's authenticated ready signal.
  prepareAdmission(){
    if(this.loaded||this.admissionRequest||this.closing||this.expired||this.error)return;
    const start=performance.now();
    this.admissionRequest=this.rpc("join",{base:this.version}).then((grant:Admission)=>{
      performance.measure("공동편집 · 입장 처리",{start,end:performance.now()});
      this.timing.grant();
      this.joined=true;
      if(this.closing||this.expired||this.error){
        void this.release();
        return;
      }
      return grant;
    },error=>{
      const message=detail(error,this.rich);
      this.startupFailure(message===staleMessage?"공동편집 연결에 실패했습니다. 잠시 후 다시 시도해 주세요.":message,false,"admissionMs");
      return undefined;
    });
  }
  startupFailure(message:string,timeout=false,stage:"frameMs"|"admissionMs"="frameMs"){
    this.timing.finish(timeout?"timeout":"error",stage);
    this.admissionRequest=undefined;
    if(!this.closing&&!this.expired&&!this.error){
      this.error=message;
      this.redraw();
    }
    void this.release();
  }
  async connect(frame:HTMLIFrameElement){
    if(this.loaded||this.error||this.closing||this.expired||!this.admissionRequest)return;
    this.timing.blankReady();
    const pending=this.admissionRequest;
    this.admissionRequest=undefined;
    this.loaded=true;
    // A preloaded frame can beat a slow room start. Keep Close available
    // until the grant actually arrives and we begin redeeming its ticket.
    this.advance("입장 권한 확인 중");
    const grant=await pending;
    if(!grant)return;
    if(this.closing||this.expired||!frame.isConnected)return this.release();
    await this.job(async()=>{
      const {origin,phase}=this.target;
      const {ticket,sessionProof,...info}=grant;
      this.admission=info;
      if(info.savedPoint!=null&&info.savedRevision!=null)
        this.checkpoint={point:info.savedPoint,revision:info.savedRevision,number:this.target.doc.number};
      this.canFinalize=!!info.canFinalize;
      this.previousOperation=info.previousOperation;
      this.timing.start("ticketMs");
      this.advance("공동 문서 여는 중");
      const res=await fetch(origin+"/link/open",{method:"POST",credentials:"include",redirect:"error",body:new URLSearchParams({ticket})});
      if(!res.ok)throw Error("공동편집에 입장할 수 없습니다. 다시 열어 주세요.");
      if(this.closing||this.expired||!frame.isConnected)return this.release();
      this.timing.start("bridgeMs");
      this.advance("편집기 연결 중");
      // Same target and message queue as the SDK handshake. No document,
      // identity, ticket or guest credentials travel with this host signal.
      frame.contentWindow?.postMessage({type:"galpi-live-admitted"},origin);
      this.connectingHost=true;
      const {client}=await sdk.OneditHostClient.connect(frame,origin,{
        ...(this.printAllowed&&info.role==="editor"?{print:true}:{}),
        ...memoOptions(),
        ...(this.target.liveSync?{liveSync:true}:{}),
        sessionProof,sessionId:this.sessionId,permissions:info.role==="editor"?["read","edit"]:["read"]
      });
      if(this.closing)return client.close();
      this.client=client;
      const caps:Capabilities=await client.request("getCapabilities",{});
      if(!caps.notes.includes("live-embed-v1")||!caps.notes.includes("live-"+info.role+"-v1")||
         !caps.methods.includes("getState"))throw Error("이 편집기는 공동 작업을 지원하지 않습니다.");
      this.canStop=(caps.notes as readonly string[]).includes("suspend-live-v1");
      if(this.expired){void this.suspend();return;}
      this.endMetrics=diagnostics(client,caps.notes,this.access.headers);
      this.memoEnabled=supportsMemos(caps);
      this.hostOpen=!!this.target.hostOpen&&caps.notes.includes("host-open-request-v1");
      this.rich=!!this.target.rich && caps.notes.includes("live-rich-selection-v1") && caps.notes.includes("live-paragraph-rebase-v1");
      this.canEdit=phase>=2 && (!this.target.rich||this.rich) && info.role==="editor" && caps.notes.includes("live-selection-v1")
        && caps.notes.includes("live-apply-v1") && ["captureSelection","readSelection","releaseSnapshot","previewEdits",
          "applyProposal","discardProposal","getOperation"].every(m=>caps.methods.some(x=>x===m));
      this.canSave=phase>=3 && info.role==="editor" && caps.notes.includes("live-server-export-v1");
      this.canCopySaved=this.canSave && !!info.canCopySaved && !info.collection;
      if(info.collection&&this.canSave){
        this.submission={
          collection:info.collection,sessionId:this.sessionId,client,access:this.access,
          url:this.access.apiRoot+"/teams"+this.path+"/submission",
          lock:busy=>{this.busy=busy;this.redraw();},
          saved:r=>this.markSaved(r)
        };
      }
      this.timing.start("syncMs");
      this.advance("동기화 연결 중");
      client.subscribe(event=>{if(event.state)this.update(event.state);});
      this.update(await client.request("getState",{}));
      if(this.canEdit&&!this.closing&&!this.expired)this.selection=watchSelection(client,caps,this.redraw);
      if(info.previousApply)this.notice=info.previousApply==="committed"?"이전 수정이 반영됐습니다.":"이전 수정의 반영 여부가 불확실합니다. 최신 문서와 이력을 확인해 주세요.";
    });
    this.connectingHost=false;
    if(this.error&&!this.live){
      this.timing.finish("error");
      if(this.error===staleMessage)this.error="공동편집 연결에 실패했습니다. 잠시 후 다시 시도해 주세요.";
      this.client?.close();await this.release();this.redraw();
    }
  }
  async downloadSavedCopy(source:string,number:number){
    if(!this.ready||!this.canCopySaved||this.ended)return;
    await this.job(async()=>{
      const blob=await request(this.access,this.path+"/"+source+"/download");
      if(this.ended||this.closing||!blob.size)throw Error("공유 문서를 다시 열어 주세요.");
      const link=document.createElement("a");
      link.href=URL.createObjectURL(blob);
      link.download=this.target.doc.name.replace(/\.hwpx$/i,"")+" 사본 v"+number+".hwpx";
      document.body.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    });
  }
  get savedSource(){return this.version;}
  async lockForReturn(){
    if(!this.client||this.busy||this.review||this.unknown||this.previousOperation||this.checkingExit)throw Error(staleMessage);
    const state=await this.client.request("getState",{});
    this.update(state);
    if(!this.ready||this.live?.sync?.parked!==0||this.busy||this.review||this.unknown||this.checkingExit)throw Error(staleMessage);
    flushSync(()=>{this.checkingExit=true;this.refresh();});
    return state.binding;
  }
  async verifyReturn(binding:State["binding"]){
    if(!this.client||!this.checkingExit)throw Error(staleMessage);
    const state=await this.client.request("getState",{});
    this.update(state);
    if(!same(binding,state.binding)||!this.ready||this.backupNeeded||this.unknown||this.previousOperation)throw Error(staleMessage);
  }
  async transferView(from:Editor, lock:()=>void, reverse?:State["binding"]){
    const version=this.version;
    const initial=await from.sync();
    const source=initial.binding;
    const stop=()=>Error("공동편집 전환을 중단했습니다. 개인 문서의 저장 상태와 공동편집 연결을 확인해 주세요.");
    const guard=(s:State)=>{
      if(from.closed||this.closing||s.composition||s.dirty||from.unsaved||from.pendingSave||
         from.review||from.operation||from.source!==version||source.hostVersion!==version||
         !same(s.binding,source))throw stop();
    };
    guard(initial);
    lock();
    guard(await from.sync());
    const until=performance.now()+25000;
    while(!this.ready||this.busy){
      // The SDK applies its own admission, verified document-load and request
      // deadlines. Do not abandon a valid connection mid-handshake. Keep the
      // original cap on stalled preparation, and honor cancellation throughout.
      if(this.error||this.closing||this.expired||this.ended||from.closed||
        (!this.connectingHost&&performance.now()>until))throw stop();
      await new Promise(resolve=>setTimeout(resolve,40));
    }
    const to=this.client!;
    const check=async()=>{
      const point=await this.rpc("checkpoint",{handoff:true,base:version});
      const state:State & {live?:Live}=await to.request("getState",{});
      this.update(state);
      const v=state.live;
      if(!this.ready||!v||v.sync?.parked!==0||v.sync.reviewRequired||v.sync.recoveryPending||
         v.documentId!==this.target.doc.id||point.version!==version||
         v.room!==point.room||v.role!==point.role||v.generation!==point.generation||
         v.edition!==point.edition||v.revision!==point.revision||v.head!==point.head||
         state.binding.documentId!==this.target.doc.id)throw stop();
      return {point,binding:state.binding};
    };
    const {point,binding}=await check();
    if(reverse&&!same(reverse,binding))throw stop();
    const pristine=point.original&&!point.edition&&!point.revision&&!point.head;
    if(pristine && source.documentId===binding.documentId && from.sourceHash===point.source &&
       from.session.editorOrigin===this.target.origin && from.caps?.notes.includes("view-handoff-v1") &&
       (await to.request("getCapabilities",{})).notes.includes("view-handoff-v1")){
      // The optional extension is negotiated on both frames. Never persist the token.
      const h={version,sha256:point.source};
      const [sender,receiver]=reverse?[to,from.client]:[from.client,to];
      const a=await sender.request("getState",{handoff:{...h,binding:reverse?binding:source}}) as State & {handoff?:{token?:string}};
      if(!a.handoff?.token)throw stop();
      const b=await receiver.request("getState",{handoff:{...h,binding:reverse?source:binding,token:a.handoff.token}}) as State & {handoff?:{restored?:boolean}};
      const message=b.handoff?.restored?"읽던 위치를 이어받았습니다.":"편집 위치는 옮기지 않았습니다.";
      if(reverse)from.message=message;
      else if(!this.notice)this.notice=message;
    }else if(reverse)from.message="정식 저장본을 열었습니다. 공동 작업 위치는 옮기지 않았습니다.";
    else if(!this.notice)this.notice="최신 공동 작업본을 열었습니다. 편집 위치는 옮기지 않았습니다.";
    guard(await from.sync());
    // Validate the server head again after asynchronous view transfer.
    const final=await check();
    if(!same(final.binding,binding)||final.point.head!==point.head||final.point.revision!==point.revision||
       final.point.edition!==point.edition||final.point.generation!==point.generation||
       final.point.room!==point.room||final.point.role!==point.role||final.point.source!==point.source)throw stop();
    guard(await from.sync());
    if(!this.ready||this.live?.head!==point.head||this.live?.revision!==point.revision||this.live?.sync?.parked!==0)throw stop();
  }
  private async release(){
    if(!this.joined)return;
    this.joined=false;
    if(this.live?.status==="revoked")return;
    await this.rpc("leave").catch(()=>{});
  }
  async close(){
    this.timing.cancel();
    this.closing=true;
    this.admissionRequest=undefined;
    this.selection?.close();
    await this.endMetrics?.("close").catch(()=>false);
    this.endMetrics=undefined;
    this.client?.close();
    await this.release();
  }
  checkingExit=false;
  retiring=false;
  leaveBlocked=false;
  async leave(){
    if(this.busy || this.review || this.closing)return false;

    if(this.backupNeeded && (this.ended || this.live?.sync?.parked) &&
       !confirm("미반영 문구를 입력 백업으로 보관하셨나요? 닫으면 이 창에서 다시 받을 수 없습니다."))return false;
    if(!this.ended && this.unknown &&
       !confirm("아직 반영을 확인하지 못한 수정안이 있습니다. 공동편집 창에서 나갈까요?"))return false;
    if(this.client && this.live && !this.ended){
      if(this.checkingExit)return false;
      this.checkingExit=true;
      this.redraw();
      try{
        const state=await this.client.request("getState",{});
        this.update(state);
        if(this.live?.pending||state.composition){
          this.leaveBlocked=true;
          this.redraw();return false;
        }
        if(!this.ready && !this.ended && !confirm("연결이 끊겨 반영 여부를 확인할 수 없습니다. 필요한 내용을 복사한 뒤 나가시겠어요?"))return false;
      }catch{
        if(this.pending){this.leaveBlocked=true;return false;}
        if(!confirm("마지막 입력의 동기화 여부를 확인할 수 없습니다. 필요한 내용을 복사해 두셨나요?"))return false;
      }finally{this.checkingExit=false;this.redraw();}
    }
    // Remove the frame before revoking its session. A normal exit must not
    // surface as an unexpected disconnect inside the live editor.
    // The embedded editor can paint a disconnect warning during pagehide.
    // Hide the clean frame before unmounting, after the pending-input guard.
    flushSync(()=>{this.retiring=true;this.redraw();});
    flushSync(()=>{this.closing=true;this.redraw();});
    await this.close();
    return true;
  }
  async save(){
    if(!this.ready||!this.canSave||!this.admission||this.unknown||this.previousOperation)return;
    // A guest may have just submitted this working copy between peer checks.
    if(this.submission)await this.refreshCheckpoint();
    await this.job(async()=>{
      if(!this.client)return;
      this.update(await this.client.request("getState",{}));
      if(!this.ready)throw Error("입력 동기화가 끝난 뒤 저장하세요.");
      const result=await request(this.access,this.path+"/live?base="+this.version+"&action=save&generation="+this.admission!.generation,"POST")
        .catch(async error=>{
          // A lost reply may have committed. Confirm the exact synchronized point
          // without repeating the write or assuming that a newer number is ours.
          if(this.target.extended){
            const checkpoint=await this.rpc("checkpoint").catch(()=>null);
            if(checkpoint?.source&&checkpoint.number>=this.savedNumber&&this.ready&&
               this.live?.head===checkpoint.point&&this.live?.revision===checkpoint.revision)return checkpoint;
            throw error;
          }
          const current=await request(this.access,"/"+this.target.team+"?focus="+this.target.doc.id).catch(()=>null);
          const row=current?.docs?.[0];
          if(row && row.generation===this.admission?.generation && row.head!==this.version){
            this.version=row.head;
            this.savedNumber=row.number;
            this.checkpoint=undefined;
            throw Error("이미 v"+row.number+"까지 저장됐습니다. 이후 편집을 남기려면 버전 저장을 다시 누르세요.",{cause:error});
          }
          throw error;
        });
      this.markSaved(result);
      const current=await this.client.request("getState",{}).catch(()=>null);
      if(current)this.update(current);
      if(!this.target.extended)this.notice="정식 저장본 v"+result.number+" 저장됨"+(this.live?.head===result.point?"":" · 이후 변경 있음");
    });
  }
  async clear(){
    const pin=this.pin,change=this.review;
    this.pin=undefined;this.review=undefined;this.stale=false;this.error="";this.redraw();
    if(!pin||!this.client||this.ended)return;
    const {binding,snapshotId}=pin.snapshot;
    if(change)await this.client.request("discardProposal",{proposalId:change.proposal.proposalId},{binding}).catch(()=>{});
    await this.client.request("releaseSnapshot",{snapshotId},{binding}).catch(()=>{});
  }
  async capture(focus:(memo?:boolean,batch?:boolean)=>void,memo?:MemoChoice,requested?:Pin["mode"]){
    const client=this.client;
    if(!this.canEdit||!client||!this.ready||this.unknown||this.previousOperation)return;
    const gate=memo?undefined:this.selection, selection=gate?.status;
    if(gate?.disabled){
      this.selectionHint=selection?.askReason==="NO_SELECTION";this.redraw();return;
    }
    await this.job(async()=>{
      const prior=this.pin?.mode;
      if(this.pin)await this.clear();
      const selected=memo?await selectMemo(client,memo):undefined;
      const state=await client.request("getState",{});
      this.update(state);
      if(!this.ready || state.composition)throw Error("입력과 동기화가 끝난 뒤 다시 선택해 주세요.");
      if(state.hasSelection===false){this.selectionHint=true;return;}
      const head=this.live!.head;
      if(gate&&(!gate.matches(state)||selection!==gate.status))throw Error(staleMessage);
      const mode=memo?.batch?"ask":memo?"edit":requested??(selection&&!selection.canEdit?"ask":selection&&!selection.canAsk?"edit":prior??"ask");
      const snapshot=gate ? await gate.capture(mode) :
        await client.request("captureSelection",{includeCellInfo:true},{binding:state.binding});
      try{
        const read=await client.request("readSelection",{snapshotId:snapshot.snapshotId,context:{before:80,after:80}},{binding:snapshot.binding});
        if(this.closing || !this.ready || (!this.rich&&head!==this.live?.head) || !read.text || gate&&!gate.matches(snapshot))throw Error("공동 문서의 최신 원문을 다시 선택하세요.");
        if(memo&&(selected!==snapshot.selectionRevision||read.text!==memo.entry.quote||!same(snapshot.binding,memo.binding)||head!==this.live?.head))
          throw Error(staleMessage);
        checkText(read.text,this.rich);
        this.pin={mode,memoBatch:memo?.batch,snapshot,read,memo:memo?.entry.text,selection};this.head=head;
        focus(!!memo,!!memo?.batch);
      }catch(e){
        await client.request("releaseSnapshot",{snapshotId:snapshot.snapshotId},{binding:snapshot.binding}).catch(()=>{});
        throw e;
      }
    });
  }
  async changeMode(mode:Pin["mode"]){
    const pin=this.pin, gate=this.selection;
    if(!pin||this.invalid||this.busy||this.review||this.unknown||this.previousOperation)return;
    if(gate&&pin.selection&&pin.mode!==mode){
      await this.job(()=>gate.switchMode(pin,mode,80,()=>this.pin===pin&&!this.invalid));
    }else{
      this.pin={...pin,mode};
      this.redraw();
    }
  }
  async context(){
    const state=await this.client!.request("getState",{});
    this.update(state);
    if(!this.pin||this.invalid||!this.matches(this.pin,state))throw Error("STALE_DOCUMENT");
    // getState alone cannot detect a peer changing the captured paragraph.
    // The live SDK checks the pinned range on the server on each read.
    const pin=this.pin, {snapshot}=pin;
    try{
      const read=await this.client!.request("readSelection",{
        snapshotId:snapshot.snapshotId,context:{before:80,after:80}
      },{binding:snapshot.binding});
      if(pin!==this.pin || this.invalid || pin.read.text!==read.text)throw Error("STALE_DOCUMENT");
      // The SDK returns adjacent text from the original capture, even after a rebase.
      const adjacent=!this.changedSinceSelection && read.context ?
        {before:read.context.before,after:read.context.after}:undefined;
      return {mode:pin.mode,panel:this.sessionId,snapshot,text:read.text,transfer:true as const,adjacent};
    }catch(err){
      if(pin===this.pin && ((err as {code?:string}|null)?.code==="BUSY"||!navigator.onLine))throw err;
      if(pin===this.pin){
        this.stale=true;this.error="최신 선택 원문을 확인할 수 없습니다. 다시 선택해 주세요.";
        this.redraw();
      }
      throw Error("STALE_DOCUMENT",{cause:err});
    }
  }
  async reviewMemo(i:number){
    const batch=this.batch,client=this.client;
    if(!batch||!client||this.busy||!this.ready)return;
    let choice:MemoChoice|undefined;
    await this.job(async()=>{choice=await batch.fresh(client,i);});
    if(!choice||batch!==this.batch)return;
    await this.capture(()=>{},choice);
    const pin=this.pin;
    if(!pin||pin.read.text!==choice.entry.quote)return;
    const memo=memoPayload(choice.entry);
    await this.job(async()=>{
      try{
        const {replacement}=await this.rpc("memo-pin",{turn:batch.turn,snapshot:pin.snapshot,memo});
        if(replacement!==batch.proposals[i]||batch!==this.batch)throw Error("STALE_DOCUMENT");
        await this.preview(pin,batch.turn,replacement,false);
        batch.active=i;
      }catch(err){await this.clear();throw err;}
    });
  }
  async propose(pin:Pin,turn:string,replacement:string){
    if(!this.client||pin!==this.pin)return;
    await this.job(()=>this.preview(pin,turn,replacement,false));
  }
  private async preview(pin:Pin,turn:string,replacement:string,renewed:boolean){
    const client=this.client!;
    const {snapshotId,targetId,binding}=pin.snapshot;
    if(this.invalid)throw Error("공동 문서가 변경됐습니다. 최신 원문을 다시 선택해 주세요.");
    checkText(replacement,this.rich,pin.read.text);
    const proposal=await client.request("previewEdits",{snapshotId,targetId,replacement},{binding});
    try{
      if(proposal.before!==pin.read.text||proposal.after!==replacement||this.invalid)throw Error("최신 원문과 수정안을 다시 확인해 주세요.");
      const {operationId}=await this.rpc("review",{turn,proposal});
      if(this.ended||this.closing||pin!==this.pin)throw Error(staleMessage);
      this.review={operationId,proposal,turn,renewed};
    }catch(e){
      await client.request("discardProposal",{proposalId:proposal.proposalId},{binding}).catch(()=>{});
      throw e;
    }
  }
  private async reconcile(operationId:string){
    const op=await this.client!.request("getOperation",{operationId}).catch(()=>undefined);
    if(op&&("code" in op?op.code==="ALREADY_COMMITTED"&&op.receipt.ok:
      op.operationId===operationId&&op.status==="committed"))return "committed";
    // Retire only a write that has never crossed the Galpi relay. Never retry apply.
    for(const delay of [0,450,1200]){
      if(delay)await new Promise(resolve=>setTimeout(resolve,delay));
      if(this.closing||this.ended)break;
      const result=await this.rpc("reconcile",{operationId}).catch(()=>null);
      if(result?.status==="committed")return "committed";
      if(result?.status==="not_sent")return "not_sent";
      if(result?.status==="rejected")return "rejected";
    }
    return "unknown";
  }
  private async recover(pin:Pin,review:Change){
    const status=await this.reconcile(review.operationId);
    if(status==="unknown"){
      this.unknown={pin,review};
      this.review=undefined;
      this.pin=undefined;
      throw Error("반영 여부가 확인되지 않았습니다. 잠시 후 결과를 확인해 주세요.");
    }
    this.unknown=undefined;
    if(status==="committed"){
      this.notice="공동 문서에 반영됨";
      return;
    }
    if(status==="rejected")throw Error("수정이 거절됐습니다. 최신 문서를 확인하고 다시 선택해 주세요.");
    // Only an atomically retired, unsent operation can reuse its model answer.
    const {proposal,turn}=review;
    await this.client!.request("discardProposal",{proposalId:proposal.proposalId},
      {binding:pin.snapshot.binding}).catch(()=>{});
    if(this.closing||this.ended||this.pin!==pin||this.invalid)throw Error(staleMessage);
    await this.preview(pin,turn,proposal.after,true);
  }
  async settle(finalize:boolean){
    const operationId=this.previousOperation??this.unknown?.review.operationId;
    if(!operationId||this.busy||!this.canFinalize)return;
    if(finalize&&!confirm("이미 반영된 수정은 유지합니다. 미반영 요청은 취소하고 늦게 도착해도 반영되지 않도록 할까요?"))return;
    await this.job(async()=>{
      const r=await this.rpc(finalize?"finalize":"lookup",{operationId});
      if(!["committed","cancelled","rejected"].includes(r.status))throw Error("결과가 아직 확인되지 않았습니다. 잠시 후 다시 확인하세요.");
      this.previousOperation=undefined;
      this.unknown=undefined;
      this.notice=r.status==="committed"?"공동 문서에 반영됨":"미반영 확정 · 다시 수정하려면 원문을 선택하세요.";
    });
  }
  async resolve(){
    const pending=this.unknown;
    if(pending)await this.job(async()=>{
      this.pin=pending.pin;
      try{await this.recover(pending.pin,pending.review);}
      finally{if(!this.review&&this.pin)await this.clear();}
    });
  }
  async apply(){
    const client=this.client,pin=this.pin,review=this.review;
    if(!client||!pin||!review||this.invalid||this.busy)return;
    const {proposal,operationId}=review;
    await this.job(async()=>{
      try{
        const approval:Approval=await this.rpc("approve",{operationId,previewDigest:proposal.previewDigest});
        if(this.invalid||this.review!==review)throw Error("공동 문서가 바뀌었습니다. 다시 선택해 주세요.");
        const result=await client.request("applyProposal",{proposalId:proposal.proposalId,approval},
            {binding:pin.snapshot.binding,operationId});
        if(!result.applied)throw Error("반영되지 않았습니다. 최신 원문을 확인해 주세요.");
        this.notice="공동 문서에 반영됨";
        if(this.batch?.turn===review.turn){
          const latest=await client.request("getState",{}).catch(()=>null);
          if(latest)this.batch.applied(review.turn,latest.binding);
        }
      }catch(e){
        if(this.canFinalize||(e as {code?:string}).code==="OUTCOME_UNKNOWN")await this.recover(pin,review);
        else throw e;
      }finally{
        if(this.review===review){
          this.review=undefined;
          await this.clear();
        }
      }
    });
  }
}

export function TeamPanel({editor:e,sharing,controls,visible,busy,hide,focus,leave,retry,openFile}:{
  editor:SharedEditor;openFile?:()=>void;sharing:React.ReactNode;controls:React.ReactNode;visible:boolean;busy:boolean;hide:()=>void;focus:(memo?:boolean,batch?:boolean)=>void;leave:()=>void;retry:()=>void;
}){
  const [attempt,setAttempt]=useState(0);
  const startupBudget=useRef(0);
  const expired=e.expired;
  useLayoutEffect(()=>{
    if(!expired&&!e.closing&&e.live?.status==="online")
      return announceLiveTab(e.account,e.target.doc.id);
  },[e,expired,e.closing,e.live?.status]);
  useLayoutEffect(()=>listenForLeave(e.account,e.target.team,()=>e.backupNeeded||e.pending||!!e.unknown),[e]);
  const pending=e.pending;
  const disconnected=e.live?.status==="reconnecting"||e.live?.status==="error";
  useLayoutEffect(()=>{
    if(!e.account||expired)return;
    const controller=new AbortController();
    const check=async()=>{
      try{
        const r=await fetch("/work/session",{cache:"no-store",signal:controller.signal});
        if(r.status===401||(r.ok&&(await r.json()).workspace!==e.account))e.expire();
      }catch{/* Connectivity alone is not evidence of logout. */}
    };
    if(disconnected)void check();
    const timer=setInterval(()=>{if(pending||!document.hidden)void check();},pending?5000:60000);
    const visibleAgain=()=>{if(!document.hidden)void check();};
    document.addEventListener("visibilitychange",visibleAgain);
    window.addEventListener("online",check);
    window.addEventListener("focus",check);
    return ()=>{document.removeEventListener("visibilitychange",visibleAgain);clearInterval(timer);controller.abort();window.removeEventListener("online",check);window.removeEventListener("focus",check);};
  },[e,expired,disconnected,pending]);
  const original=useRef({editor:e,version:e.savedVersion});
  const [copy,showCopy]=useState<{source:string;number:number}>();
  const [savedToast,announceSave]=useState("");
  useLayoutEffect(()=>{
    const old=original.current;
    original.current={editor:e,version:e.savedVersion};
    if(old.editor!==e||!old.version||old.version===e.savedVersion){announceSave("");return;}
    announceSave("v"+e.savedVersion+"가 저장되었습니다.");
    const timeout=setTimeout(()=>announceSave(""),2200);
    return ()=>clearTimeout(timeout);
  },[e,e.savedVersion]);
  const status=e.live?labels[e.live.status]:e.stage;
  const synced=!expired&&e.live?.status==="online";
  useLayoutEffect(()=>{
    if(synced)e.timing.finish("success");
  },[e,synced]);
  const others=e.live?.peers.map(p=>p.name).join(", ");
  const text=expired?"로그인이 만료되었거나 계정이 변경됐습니다. "+(e.stopNotice||"미반영 입력을 백업하고 원래 계정으로 다시 접속하세요.") :e.checkingExit?"동기화 확인 중":
    e.ended&&e.backupNeeded?status+" · "+e.syncMessage:
    e.leaveBlocked?"아직 공유되지 않은 입력이 있습니다. 필요한 내용을 복사해 두고 동기화 후 닫으세요.":
    e.error||e.ended&&status||(e.syncMessage?e.syncMessage:e.notice?status+" · "+e.notice:status);
  const locked=expired||e.busy||busy||e.checkingExit;
  const frame=useRef<HTMLIFrameElement>(null);
  const saveDisabled=locked||!e.ready||!!e.unknown||!!e.previousOperation;
  const save=()=>void e.save();
  useEditorFocus(frame,e.target.origin,visible&&e.ready);
  useHostSave(frame,e.target.origin,e.sessionId,
    visible && e.target.extended && e.canSave && !saveDisabled && !e.synchronizedSave ? save : undefined,visible&&e.hostOpen&&!locked&&e.ready ? openFile : undefined);
  const online=!expired && visible && e.target.extended && e.live?.status==="online";
  const together=(e.live?.peers.length??0)>1;
  useLayoutEffect(()=>{
    if(!online)return;
    const read=()=>void e.refreshCheckpoint();
    read();
    const timer=together?window.setInterval(read,5000):undefined;
    document.addEventListener("visibilitychange",read);
    return ()=>{clearInterval(timer);document.removeEventListener("visibilitychange",read);};
  },[e,online,together]);
  const deadline=e.deadline;
  useLayoutEffect(()=>{
    if(!deadline||deadline<=Date.now())return;
    const timer=window.setTimeout(()=>e.refresh(),deadline-Date.now()+1);
    return ()=>clearTimeout(timer);
  },[e,deadline]);
  useLayoutEffect(()=>{
    const el=frame.current;
    if(!el||expired)return;
    e.timing.begin(el);
    e.prepareAdmission();
    return watchLiveFrame(el,e.target.origin,{
      ready:()=>void e.connect(el),
      retry:attempt?undefined:()=>{if(!e.error&&!e.closing&&!e.expired){e.stage="편집기 준비 재시도 중";setAttempt(1);}},
      failed:(message,timeout)=>e.startupFailure(message,timeout),
    },startupBudget);
  },[e,attempt,expired]);
  return <>
    <aside className={"onedit-pane shared-pane"+(visible?"":" tucked")} aria-label="공동편집기" inert={!visible} aria-hidden={!visible}>
      <div className={"editor-status"+(e.error?" warn":"")}>
        <button className="mobile-back" aria-label="대화로 돌아가기" onClick={hide}><Icon name="chat" size={16}/>대화</button>
        {e.leaveBlocked&&<button className="secondary" onClick={()=>{e.leaveBlocked=false;e.refresh();}}>계속 편집</button>}
        {!e.ended&&((e.unknown||e.previousOperation)?<>
          <button onClick={()=>void (e.canFinalize?e.settle(false):e.resolve())} disabled={locked}>결과 확인</button>
          {e.canFinalize&&<button onClick={()=>void e.settle(true)} disabled={locked}>미반영 요청 취소</button>}</>:
        e.canEdit&&<button className="use-selection quote-selection" aria-label="선택한 글로 대화" title={e.selection?.hint||"선택한 글을 질문하거나 수정합니다."} onPointerDown={ev=>ev.preventDefault()}
           onClick={()=>void e.capture(focus)} disabled={locked||!e.ready||e.selection?.disabled&&e.selection.status?.askReason!=="NO_SELECTION"}><Icon name="quote" size={15}/>선택한 글로 대화</button>)}
        {visible&&!e.ended&&e.memoClient&&!e.pin&&!e.previousOperation&&!e.unknown&&
          (e.batch?<BatchDialog batch={e.batch} disabled={locked||!e.ready} check={i=>void e.reviewMemo(i)}
            finish={()=>{e.batch=undefined;e.refresh();}}/>:<MemoPicker initial={e.reviewMemos&&e.ready} openedOnce={()=>{e.reviewMemos=false;}} client={e.memoClient} disabled={locked||!e.ready} pick={m=>void e.capture(focus,m)}/>)}
        <EditorStatus alert={expired||!!e.error} urgent={!!(expired||e.selectionHint||e.leaveBlocked||e.unknown||e.previousOperation||e.backupNeeded||e.ended)}>
          {e.live?.role==="viewer"?(e.target.downgraded?"읽기 전용으로 변경되었습니다 · ":"읽기 전용 · "):""}{text}{e.error && <small> · 작업번호 {e.trace}</small>}
          {!e.error && e.versionStatus && <> · <span className="live-version">{e.versionStatus}</span>
            <span className="live-short" aria-hidden="true">v{e.savedVersion}</span></>}
          {e.selectionHint&&<small> · 질문하거나 수정할 글을 먼저 선택한 뒤 ‘선택한 글로 대화’을 누르세요.</small>}
          {!e.error&&!e.pin&&e.selection?.hint&&e.selection.status?.askReason!=="NO_SELECTION"&&e.ready&&
            <small> · {e.selection.hint}</small>}
          {!!others&&!e.error&&!e.selectionHint&&!e.leaveBlocked&&<small className="live-peers"> · {others}</small>}
        </EditorStatus>
        {!e.ended&&!e.hostOpen&&openFile&&<button className="icon-btn" title="불러오기" aria-label="불러오기" disabled={locked||!e.ready}
          onClick={openFile}><Icon name="folder" size={16}/></button>}
        {!expired&&sharing}
        {savedToast&&<span className="action-toast" role="status">{savedToast}</span>}
        {!e.ended&&e.canSave&&<div className="doc-save-group">
          <button className="primary" aria-label="버전 저장" title={e.synchronizedSave?"변경사항이 모두 저장되었습니다.":"공동 작업본을 새 버전으로 저장"} disabled={saveDisabled||e.synchronizedSave} onClick={save}>정식 저장</button>
          {e.canCopySaved&&<button className="icon-btn" aria-label="저장 옵션" title="저장 옵션 · 사본으로 저장" disabled={saveDisabled}
            onClick={()=>showCopy({source:e.savedSource,number:e.savedVersion})}><Icon name="down" size={16}/></button>}
        </div>}
        {controls}
      </div>
      {e.submission&&!e.ended&&!e.closing&&!expired&&<SubmissionBar key={e.sessionId} session={e.submission} disabled={saveDisabled||!!e.review}/>}
      <div className="frame-stage" inert={e.checkingExit||e.retiring||expired} style={e.retiring||expired?{visibility:"hidden"}:undefined}>
        {!e.closing&&(e.live||!e.error)&&(!e.ended||e.backupNeeded)&&<LiveEditorFrame key={attempt} frame={frame} retry={!!attempt}
          origin={e.target.origin} sandbox={editorSandbox(e.printAllowed,e.target.liveSync)}/>}
        {(!e.live||(e.ended&&!e.backupNeeded))&&<div className="editor-placeholder">
          {!e.error&&!e.ended&&<progress aria-hidden="true"/>}
          {!e.live&&e.error&&<button className="primary" disabled={locked} onClick={retry}>다시 연결</button>}
          {(e.ended||e.error)&&<button className="secondary" onClick={leave}>공유 문서함으로 돌아가기</button>}</div>}
      </div>
    </aside>
    {copy&&!expired&&!e.ended&&<Modal title="사본으로 저장" variant="organize" close={()=>showCopy(undefined)}>
      <div className="panel-body">
        <p>{e.target.doc.name} · 정식 저장본 v{copy.number}</p>
        <p>이 판본을 내 기기에 내려받습니다. 공동 작업 중인 변경도 포함하려면 먼저 정식 저장하세요. 공유 문서와 권한은 그대로 유지됩니다.</p>
        <div className="organize-actions">
          <button className="secondary" data-initial-focus onClick={()=>showCopy(undefined)}>취소</button>
          <button className="primary" disabled={saveDisabled} onClick={()=>{showCopy(undefined);void e.downloadSavedCopy(copy.source,copy.number);}}>사본으로 저장</button>
        </div>
      </div></Modal>}
    {e.review&&<Modal title="공동 문서 수정" close={()=>{if(!locked)void e.clear();}} variant="team-review">
      <div className="team-change"><small>선택 원문</small><p><RevisionText before={e.review.proposal.before} after={e.review.proposal.after} side="before"/></p>
        <small>수정안</small><p><RevisionText before={e.review.proposal.before} after={e.review.proposal.after} side="after"/></p>
        <small>문서 분량 {e.review.proposal.layout.beforePages}쪽 → {e.review.proposal.layout.afterPages}쪽</small>
        {!e.invalid&&e.changedSinceSelection&&<small role="status">선택 이후 공동 문서가 변경됐습니다. 적용 시 선택 범위를 다시 확인합니다.</small>}
        {e.invalid?<div role="alert">선택이 만료되었거나 공동 문서가 바뀌었습니다. 최신 원문을 다시 선택하세요.</div>:
          e.review.renewed?<span role="alert">이전 수정은 전달되지 않아 반영되지 않았습니다. 원문과 수정안을 다시 확인해 주세요.</span>:
          <span>적용하면 다른 참여자에게도 변경 내용이 보입니다.</span>}
        <div className="team-bar"><button className="secondary" disabled={locked} onClick={()=>void e.clear()}>취소</button>
          <button className="primary" disabled={locked||e.invalid} onClick={()=>void e.apply()}>{e.review.renewed?"다시 승인하고 적용":"적용"}</button></div>
      </div>
    </Modal>}
  </>;
}
