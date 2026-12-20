import {useHostSave} from "./useHostSave";
import {useLayoutEffect,useRef} from "react";
import type {OneditHostClient,State,Proposal,Approval,Capabilities} from "onedit-live-sdk";
import {request, type TeamClient, type PanelTarget} from "./Teams";
import {Icon,Modal} from "./ui";
import {same, type Pin} from "./onedit";

type Live = {
  documentId:string; room:string; role:"viewer"|"editor"; actor:string;
  generation:number; edition:number; revision:number; head:number; pending:number;
  status:"connecting"|"online"|"reconnecting"|"revoked"|"ended"|"restored"|"error";
  peers:{actor:string;name:string;cursor:boolean}[];
};
type Admission = Pick<Live,"role"|"room"|"edition"> & {
  canFinalize?:boolean; previousOperation?:string; savedPoint?:number; savedRevision?:number;
  previousApply?:"committed"|"unknown";
  generation:string;linkGeneration:number;ticket:string;sessionProof:string;
};
type Change = {proposal:Proposal;operationId:string;turn:string;renewed:boolean};
const labels = {connecting:"연결 중",online:"동기화됨",reconnecting:"재연결 중",revoked:"권한 변경",ended:"공동편집 종료",restored:"버전 변경",error:"연결 끊김"};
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
  private joined=false;
  private loaded=false;
  private admission?:Pick<Admission,"room"|"role"|"generation"|"edition"|"linkGeneration">;
  private version:string;
  private checkpoint?:{point:number;revision:number;number:number};
  get versionStatus(){
    const saved=this.checkpoint, live=this.live;
    if(!live||this.ended||!this.target.extended)return "";
    if(!saved)return "기준 v"+this.target.doc.number;
    const changed=live.pending||live.head!==saved.point||live.revision!==saved.revision;
    return "v"+saved.number+" 저장됨"+(changed?" · 이후 변경 있음":"");
  }
  private head?:number;
  private stale=false;
  live?:Live;
  busy=false;
  closing=false;
  error="";
  notice="";
  selectionHint=false;
  canEdit=false;
  rich=false;
  canSave=false;
  canFinalize=false;
  previousOperation?:string;
  pin?:Pin;
  review?:Change;
  unknown?:{pin:Pin;review:Change};
  constructor(readonly target:PanelTarget,private access:TeamClient,private redraw:()=>void){
    this.path="/"+target.team+"/docs/"+target.doc.id;
    this.version=target.doc.head;
  }
  get account(){return this.access.headers["X-Galpi-Workspace"];}
  refresh(){this.redraw();}
  get ended(){return !!this.live && ["ended","revoked","restored"].includes(this.live.status);}
  get ready(){return !this.closing && this.live?.status==="online" && !this.live.pending;}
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
    return same(original,this.rich?{...state.binding,mutationRevision:original.mutationRevision}:state.binding);
  }
  private update(state:State & {live?:Live}){
    if(this.closing||this.ended)return;
    const v=state.live, a=this.admission;
    if(!v || !a || a.room!==v.room || v.documentId!==this.target.doc.id || v.role!==a.role ||
       v.generation!==a.linkGeneration || v.edition!==a.edition){
      this.live=undefined;
      this.error="공동 작업본이 바뀌었습니다. 창을 닫고 다시 열어 주세요.";
      this.client?.close();
    }else{
      if(state.hasSelection||v.pending||v.revision!==this.live?.revision||v.status!=="online")this.selectionHint=false;
      if(v.head!==this.live?.head||v.status!=="online")this.notice="";
      this.live=v;
      if(this.ended){
        this.error="";
        this.review=undefined;
      }
    }
    if(!this.ended && this.pin && (!this.live || (!this.rich&&(!this.ready||this.live.head!==this.head)) || !this.matches(this.pin,state))){
      this.stale=true;
      this.error="공동 문서가 변경됐습니다. 최신 원문을 다시 선택해 주세요.";
    }
    this.redraw();
  }
  private async job(fn:()=>Promise<void>){
    if(this.busy||this.closing)return;
    this.busy=true;this.error="";this.notice="";this.selectionHint=false;this.redraw();
    try{await fn();}
    catch(e){
      if((e as {code?:string})?.code==="NO_SELECTION")this.selectionHint=true;
      else this.error=detail(e,this.rich);
    }
    finally{this.busy=false;if(!this.closing)this.redraw();}
  }
  async connect(frame:HTMLIFrameElement){
    if(this.loaded)return;
    this.loaded=true;
    await this.job(async()=>{
      const {origin,phase}=this.target;
      const sdk=await import("onedit-live-sdk");
      if(this.closing)return;
      const {ticket,sessionProof,...info}:Admission=await this.rpc("join",{base:this.version});
      this.joined=true;
      this.admission=info;
      if(info.savedPoint!=null&&info.savedRevision!=null)
        this.checkpoint={point:info.savedPoint,revision:info.savedRevision,number:this.target.doc.number};
      this.canFinalize=!!info.canFinalize;
      this.previousOperation=info.previousOperation;
      if(this.closing)return this.release();
      const res=await fetch(origin+"/link/open",{method:"POST",credentials:"include",redirect:"error",body:new URLSearchParams({ticket})});
      if(!res.ok)throw Error("공동편집에 입장할 수 없습니다. 다시 열어 주세요.");
      if(this.closing)return;
      const {client}=await sdk.OneditHostClient.connect(frame,origin,{
        sessionProof,sessionId:this.sessionId,permissions:info.role==="editor"?["read","edit"]:["read"]
      });
      if(this.closing)return client.close();
      this.client=client;
      const caps:Capabilities=await client.request("getCapabilities",{});
      if(!caps.notes.includes("live-embed-v1")||!caps.notes.includes("live-"+info.role+"-v1")||
         !caps.methods.includes("getState"))throw Error("이 편집기는 공동 작업을 지원하지 않습니다.");
      this.rich=!!this.target.rich && caps.notes.includes("live-rich-selection-v1") && caps.notes.includes("live-paragraph-rebase-v1");
      this.canEdit=phase>=2 && (!this.target.rich||this.rich) && info.role==="editor" && caps.notes.includes("live-selection-v1")
        && caps.notes.includes("live-apply-v1") && ["captureSelection","readSelection","releaseSnapshot","previewEdits",
          "applyProposal","discardProposal","getOperation"].every(m=>caps.methods.some(x=>x===m));
      this.canSave=phase>=3 && info.role==="editor" && caps.notes.includes("live-server-export-v1");
      client.subscribe(event=>{if(event.state)this.update(event.state);});
      this.update(await client.request("getState",{}));
      if(info.previousApply)this.notice=info.previousApply==="committed"?"이전 수정이 반영됐습니다.":"이전 수정의 반영 여부가 불확실합니다. 최신 문서와 이력을 확인해 주세요.";
    });
    if(this.error&&!this.live){
      if(this.error===staleMessage)this.error="공동편집 연결에 실패했습니다. 나간 뒤 다시 열어 주세요.";
      this.client?.close();await this.release();this.redraw();
    }
  }
  private async release(){
    if(!this.joined)return;
    this.joined=false;
    await this.rpc("leave").catch(()=>{});
  }
  async close(){
    this.closing=true;
    this.client?.close();
    await this.release();
  }
  async leave(){
    if(this.busy || this.review)return false;
    if(!this.ended&&this.live?.pending)return false;
    if(!this.ended && (this.unknown||this.pin) &&
       !confirm("아직 확인하지 않은 입력이나 수정안이 있습니다. 공동편집 창에서 나갈까요?"))return false;
    await this.close();
    return true;
  }
  async save(){
    if(!this.ready||!this.canSave||!this.admission||this.unknown||this.previousOperation)return;
    await this.job(async()=>{
      const result=await request(this.access,this.path+"/live?base="+this.version+"&action=save&generation="+this.admission!.generation,"POST")
        .catch(async error=>{
          // Reconcile only the immutable checkpoint pointer. Never retry a write on error.
          const current=await request(this.access,"/"+this.target.team+"?focus="+this.target.doc.id).catch(()=>null);
          const row=current?.docs?.[0];
          if(row && row.generation===this.admission?.generation && row.head!==this.version){
            this.version=row.head;
            this.checkpoint=undefined;
            throw Error("이미 v"+row.number+"까지 저장됐습니다. 이후 편집을 남기려면 버전 저장을 다시 누르세요.",{cause:error});
          }
          throw error;
        });
      this.version=result.source;
      this.checkpoint={number:result.number,point:result.point,revision:result.revision};
      if(!this.target.extended)this.notice="v"+result.number+" 저장됨"+(this.live?.head===result.point?"":" · 이후 변경 있음");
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
  async capture(focus:()=>void){
    const client=this.client;
    if(!this.canEdit||!client||!this.ready||this.unknown||this.previousOperation)return;
    await this.job(async()=>{
      if(this.pin)await this.clear();
      const state=await client.request("getState",{});
      this.update(state);
      if(!this.ready || state.composition)throw Error("입력과 동기화가 끝난 뒤 다시 선택해 주세요.");
      if(state.hasSelection===false){this.selectionHint=true;return;}
      const head=this.live!.head;
      const snapshot=await client.request("captureSelection",{includeCellInfo:true},{binding:state.binding});
      try{
        const read=await client.request("readSelection",{snapshotId:snapshot.snapshotId,context:{before:80,after:80}},{binding:snapshot.binding});
        if(this.closing || !this.ready || (!this.rich&&head!==this.live?.head) || !read.text)throw Error("공동 문서의 최신 원문을 다시 선택하세요.");
        checkText(read.text,this.rich);
        this.pin={mode:"edit",snapshot,read};this.head=head;
        focus();
      }catch(e){
        await client.request("releaseSnapshot",{snapshotId:snapshot.snapshotId},{binding:snapshot.binding}).catch(()=>{});
        throw e;
      }
    });
  }
  async context(){
    const state=await this.client!.request("getState",{});
    this.update(state);
    if(!this.pin||this.invalid||!this.matches(this.pin,state))throw Error("STALE_DOCUMENT");
    const {snapshot,read}=this.pin;
    const adjacent=read.context&&{before:read.context.before,after:read.context.after};
    return {mode:"edit" as const,panel:this.sessionId,snapshot,text:read.text,transfer:true as const,adjacent};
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

export function TeamPanel({editor:e,bar,visible,busy,hide,focus,leave}:{
  editor:SharedEditor;bar:React.ReactNode;visible:boolean;busy:boolean;hide:()=>void;focus:()=>void;leave:()=>void;
}){
  const status=e.live?labels[e.live.status]:"공동 작업본을 여는 중";
  const others=e.live?.peers.map(p=>p.name).join(", ");
  const text=e.error||(e.live?.pending?"입력 동기화 중":e.notice?status+" · "+e.notice:status);
  const locked=e.busy||busy;
  const frame=useRef<HTMLIFrameElement>(null);
  const saveDisabled=locked||!e.ready||!!e.unknown||!!e.previousOperation;
  const save=()=>void e.save();
  useHostSave(frame,e.target.origin,e.sessionId,
    visible && e.target.extended && e.canSave && !saveDisabled ? save : undefined);
  const deadline=e.deadline;
  useLayoutEffect(()=>{
    if(!deadline||deadline<=Date.now())return;
    const timer=window.setTimeout(()=>e.refresh(),deadline-Date.now()+1);
    return ()=>clearTimeout(timer);
  },[e,deadline]);
  useLayoutEffect(()=>{
    const el=frame.current!;
    function fail(){
      stop();
      e.error="편집기를 불러오지 못했습니다. 나간 뒤 다시 열어 주세요.";
      e.refresh();
    }
    function ready(event:MessageEvent){
      if(event.source!==el.contentWindow||event.origin!==e.target.origin)return;
      if(event.data?.type==="galpi-denied")return fail();
      if(event.data?.type!=="galpi-ready")return;
      stop();void e.connect(el);
    }
    const timer=window.setTimeout(fail,30000);
    function stop(){clearTimeout(timer);window.removeEventListener("message",ready);}
    window.addEventListener("message",ready);
    return stop;
  },[e]);
  return <>
    <aside className={"onedit-pane shared-pane"+(visible?"":" tucked")} aria-label="공동편집기" inert={!visible} aria-hidden={!visible}>
      {bar}
      <div className="frame-stage">
        {!e.ended&&<iframe title="온편집 공동편집" src={e.target.origin+"/ai/live/"} sandbox="allow-scripts allow-same-origin"
          referrerPolicy="no-referrer" allow="clipboard-read 'none'; clipboard-write 'none'"
          ref={frame}/>}
        {(!e.live||e.ended)&&<div className="editor-placeholder"><b>{text}</b>
          {(e.ended||e.error)&&<button className="secondary" onClick={leave}>대화로 돌아가기</button>}</div>}
      </div>
      <footer className={"editor-status"+(e.error?" warn":"")}>
        <button className="mobile-back" onClick={hide}><Icon name="chat"/>대화</button>
        <span aria-live="polite" title={others}>{e.live?.role==="viewer"?"읽기 전용 · ":""}{text}
          {!e.error && e.versionStatus && <> · {e.versionStatus}</>}
          {e.selectionHint&&<small> · 수정할 글을 먼저 선택한 뒤 ‘선택 수정’을 누르세요.</small>}
          {!!others&&!e.error&&!e.selectionHint&&<small> · {others}</small>}</span>
        {!e.ended&&((e.unknown||e.previousOperation)?<>
          <button onClick={()=>void (e.canFinalize?e.settle(false):e.resolve())} disabled={locked}>결과 확인</button>
          {e.canFinalize&&<button onClick={()=>void e.settle(true)} disabled={locked}>미반영 요청 취소</button>}</>:
        e.canEdit&&<button className="use-selection" onPointerDown={ev=>ev.preventDefault()}
           onClick={()=>void e.capture(focus)} disabled={locked||!e.ready}>선택 수정</button>)}
        {!e.ended&&e.canSave&&<button className="primary" disabled={saveDisabled} onClick={save}>버전 저장</button>}
        <button className="icon-btn" aria-label="공동편집 나가기" title="나만 나가기 · 다른 참여자는 계속 편집할 수 있습니다" disabled={locked||(!e.ended&&!!e.live?.pending)} onClick={leave}><Icon name="cross"/></button>
      </footer>
    </aside>
    {e.review&&<Modal title="공동 문서 수정" close={()=>{if(!locked)void e.clear();}} variant="team-review">
      <div className="team-change"><small>선택 원문</small><p>{e.review.proposal.before}</p>
        <small>수정안</small><p>{e.review.proposal.after}</p>
        <small>문서 분량 {e.review.proposal.layout.beforePages}쪽 → {e.review.proposal.layout.afterPages}쪽</small>
        {e.invalid?<div role="alert">선택이 만료되었거나 공동 문서가 바뀌었습니다. 최신 원문을 다시 선택하세요.</div>:
          e.review.renewed?<span role="alert">이전 수정은 전달되지 않아 반영되지 않았습니다. 원문과 수정안을 다시 확인해 주세요.</span>:
          <span>적용하면 다른 참여자에게도 변경 내용이 보입니다.</span>}
        <div className="team-bar"><button className="secondary" disabled={locked} onClick={()=>void e.clear()}>취소</button>
          <button className="primary" disabled={locked||e.invalid} onClick={()=>void e.apply()}>{e.review.renewed?"다시 승인하고 적용":"적용"}</button></div>
      </div>
    </Modal>}
  </>;
}
