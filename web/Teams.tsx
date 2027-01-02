import {SharedReader} from "./SharedReader";
import {memoTime} from "./versionLabel";
import {downloadBlob,downloadFile,postTurn,readReply} from "./turnStream";
import {checkPending} from "./liveTab";
import {accessChanged} from "./accessChange";
import {WorkspaceNote} from "./WorkspaceNote";
import {InviteCopy} from "./InviteCopy";
import {useCallback, useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import type {Doc} from "./chatTypes";
import {Body} from "./messages";
import {useVersionFeedback,DiffSummary, type Difference} from "./Versions";
import {Icon,Modal} from "./ui";
import "./teams.css";

type Role="owner"|"edit"|"view";
type Member={self?:boolean;inherited?:number;direct?:Role;grantId:string;role:Role;joined:number;name:string;email?:string};
type Team=Member & {doc?:string;location?:string;kind?:"file"|"workspace";parent?:string;id:string; title:string;creator:string};
type FileRow={canEnd?:boolean;reviewing?:boolean;approved?:number;id:string;name:string;head:string;number:number;final?:string;confirmed?:number;notes:number;opened?:number;generation?:string;status:string};
type PanelConfig={hostOpen?:boolean;handoff?:boolean;liveSync?:boolean;extended?:boolean;origin:string;phase:number;rich?:boolean};
type Receipt={number:number;time:number};
type Library={policy?:{chat:boolean;contribute:boolean;revision:string};collection?:boolean;collectionInfo?:{title:string;agency:string;closed:boolean;applied:Receipt|null;review:Receipt|null};aiEnabled:boolean;members:Member[];docs:FileRow[];more:boolean;role:Role;live:boolean;panel?:PanelConfig};
export type PanelTarget=PanelConfig & {owner?:boolean;reviewMemos?:boolean;allowPrint?:boolean;team:string;doc:FileRow;downgraded?:boolean;checkTab?:boolean};
type History={head:string;final:string|null;versions:{number:number;source:string;author:string;created:number;restored?:string;recovered?:boolean;saved?:boolean;point?:number;reviewed?:string|null}[];
  notes:{id:string;number:number;body:string;author:string;done:number}[]};

function ReviewList({notes,resolve}:{notes:History["notes"];resolve?:(id:string,done:boolean)=>void}){
  return <>{notes.map((n,i)=><div className="team-comment" tabIndex={-1} data-unresolved={!n.done||undefined} key={n.id}>
    <div className="team-bar"><span>{n.author} · v{n.number} {n.done?" · 해결됨":""}</span>
      {resolve&&<button className="team-link" aria-label={`v${n.number} 의견 ${i+1} ${n.done?"다시 열기":"해결"}`} onClick={()=>resolve(n.id,!n.done)}>{n.done?"다시 열기":"해결"}</button>}</div>
    <div>{n.body}</div>
  </div>)}</>;
}

// Shared comments belong to the authenticated team, not the HWPX memo stream.
// Do not pass the discussion or the member session into the editor frame.
export function SharedReview({client,target}:{client:TeamClient;target:PanelTarget}){
  const [opened,open]=useState(false);
  const [notes,show]=useState<History["notes"]>();
  const [review,setReview]=useState<{data:Library;history:History}>();
  const [comment,write]=useState("");
  const [base,setBase]=useState("");
  const [grant,assign]=useState("");
  const [busy,lock]=useState(false);
  const [message,say]=useState("");
  const [limited,restrict]=useState(false);
  const [failed,fail]=useState(false);
  const people=review?.data.members.filter(m=>m.joined&&!m.self)??[];
  const doc=review?.data.docs.find(d=>d.id===target.doc.id);
  async function submit(check:boolean){
    if(!doc||busy||!review)return;
    lock(true);say("");
    try{
      if(check){
        await request(client,path+"/review","POST",{source:doc.head,grant,finish:!!doc.reviewing});
        say(doc.reviewing?"검토를 마쳤습니다.":"검토를 요청했습니다.");
      }else{
        await request(client,path+"/notes","POST",{source:base||doc.head,body:comment,mention:grant});
        write("");setBase("");say("의견을 등록했습니다.");
      }
      assign("");reload(n=>n+1);
    }catch(e){say((e as Error).message);}
    finally{lock(false);}
  }
  const [revision,reload]=useState(0);
  const path="/"+target.team+"/docs/"+target.doc.id;
  useEffect(()=>{
    show(undefined);fail(false);
    if(!opened)return;
    let current=0;
    function read(){
      const generation=++current;
      show(undefined);fail(false);setReview(undefined);restrict(false);
      if(document.hidden)return;
      request(client,"/"+target.team+"?focus="+target.doc.id).then(async(data:Library)=>{
        if(generation!==current)return;
        if(!data.members.length){
          restrict(true);
          const currentDoc=data.docs.find(d=>d.id===target.doc.id);
          if(currentDoc&&data.role==="edit")setReview({data,history:{notes:[],head:currentDoc.head,final:null,
            versions:[{source:currentDoc.head,number:currentDoc.number,author:"",created:0}]}});
          return;
        }
        const history:History=await request(client,path);
        if(generation===current){show(history.notes);setReview({history,data});}
      }).catch(()=>{if(generation===current)fail(true);});
    }
    const changed=(event:StorageEvent)=>{if(event.key==="galpi-access-change")read();};
    read();
    document.addEventListener("visibilitychange",read);
    window.addEventListener("galpi-access-change",read);
    window.addEventListener("storage",changed);
    return ()=>{
      current++;
      document.removeEventListener("visibilitychange",read);
      window.removeEventListener("galpi-access-change",read);
      window.removeEventListener("storage",changed);
    };
  },[client,path,opened,revision,target.team,target.doc.id]);
  return <>
    <button className="icon-btn" aria-label="공유 문서 의견" title="공유 문서 의견" onClick={()=>open(true)}><Icon name="chat" size={17}/></button>
    {opened&&createPortal(<Modal title="공유 문서 의견" variant="organize team-comments" close={()=>open(false)}>
      <div className="panel-body">
        <div className="team-bar"><b>{target.doc.name}</b><button className="secondary" onClick={()=>reload(n=>n+1)}>새로고침</button></div>
        <p>공유 문서함에 남긴 의견입니다. {review&&review.data.role!=="view"?"파일 안의 검토 메모는 ‘메모로 수정’에서 확인하세요.":"파일 안의 메모와 별도로 표시됩니다."}</p>
        {review&&doc&&review.data.role!=="view"&&<fieldset disabled={busy} className="team-bar">
          <legend>저장본 v{review.history.versions.find(v=>v.source===(base||doc.head))?.number}에 의견 남기기</legend>
          <textarea aria-label="검토 의견" maxLength={4000} value={comment} onChange={e=>{write(e.target.value);setBase(e.target.value?base||doc.head:"");}}/>
          {!limited&&<select aria-label="의견 담당자" value={grant} onChange={e=>assign(e.target.value)}>
            <option value="">담당자 지정 안 함</option>
            {people.map(m=><option key={m.grantId} value={m.grantId}>{m.name} · {m.role==="view"?"열람":"편집"}</option>)}
          </select>}
          <button className="primary" disabled={!comment.trim()||!!base&&limited&&base!==doc.head} onClick={()=>void submit(false)}>의견 등록</button>
          {!limited&&doc.final!==doc.head&&(doc.reviewing||people.some(m=>m.role!=="view"))&&
            <button className="secondary" disabled={!doc.reviewing&&!people.some(m=>m.role!=="view"&&m.grantId===grant)}
              onClick={()=>void submit(true)}>{doc.reviewing?"검토 완료":"담당자에게 검토 요청"}</button>}
        </fieldset>}
        {message&&<p role="status">{message}</p>}
        {limited?<p>공유 문서함 구성원만 저장본 의견과 담당자 목록을 볼 수 있습니다.</p>:failed?<p role="alert">의견을 열 수 없습니다. 공유 권한을 확인한 뒤 다시 시도하세요.</p>:
          notes===undefined?<p role="status">의견을 불러오는 중…</p>:!notes.length?<p>등록된 의견이 없습니다.</p>:
          <><b>미해결 의견 {notes.filter(n=>!n.done).length}개</b><ReviewList notes={notes}/></>}
      </div>
    </Modal>,document.body)}
  </>;
}
// One cache per signed-in workspace, never persisted or sent before submission.
export type ReviewDrafts=Map<string,{source:string;byVersion:Map<string,string>}>;
export type TeamClient={onExpired?:()=>void;apiRoot:string;headers:Record<string,string>;drafts?:ReviewDrafts;openPanel?:(target:PanelTarget,clickedAt?:number)=>Promise<void>};
export type TeamLink={token?:string;invited?:boolean;invite?:boolean;team:string;doc:string;source:string};
export async function bindShare(client:TeamClient, payload:{source:string;invitation?:ReturnType<typeof invitationFields>}|{workspace:string;invitation?:ReturnType<typeof invitationFields>}):Promise<TeamLink>{
  const {team}=await request(client,"/bind","POST",payload);
  const invited="invitation" in payload&&!!payload.invitation;
  return {team,doc:"",source:"",invited,invite:!invited};
}
export function teamLocation(hash=location.hash):TeamLink|undefined{
  const invite=/^#invite=(W[a-f0-9]{16})\.([0-9a-f]{64})$/.exec(hash);
  if(invite)return {team:invite[1],token:invite[2],doc:"",source:""};
  const match=/^#team=(W[a-f0-9]{16})\.(T[a-f0-9]{16})\.(D[a-f0-9]{16})$/.exec(hash);
  if(match)return {team:match[1],doc:match[2],source:match[3]};
}
const roleName={owner:"관리자",edit:"편집자",view:"열람자"};
const roles=<><option value="edit">편집자 · 문서 수정</option><option value="view">열람자 · 보기와 다운로드</option></>;
import {localTime,versionLabel} from "./versionLabel";
const canEdit=(role:Role)=>role==="edit"||role==="owner";

export class HandoffError extends Error {
  constructor(readonly code:string){super(code);}
}

export async function request(client:TeamClient,path:string,method="GET",body?:unknown){
  const file=body instanceof File ? body : null;
  const form=body instanceof FormData?body:null;
  const headers:Record<string,string>=form?{}:file ? {"X-Filename":encodeURIComponent(file.name)} : {"Content-Type":"application/json"};
  if(method==="GET" && path.endsWith("/download")) {
    return downloadFile(client.apiRoot+"/teams"+path,{...client.headers,...headers},async r=>{
      if(r.status===401)client.onExpired?.();
      if(!r.ok)throw Error("공유 권한이나 자료가 변경되었습니다. 업무공간을 다시 열어 주세요.");
      return downloadBlob(r);
    });
  }
  const r=await fetch(client.apiRoot+"/teams"+path,{method,headers:{...client.headers,...headers},
    body:form??file??JSON.stringify(body)});
  if(!r.ok){
    if(r.status===401)client.onExpired?.();
    if(path==="/weekly/handoff"||path.startsWith("/weekly/destinations?")){
      const code=(await r.json().catch(()=>null))?.detail;
      throw new HandoffError(r.status===429?"limited":typeof code==="string"?code:"");
    }
    if(path==="/weekly/plan"||path==="/weekly/plan/schedule"||path==="/weekly/plan/update"||path.split("?")[0]==="/weekly/department"||path==="/weekly/department/automation"||path.startsWith("/weekly/department/revision")){
      const reasons:Record<string,string>={
        weekly_plan_changed:"자료나 작성 기간이 달라졌습니다. 새로고침한 뒤 전송할 자료를 확인하세요.",
        weekly_plan_revision:"변경할 위치를 확인할 수 없어 저장본을 그대로 두었습니다. 제출 자료와 저장본을 확인하거나 전체 계획을 다시 작성하세요.",
        weekly_plan_permission:"자료 사용 권한이 바뀌었습니다. 업무공간에서 AI 사용 권한을 확인하세요.",
        weekly_plan_material:"선택한 자료에서 읽을 수 있는 본문이 없습니다. 다른 자료를 선택하세요.",
        weekly_plan_unit:"연락처를 빼고 과·국·실 이름만 한 줄로 입력해 주세요.",
        weekly_plan_size:"선택한 자료가 모델에 한 번에 보낼 수 있는 분량을 넘습니다. 참고 자료를 줄여 주세요.",
        weekly_plan_format:"AI 응답 형식을 읽을 수 없어 새 초안을 저장하지 않았습니다. 다시 시도해 주세요.",
        weekly_plan_evidence:"작성한 내용의 근거를 확인하지 못했습니다. 참고할 자료와 일정을 확인하고 다시 시도하세요.",
        weekly_plan_busy:"이미 초안을 작성하고 있습니다. 잠시 후 새로고침해 보세요.",
        weekly_plan_model:"AI를 사용할 수 없습니다. 잠시 후 다시 시도하세요.",
        weekly_plan_render:"한글 문서를 만들지 못했습니다. 계획 파일을 확인하고 다시 시도하세요.",
        weekly_plan_empty:"다음 주에 할 일을 찾지 못했습니다. 추진 일정이 담긴 자료를 더해 주세요."
      };
      const code=(await r.json().catch(()=>null))?.detail;
      if(typeof code==="string"&&Object.hasOwn(reasons,code))throw Error(reasons[code]);
      throw Error("주간업무계획을 처리하지 못했습니다. 새로고침해 저장 상태를 확인하세요.");
    }
    if(path==="/redeem-link")throw Error(r.status===409?"이미 참여 중이거나 받은 초대가 있습니다.":"만료·취소되었거나 이미 사용한 초대 링크입니다. 초대자에게 새 링크를 요청하세요.");
    if(path==="/coauthor"||path==="/coauthor/upload"){
      if(r.status===413)throw Error("64MB 이하의 파일을 선택해 주세요.");
      if(form&&r.status===422)throw Error("한글 문서(.hwpx)의 형식과 제목, 암호를 확인해 주세요.");
      if(r.status===404)throw Error("초대할 동료의 가입 이메일을 확인해 주세요.");
      if(r.status===409)throw Error((await r.json()).detail==="filename_taken"?"같은 이름의 파일이 있습니다. 다른 제목을 입력해 주세요.":"다른 계정을 초대해 주세요.");
      if(r.status===422)throw Error("문서 제목과 입장 암호를 확인해 주세요.");
    }
    const invite=path.endsWith("/members")||(path==="/bind"&&!!body&&typeof body==="object"&&"invitation" in body);
    if(invite && r.status===404)throw Error("동료를 다시 선택하거나 가입 이메일을 확인해 주세요.");
    if(invite && r.status===409)throw Error("이미 초대했거나 참여 중인 계정입니다.");
    if(r.status===409){
      if(path.startsWith("/forms/collection/")&&path.endsWith("/access"))
        throw Object.assign(Error("수신 설정이 변경되었습니다."),{status:409});
      const code=(await r.json().catch(()=>null))?.detail;
      if(code==="history_live")throw Error("공동편집 중에는 복원하거나 교체할 수 없습니다. 공동편집을 시작한 사람이나 관리자가 저장하고 모두의 편집을 종료한 뒤 다시 시도하세요.");
      if(code==="history_draft")throw Error("소유자의 개인 임시본이 남아 있습니다. 소유자가 업무공간에서 임시본을 저장한 뒤 다시 열어 주세요.");
      if(code==="shared_history")throw Error("최신 저장본과 진행 중인 공동편집을 확인하세요. 공유 종료 전에는 초대와 참여자를 정리해 주세요.");
      if(path.endsWith("/versions"))throw Error("저장본 또는 확정 상태가 변경되었습니다. 갱신된 버전 기록에서 다시 선택하세요.");
      if(path.endsWith("/ai"))throw Error("소유자가 이 저장본의 모델 사용을 허용해야 합니다. 다른 자료의 사용 제한도 확인하세요.");
      if(code==="DUPLICATE_WINDOW")throw Error("다른 창에서 이 문서를 편집 중입니다. 그 창에서 나간 뒤 다시 열어 주세요.");
      if(code==="LIMIT")throw Error("지금은 공동편집에 참여할 자리가 없습니다.");
      throw Error("작업 상태가 바뀌었습니다. 최신 버전이나 선택 영역을 다시 확인해 주세요.");
    }
    if(r.status===413)throw Error("파일 크기가 허용 범위를 넘었습니다.");
    if(r.status===422){
      if(!path||(method==="PUT"&&/^\/W[a-f0-9]+$/.test(path)))throw Error("공유 공간 이름을 확인해 주세요.");
      const reasons:Record<string,string>={
        collection_deadline:"제출 기한이 지났습니다. 한국시간 기준 오늘부터 선택하세요.",
        collection_roster_bracket:"수신처의 여는 괄호와 닫는 괄호가 맞지 않습니다. 괄호를 고친 뒤 다시 확인하세요. 명단은 변경되지 않았습니다.",
        collection_roster:"공문이나 명단을 읽을 수 없습니다. HWPX 형식 또는 붙여넣은 표를 확인하세요.",
        collection_template:"원본 HWPX를 읽을 수 없습니다. 한글에서 HWPX로 다시 저장한 뒤 선택하세요.",
        OPEN_UNSUPPORTED_CONTENT:"온편집이 지원하지 않는 요소가 있어 공동편집을 시작하지 못했습니다. 업무공간의 원본은 그대로입니다.",
        OPEN_INVALID_IMAGE:"파일의 그림이나 미리보기를 읽을 수 없습니다.",
        OPEN_INVALID_XML:"한글 문서 내부 구조를 확인할 수 없습니다.",
        OPEN_RESOURCE_LIMIT:"문서 크기 또는 복잡도가 공동편집 처리 한도를 넘었습니다.",
        OPEN_IMAGE_PIXEL_LIMIT:"내장 그림 한 장이 공동편집 처리 한도를 넘었습니다.",
        OPEN_IMAGE_TOTAL_LIMIT:"미리보기를 포함한 그림 전체가 공동편집 처리 한도를 넘었습니다.",
        OPEN_UNSAFE_ENTRY:"파일 내부 구성을 안전하게 확인할 수 없습니다.",
        OPEN_DUPLICATE_ENTRY:"파일 내부에 중복된 항목이 있어 공동편집을 시작하지 못했습니다.",
        OPEN_CORRUPT_CONTAINER:"문서 압축을 풀 수 없습니다. 원본을 다시 확인하세요.",
        OPEN_FORMAT_MISMATCH:"파일 내용이 HWPX 형식과 일치하지 않습니다.",
        OPEN_CHECK_FAILED:"온편집이 문서 내용과 배치를 확인하지 못해 공동편집을 시작하지 않았습니다.",
        NO_SAFE_TARGET:"함께 편집할 수 있는 본문이 없습니다. 원본을 내려받아 확인하세요.",
        READ_ONLY:"읽기 전용 문서입니다. 저장본을 내려받아 확인하세요.",
        ROUNDTRIP_DRIFT:"다시 저장할 때 원문이 달라질 수 있어 공동편집을 시작하지 않았습니다.",
        EXPORT_CHECK_FAILED:"공동 작업본 검증에 실패했습니다. 이전 저장본과 공동편집을 유지합니다.",
        FILENAME:"온편집에서 열 수 없는 파일 이름입니다. 파일 이름을 확인하세요."
      };
      const error=await r.json().catch(()=>null);
      const reason=error?.detail;
      if(typeof reason==="string"&&Object.hasOwn(reasons,reason))throw Error(reasons[reason]);
      if(path.endsWith("/panel/join"))throw Error("온편집에서 이 문서를 확인하지 못해 공동편집을 시작하지 못했습니다.");
      throw Error("요청 내용을 확인해 주세요.");
    }
    if(r.status===410)throw Error("공동편집이 종료되었습니다. 문서 목록을 새로고침해 마지막 저장본을 확인하세요.");
    if(r.status>=500)throw Error("연결하지 못했습니다. 저장 상태를 확인한 뒤 다시 시도해 주세요.");
    throw Error("공유 권한이나 자료가 변경되었습니다. 업무공간을 다시 열어 주세요.");
  }
  return path.endsWith("/download")? r.blob():r.json();
}

type Person={key:string;name:string;hint:string};
export function invitationFields(fields:FormData){
  const role=String(fields.get("role"));
  return fields.has("person")
    ?{role,person:String(fields.get("person")),query:String(fields.get("query"))}
    :{role,email:String(fields.get("email")??"").trim()};
}

export function MemberPicker({client,initial}:{client:TeamClient;initial?:boolean}){
  const [text,type]=useState("");
  const [chosen,select]=useState<Person>();
  const [results,show]=useState<Person[]|null>();
  const input=useRef<HTMLInputElement>(null);
  const term=text.trim();
  const search=!chosen&&term.length>0&&!term.includes("@")&&term.length<=80;
  function clear(){
    type("");select(undefined);show(undefined);
  }
  useEffect(()=>{
    const form=input.current?.form;
    form?.addEventListener("reset",clear);
    return ()=>form?.removeEventListener("reset",clear);
  },[]);
  useEffect(()=>{
    if(!search)return;
    let current=true;
    const timer=setTimeout(()=>{
      request(client,"/member-search","POST",{query:term}).then(
        rows=>{if(current)show(rows);},()=>{if(current)show(null);}
      );
    },200);
    return ()=>{current=false;clearTimeout(timer);};
  },[client,term,search]);
  return <div className="member-picker">
    <label>초대할 동료
      <input ref={input} required data-initial-focus={initial} autoComplete="off"
        aria-label="이름 또는 이메일" placeholder="이름 일부 또는 이메일 주소"
        name={chosen?undefined:"email"} type={chosen||!term.includes("@")?"text":"email"}
        value={chosen?chosen.name+" · "+chosen.hint:text} readOnly={!!chosen}
        pattern={chosen?undefined:"[^@\\s]+@[^@\\s]+"}
        title="검색 결과에서 동료를 선택하거나 이메일 주소를 입력하세요."
        onChange={e=>{if(e.target.value.trim()!==term)show(undefined);type(e.target.value);}}/>
    </label>
    {chosen&&<>
      <input type="hidden" name="person" value={chosen.key}/>
      <input type="hidden" name="query" value={term}/>
      <button type="button" className="member-clear" aria-label="선택 취소" onClick={()=>{clear();input.current?.focus();}}>×</button>
    </>}
    {search&&<div className="member-results">
      {results?.map(person=><button type="button" key={person.key} className="member-result"
        onClick={()=>select(person)}><strong>{person.name}</strong><small>{person.hint}</small></button>)}
      <small role="status">{results===null?"검색할 수 없습니다. 이메일 주소로 초대해 주세요.":!results?"검색 중…":
        !results.length?"일치하는 회원이 없습니다. 이메일 주소를 확인해 주세요.":results.length===10?"이름을 더 입력하면 결과가 좁혀집니다.":""}</small>
    </div>}
  </div>;
}

type LinkStatus={accepted?:number;members?:boolean;download?:boolean;linkId?:string;active:boolean;matches:boolean;expires?:number;role?:"edit"|"view";participants?:{grantId:string;name:string;hint?:string}[]};
export function useLinkStatus(client:TeamClient,path:string,url:string,busy:boolean,expired:()=>void){
  const [status,mark]=useState<LinkStatus|null>();
  const callback=useRef(expired);
  callback.current=expired;
  useEffect(()=>{
    if(!path||busy){mark(undefined);return;}
    let seq=0;
    mark(undefined);
    const refresh=()=>{
      const current=++seq;
      const token=url?url.split(".").at(-1):"";
      request(client,path,"POST",{token}).then(result=>{
        if(seq!==current)return;
        mark(result);
        if(url&&!result.matches)callback.current();
      }).catch(()=>{if(seq===current)mark(null);});
    };
    const changed=(e:StorageEvent)=>{if(e.key==="galpi-link-change")refresh();};
    refresh();
    window.addEventListener("focus",refresh);
    window.addEventListener("storage",changed);
    const timer=setInterval(()=>{if(!document.hidden)refresh();},30000);
    return ()=>{seq++;clearInterval(timer);window.removeEventListener("focus",refresh);window.removeEventListener("storage",changed);};
  },[client,path,url,busy]);
  return status;
}
export function linkChanged(){
  try{localStorage.setItem("galpi-link-change",String(Date.now()));}catch{/* refresh on focus */}
}

export function LinkInvite({client,team,source,workspace,created,working,permission,onPermission}:{
  permission?:string;onPermission?:(role:string)=>void;
  client:TeamClient;team?:string;source?:string;workspace?:string;
  created?:()=>void;working?:(busy:boolean)=>void;
}){
  const [addresses,store]=useState<Record<string,string>>({});
  const [id,identify]=useState(team);
  const [localRole,change]=useState("edit");
  const role=permission??localRole;
  const value=addresses[role]??"";
  const set=(url:string)=>store(old=>({...old,[role]:url}));
  const [status,say]=useState("");
  const [busy,lock]=useState(false);
  const link=useLinkStatus(client,id?"/"+id+"/invite-status?role="+role:"",value,busy,()=>{set("");say("링크가 만료되었거나 변경되었습니다.");});
  async function issue(revoke=false){
    if(busy||(id&&!link))return;
    lock(true);working?.(true);say("");
    try{
      if(revoke){
        await request(client,"/"+id+"/invite-link?role="+role,"DELETE");
        set("");say("기존 링크를 해제했습니다.");return;
      }
      const result=id?await request(client,"/"+id+"/invite-link","POST",{role}):
        await request(client,"/bind","POST",{source,workspace,linkRole:role});
      identify(result.team);created?.();
      set(location.origin+"/#invite="+result.team+"."+result.token);
    }catch(e){say((e as Error).message);}
    finally{lock(false);working?.(false);linkChanged();}
  }
  const content=<>
    <p>{workspace?"메모와 직접 등록한 현재·향후 파일이 공유됩니다. 하위 공간과 개인 대화는 제외됩니다. ":""}참여 시 기존 공동 작업본도 볼 수 있습니다. 로그인한 회원 1명이 7일 안에 수락할 수 있습니다. 같은 권한의 링크만 교체됩니다.</p>
    <div className="team-bar">
      <select aria-label="링크 참여 권한" disabled={busy} value={role} onChange={e=>{(onPermission??change)(e.target.value);say("");}}>{roles}</select>
      {id&&!link?<small role="status">{link===null?"초대 상태를 확인하지 못했습니다. 다시 열어 주세요.":"초대 상태 확인 중…"}</small>:link?.active?<>
        <b>{link.role==="view"?"열람자":"편집자"} 초대 링크</b>
        {link.expires&&<small>{localTime(link.expires*1000)} 만료</small>}
        <button type="button" disabled={busy||!link.role} onClick={()=>void issue()}>재발급</button>
        <button className="team-link" type="button" disabled={busy} onClick={()=>void issue(true)}>링크 해제</button>
      </>:<>
        {link?.accepted&&<small>수락 완료 · {localTime(link.accepted*1000)}</small>}
        <button className="primary" type="button" disabled={busy} onClick={()=>void issue()}>회원 1회 초대 링크 만들기</button>
      </>}
    </div>
    {value&&link?.matches&&<InviteCopy key={value} url={value} label="초대 링크"/>}
    {status&&<small role="status">{status}</small>}
  </>;
  return team?<details className="invite-link"><summary>링크로 초대</summary>{content}</details>:content;
}

function AcceptLink({client,link,done}:{client:TeamClient;link:TeamLink;done:(id:string)=>void}){
  const [info,set]=useState<{title:string;file:boolean;role:Role}>();
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const {team,token}=link;
  useEffect(()=>{
    let active=true;
    request(client,"/redeem-link","POST",{team,token,accept:false}).then(r=>{if(active)set(r);})
      .catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[client,team,token]);
  return <div className="team-card">
    {error?<p role="alert">{error}</p>:info?<><h3>{info.title}</h3>
      <p>{info.file?"이 문서":"이 업무공간"}에 {roleName[info.role]}로 참여합니다.</p>
      <button className="primary" disabled={busy} onClick={async()=>{
        lock(true);
        try{await request(client,"/redeem-link","POST",{team,token,accept:true});done(team);}
        catch(e){fail((e as Error).message);lock(false);}
      }}>초대 수락</button></>:<p>초대를 확인하고 있습니다.</p>}
    <button className="secondary" disabled={busy} onClick={()=>done("")}>목록으로</button>
  </div>;
}

const hasReceived=(rows:Team[])=>rows.some(t=>t.joined&&t.role!=="owner");
export function useInvitationCount(client?:TeamClient){
  const [result,set]=useState<{client:TeamClient;count:number;received:boolean}>();
  const [inPanel,panel]=useState(false);
  const update=useCallback((count:number,received:boolean)=>{
    if(client)set(old=>old?.client===client&&old.count===count&&old.received===received?old:{client,count,received});
  },[client]);
  useEffect(()=>{
    // The open shared workspace already loads this directory on every refresh.
    if(!client||inPanel)return;
    let active=true,sequence=0,expired=false,checking=false;
    const scoped={...client,onExpired:()=>{expired=true;client.onExpired?.();}};
    const check=()=>{
      if(document.hidden||expired||checking)return;
      checking=true;
      const current=++sequence;
      request(scoped,"?invitation_count=true").then((data:{count:number;received?:boolean}|Team[])=>{
        // During a rolling upgrade the previous server still sends its directory.
        if(active&&current===sequence)update(Array.isArray(data)?data.filter(t=>!t.joined).length:data.count,Array.isArray(data)?hasReceived(data):!!data.received);
      }).catch(()=>{}).finally(()=>{checking=false;});
    };
    check();
    window.addEventListener("focus",check);
    const timer=window.setInterval(check,60000);
    return ()=>{active=false;clearInterval(timer);window.removeEventListener("focus",check);};
  },[client,inPanel,update]);
  return {received:result?.client===client&&!!result?.received,count:result?.client===client?result?.count??0:0,update,panel};
}

// Link participation allows reentry for this document only. Never treat it as
// team membership, a copy destination, or a grant for unrelated documents.
type LinkedDocument=PanelTarget & {inviter?:string};
export function useLinkedDocuments(client:TeamClient,enabled:boolean,revision?:number){
  const [state,set]=useState<{client:TeamClient;items:LinkedDocument[];error?:string}>();
  useEffect(()=>{
    if(!enabled||!client.openPanel)return;
    let seq=0;
    const refresh=()=>{
      const current=++seq;
      request(client,"/link-documents").then(({items})=>{
        if(seq===current)set({client,items});
      }).catch(()=>{
        if(seq===current)set({client,items:[],error:"공동편집에 참여한 문서를 불러오지 못했습니다."});
      });
    };
    refresh();
    const changed=(e:StorageEvent)=>{if(e.key==="galpi-link-change")refresh();};
    window.addEventListener("storage",changed);
    // Teams already invalidates its revision on focus.
    if(revision===undefined)window.addEventListener("focus",refresh);
    return ()=>{
      seq++;
      window.removeEventListener("storage",changed);
      window.removeEventListener("focus",refresh);
    };
  },[client,enabled,revision]);
  return enabled&&state?.client===client?state:{items:[],error:undefined};
}
export function LinkedDocuments({items,open,busy}:{items:LinkedDocument[];open:(target:PanelTarget)=>void;busy:boolean}){
  if(!items.length)return null;
  return <section className="linked-documents">
    <b>공동편집에 참여한 문서</b>
    {items.map(t=><button type="button" className="team-bar team-open team-list-row"
      key={t.doc.id} disabled={busy} aria-label={t.doc.name+" 다시 열기"} onClick={()=>open(t)}>
      <Icon name="editor" size={17}/><span>{t.doc.name}{t.inviter&&<small>{t.inviter}님의 초대</small>}</span><small>다시 열기</small>
    </button>)}
  </section>;
}

type SpaceChat={model:string;modelLabel:string;goChat:(id:string)=>void};
type Props=SpaceChat & {cancelPublish?:()=>void;backToSearch?:()=>void;pins:{id:string}[];changed:()=>void;client:TeamClient;invitations:ReturnType<typeof useInvitationCount>;publish?:Doc;link?:TeamLink};
export function Teams({model,modelLabel,goChat,backToSearch,cancelPublish,pins,changed,client,publish,link,invitations:{update,panel}}:Props){
  const [teams,list]=useState<Team[]>([]);
  const [loaded,markLoaded]=useState(false);
  const [id,select]=useState(link?.token?"":link?.team??"");
  const [target,forgetTarget]=useState(link);
  const panelRoot=useRef<HTMLDivElement>(null);
  const lastRow=useRef<HTMLElement|null>(null);
  const previous=useRef("");
  useEffect(()=>{
    if(previous.current===id)return;
    previous.current=id;
    const handle=requestAnimationFrame(()=>{
      const el=panelRoot.current;
      if(id)el?.querySelector<HTMLButtonElement>("button.team-link")?.focus();
      else if(lastRow.current?.isConnected)lastRow.current.focus();
      else (el?.querySelector<HTMLButtonElement>(".team-list-row")??el?.querySelector<HTMLButtonElement>("button[aria-pressed=true]"))?.focus();
    });
    return ()=>cancelAnimationFrame(handle);
  },[id]);
  const [filter,setFilter]=useState<"mine"|"received">();
  const [search,setSearch]=useState("");
  const [error,fail]=useState("");
  const [notice,say]=useState(link?.invited?"초대를 보냈습니다. 상대방이 업무공간의 공유 문서함에서 수락하면 함께 작업할 수 있습니다.":"");
  const [busy,lock]=useState(false);
  const [revision,reload]=useState(0);
  const team=teams.find(t=>t.id===id&&t.joined);
  const refreshTeam=useCallback(()=>reload(x=>x+1),[]);
  const lastRole=useRef<{id:string;role:Role}>(undefined);
  useEffect(()=>{
    if(team&&lastRole.current?.id===team.id&&lastRole.current.role!==team.role)
      say("내 권한이 변경됐습니다. 현재 권한은 "+roleName[team.role]+"입니다.");
    lastRole.current=team;
  },[team]);
  useEffect(()=>{
    panel(true);
    const refresh=()=>reload(x=>x+1);
    const changed=(ev:StorageEvent)=>{if(ev.key==="galpi-access-change")refresh();};
    window.addEventListener("storage",changed);
    window.addEventListener("focus",refresh);
    const timer=window.setInterval(()=>{if(!document.hidden)refresh();},60000);
    return ()=>{panel(false);clearInterval(timer);window.removeEventListener("storage",changed);window.removeEventListener("focus",refresh);};
  },[panel]);
  useEffect(()=>{
    let active=true;
    request(client,"").then((t:Team[])=>{
      if(!active)return;
      // Do not revive a former grant's local drafts when access changes.
      if(client.drafts){
        const allowed=new Set(t.filter(row=>row.joined&&row.role!=="view").map(row=>row.grantId));
        for(const key of client.drafts.keys())if(!allowed.has(key.split("/")[0]))client.drafts.delete(key);
      }
      markLoaded(true);list(t);update(t.filter(row=>!row.joined).length,hasReceived(t));
      if(id&&!t.some(row=>row.id===id&&row.joined)){
        accessChanged();
        fail("공유가 종료되었거나 접근 권한이 변경되었습니다.");forgetTarget(undefined);setFilter("received");select("");
      }
    }).catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[client,revision,id,update]);
  async function run(action:()=>Promise<void>){
    if(busy)return;
    lock(true);fail("");say("");
    try{await action();reload(x=>x+1);}
    catch(e){fail(e instanceof Error?e.message:"다시 시도해 주세요.");reload(x=>x+1);}
    finally{lock(false);}
  }
  const [sent,shared]=useState(false);
  const [newSpace,setNewSpace]=useState<string>();
  const [destination,setDestination]=useState<Team>();
  const linked=useLinkedDocuments(client,!id&&!target?.token&&(!publish||sent),revision);
  function choose(t:Team){
    if(publish&&!sent){
      setDestination(t);
    }else{select(t.id);say("");fail("");}
  }
  if(target?.token)return <div className="team-panel"><AcceptLink client={client} link={target} done={next=>{
    forgetTarget(undefined);select(next);reload(n=>n+1);
  }}/></div>;
  const folders=teams.filter(t=>t.joined&&!t.parent&&(!publish||sent||(!t.kind&&canEdit(t.role))));
  const side=filter??(linked.items.length||folders.some(t=>t.role!=="owner")?"received":"mine");
  const term=side==="received"?search.trim().normalize().toLowerCase():"";
  const matches=(name:string)=>!term||name.normalize().toLowerCase().includes(term);
  const rows=folders.filter(t=>(t.role==="owner")===(side==="mine")&&matches(t.title+" "+t.creator));
  const linkRows=linked.items.filter(t=>matches(t.doc.name+" "+(t.inviter??"")));
  function opensEditor(t:Team){
    return (!publish||sent)&&t.kind==="file"&&!!t.doc&&!!client.openPanel&&canEdit(t.role)&&/\.hwpx$/i.test(t.title);
  }
  function openRow(t:Team){
    if(!opensEditor(t))return choose(t);
    const clickedAt=performance.now();
    void run(async()=>{
      const current:Library=await request(client,"/"+t.id+"?focus="+t.doc);
      const doc=current.docs.find(d=>d.id===t.doc);
      if(!doc||!current.live||!current.panel||!canEdit(current.role))return choose(t);
      await client.openPanel!({...current.panel,team:t.id,doc,owner:current.role==="owner",allowPrint:true},clickedAt);
    });
  }
  function row(t:Team){
    const pinned=pins.some(p=>p.id===t.id);
    return <div className="inbox-row" key={t.id}>
      <button className="team-card team-bar team-open team-list-row" onClick={e=>{lastRow.current=e.currentTarget;openRow(t);}}>
        <Icon name={t.kind==="file"?"file":"folder"}/><span><b>{t.title}</b>
        <small>{t.role==="owner"?(t.location?"내 업무공간 · "+t.location:"내가 관리함"):t.creator+" · "+roleName[t.role]}</small></span>
        {opensEditor(t)&&<strong className="inbox-open-label">공동편집</strong>}
      </button>
      {(!publish||sent)&&<>
        {t.role!=="owner"&&t.kind!=="file"&&<button className="team-link" onClick={()=>void run(async()=>{
          await request(client,"/"+t.id+"/shortcut",pinned?"DELETE":"PUT");changed();
        })}>{pinned?"바로가기 제거":"바로가기 추가"}</button>}
        <button className="icon-btn" title="공유 관리 및 상세 보기" aria-label={t.title+" 상세 보기"} onClick={e=>{lastRow.current=e.currentTarget;choose(t);}}>상세</button>
      </>}
    </div>;
  }
  const pending=teams.filter(t=>!t.joined);
  return <div ref={panelRoot} className="team-panel">
    <div className="team-bar">
      {backToSearch?<button className="team-link" onClick={backToSearch}>‹ 검색 결과로</button>:id?<button className="team-link" onClick={()=>{select("");forgetTarget(undefined);say("");fail("");}}>
        ‹ 공유 문서함</button>:<h3>{publish&&!sent?"복사할 공유 공간 선택":"공유 문서함"}</h3>}
      <button className="icon-btn" aria-label="공유 문서함 새로고침" onClick={()=>void run(async()=>{})}><Icon name="refresh" size={17}/></button>
    </div>
    <span className="team-sr" role="status" aria-atomic="true">받은 초대 {pending.length}건</span>
    {error&&<p role="alert" className="workspace-feedback">{error}</p>}
    {notice&&<p role="status" className="workspace-feedback">{notice}</p>}
    <fieldset disabled={busy}>
      {!loaded&&!error?<p role="status">공유 문서함을 불러오는 중…</p>:team?<TeamDetail modelLabel={modelLabel} model={model} goChat={goChat} childrenTeams={teams.filter(row=>row.parent===team.id)} renderRow={row} key={team.grantId} {...{client,team,revision,refreshTeam,run,say,fail}} link={target?.team===id?target:undefined} back={()=>{if(team.role!=="owner")forgetTarget(undefined);setFilter("received");select("");}}/>:
      <>
        {!!pending.length&&<h3>받은 초대</h3>}
        {pending.map(t=><div key={t.id} className="team-card team-bar">
          <span><b>{t.title}</b><small>{t.creator}님의 초대 · {roleName[t.role]}</small>
            <small id={"scope-"+t.id}>{t.kind==="file"?"이 파일의 공유 이력과 이후 저장본만 볼 수 있습니다.":t.kind==="workspace"?"업무 메모와 이 공간의 기존·신규 문서와 공유 이력을 볼 수 있습니다.":"수락하면 미확정 이전 버전까지 내려받고 기존 검토 의견을 읽을 수 있습니다."}</small></span>
          <button onClick={()=>void run(async()=>{await request(client,"/"+t.id+"/members/"+t.grantId,"PUT",{action:"remove"});say("초대를 거절했습니다.");})}>거절</button>
          <button className="primary" aria-describedby={"scope-"+t.id} onClick={()=>void run(async()=>{
            await request(client,"/"+t.id+"/members/"+t.grantId,"PUT",{action:"accept"});say("초대를 수락했습니다.");if(!publish||sent)select(t.id);
          })}>수락</button>
        </div>)}
        {publish&&!sent&&<>
          <button className="secondary" disabled={busy} onClick={cancelPublish}>취소</button>
          <p>{publish.name} · v{publish.version} 사본을 추가할 공간을 선택하세요.</p>
          <button className="secondary" onClick={()=>setNewSpace("")}>새 공유 공간 만들기</button>
          {newSpace!==undefined&&<Modal title="새 공유 공간" variant="organize" close={()=>{if(!busy)setNewSpace(undefined);}}>
            <form className="panel-body" onSubmit={e=>{
              e.preventDefault();
              if(!newSpace.trim())return;
              void run(async()=>{
                await request(client,"","POST",{title:newSpace.trim()});
                setNewSpace(undefined);setFilter("mine");setSearch("");
                say("공간을 만들었습니다. 아래에서 선택하면 사본을 추가할 수 있습니다.");
              });
            }}>
              <label>공유 공간 이름<input data-initial-focus required maxLength={200} value={newSpace}
                onChange={e=>setNewSpace(e.target.value)}/></label>
              <p>나만 있는 빈 공간을 만듭니다. 문서는 따로 확인한 뒤 복사합니다.</p>
              {error&&<p role="alert">{error}</p>}
              <div className="organize-actions"><button type="button" disabled={busy} onClick={()=>setNewSpace(undefined)}>취소</button>
              <button type="submit" className="primary" disabled={busy||!newSpace.trim()}>만들기</button></div>
            </form>
          </Modal>}
          {destination&&<Modal title="공유 공간에 복사할까요?" variant="organize" close={()=>setDestination(undefined)}>
            <div className="panel-body">
              <p>{destination.title}에 {publish.name} v{publish.version} 사본을 추가합니다.</p>
              <p>미저장 변경과 개인 대화는 포함되지 않습니다. 개인 원본을 수정해도 팀 사본은 바뀌지 않습니다.</p>
              <div className="organize-actions"><button data-initial-focus onClick={()=>setDestination(undefined)}>취소</button>
                <button className="primary" disabled={busy} onClick={()=>void run(async()=>{
                  setDestination(undefined);
                  await request(client,"/"+destination.id+"/publish","POST",{source:publish.id});
                  shared(true);select(destination.id);say("팀 문서 v1으로 공유했습니다. 개인 원본은 그대로 유지됩니다.");
                })}>사본 추가</button></div>
            </div>
          </Modal>}
        </>}
        <div className="inbox-filters">
          <button aria-pressed={side==="received"} onClick={()=>setFilter("received")}>공유받음</button>
          <button aria-pressed={side==="mine"} onClick={()=>setFilter("mine")}>내가 공유함</button>
        </div>
        {side==="received"&&<>
          {(!!linked.items.length||!!search)&&<input type="search" className="inbox-search" value={search}
            onChange={e=>setSearch(e.target.value)} aria-label="공유받은 문서·폴더 검색" placeholder="문서명, 폴더명 또는 초대한 사람 검색"/>}
          {linked.error&&<p role="alert">{linked.error}</p>}
          <LinkedDocuments items={linkRows} busy={busy} open={target=>void run(async()=>{await client.openPanel!(target);})}/>
        </>}
        {rows.map(row)}
        {!rows.length&&(side==="mine"||(!linkRows.length&&!linked.error))&&<p className="team-empty">{term?"검색 결과가 없습니다.":publish&&!sent?"복사할 수 있는 공간이 없습니다. 새 공유 공간을 만들거나 다른 탭을 확인하세요.":side==="received"?"공유받은 파일이나 폴더가 없습니다.":"내 파일의 공동편집 버튼이나 업무공간 초대로 공유하세요."}</p>}
      </>}
    </fieldset>
  </div>;
}

type DetailProps=SpaceChat & {childrenTeams:Team[];renderRow:(t:Team)=>React.ReactNode;client:TeamClient;team:Team;link?:TeamLink;revision:number;refreshTeam:()=>void;run:(action:()=>Promise<void>)=>Promise<void>;
  say:(v:string)=>void;fail:(v:string)=>void;back:()=>void};
function TeamDetail({model,modelLabel,goChat,childrenTeams,renderRow,client,team,link,revision,refreshTeam,run,say,fail,back}:DetailProps){
  const [preview,previewFile]=useState<FileRow>();
  const callReader=useCallback((path:string,body?:object)=>request(client,path,body?"POST":"GET",body),[client]);
  const feedback=useVersionFeedback();
  const [ending,endDialog]=useState<FileRow>();
  const [decision,askVersion]=useState<{title:string;question:string;note:string;submit:()=>void}>();
  const [data,show]=useState<Library|null>();
  const [q,query]=useState("");
  const [offset,page]=useState(0);
  const [people,invite]=useState(!!link?.invite);
  const [spaceMenu,menu]=useState(false);
  const [access,chooseAccess]=useState("edit");
  const [leaving,askLeave]=useState(false);
  const [leaveState,setLeaveState]=useState<"checking"|"pending"|"ready">("checking");
  useEffect(()=>{
    if(!leaving)return;
    let active=true;
    const check=()=>void checkPending(client.headers["X-Galpi-Workspace"],team.id).then(pending=>{
      if(active)setLeaveState(pending?"pending":"ready");
    });
    check();
    const timer=setInterval(check,1800);
    return ()=>{active=false;clearInterval(timer);};
  },[leaving,team.id,client.headers["X-Galpi-Workspace"]]);
  const [manage,manageDoc]=useState("");
  const [blankName,nameBlank]=useState<string>();
  const creatingBlank=useRef(false);
  const [question,ask]=useState("");
  const [progress,report]=useState("");
  const [result,answer]=useState("");
  const pending=useRef<AbortController|undefined>(undefined);
  useEffect(()=>()=>pending.current?.abort(),[]);
  async function askSpace(){
    if(pending.current||!question.trim())return;
    const controller=new AbortController();
    pending.current=controller;
    report("질문 전송 중");answer("");
    try{
      const response=await postTurn(client.apiRoot+"/chats/new/send",client.headers,{
        text:question.trim(),files:[],model,approve:true,auto_tools:true,use_attached:true,
        shared_space:team.id,auto_sources:[]
      },{opening:true,common:true,preview:false,signal:controller.signal});
      const chat=response.headers.get("X-Galpi-Chat");
      if(!chat)throw Error("이 공간의 AI 이용 권한과 대화 모델을 확인하세요.");
      const saved=await readReply(response.body,{start:()=>{},progress:report,text:()=>{}});
      if(saved.status!=="completed")throw Error("질문 처리가 중단되었습니다. 자료와 권한을 확인하세요.");
      answer(chat);ask("");
    }catch(err){
      if(!controller.signal.aborted)throw err;
    }finally{
      pending.current=undefined;report("");
    }
  }
  const [focus,filter]=useState(link?.doc??"");
  const [current,expand]=useState(link?.doc??"");
  const [reading,read]=useState(link?.source??"");
  const [detail,info]=useState<History>();
  const [mention,tag]=useState("");
  useEffect(()=>tag(""),[current]);
  const [jumpToNotes,jump]=useState("");
  useEffect(()=>{
    if (!jumpToNotes || !detail || current!==jumpToNotes)return;
    const section=document.getElementById("notes-"+current);
    const target=section?.querySelector<HTMLElement>("[data-unresolved]")??section;
    target?.focus();
    target?.scrollIntoView({block:"center"});
    jump("");
  },[detail,current,jumpToNotes]);
  const versionPicker=useRef<HTMLInputElement>(null);
  const [localDrafts]=useState<ReviewDrafts>(()=>new Map());
  const drafts=client.drafts??localDrafts;
  const draftKey=team.grantId+"/"+current;
  const saved=drafts.get(draftKey);
  const reviewers=data?.members.filter(m=>m.joined&&m.role!=="view"&&m.grantId!==team.grantId)??[];
  const commentBase=reading||saved?.source||detail?.head||"";
  const draft=saved?.byVersion.get(commentBase)??"";
  const [,redraw]=useState(0);
  function remember(source:string,value?:string){
    const byVersion=drafts.get(draftKey)?.byVersion??new Map<string,string>();
    if(value!==undefined){
      if(value)byVersion.set(source,value);
      else byVersion.delete(source);
    }
    drafts.set(draftKey,{source,byVersion});
    redraw(n=>n+1);
  }
  function chooseVersion(source:string){
    remember(source);
    read(source);
  }
  const picker=useRef<HTMLInputElement>(null);
  const url="/"+team.id;
  useEffect(()=>{
    let active=true;
    const timer=setTimeout(()=>{request(client,url+"?offset="+offset+"&focus="+focus+"&q="+encodeURIComponent(q)).then(x=>{
      if(active)show(x);
    }).catch(e=>{if(active){fail(e.message);show(null);}});
    },q?220:0);
    return ()=>{active=false;clearTimeout(timer);};
  },[url,client,revision,q,offset,fail,focus]);
  useEffect(()=>{
    if(!current)return;
    let active=true;
    request(client,url+"/docs/"+current).then((x:History)=>{
      if(!active)return;
      if(focus&&link?.source&&!x.versions.some(v=>v.source===link?.source)){
        fail("요청한 저장본이 이 문서에 없습니다.");read("");filter("");
      }
      info(x);
    }).catch(e=>{if(active){fail(e.message);info(undefined);}});
    return ()=>{active=false;};
  },[current,url,client,revision,fail,focus,link]);
  // Refresh membership without re-running document search or downloading history.
  useEffect(()=>{
    if(!data)return;
    let active=true, running=false;
    const timer=window.setInterval(async()=>{
      if(document.hidden||running)return;
      running=true;
      try{
        const roster=await request(client,url+"?roster=true");
        if(active&&(data.role!==roster.role||JSON.stringify(data.members)!==JSON.stringify(roster.members)))refreshTeam();
      }catch{if(active)refreshTeam();}
      finally{running=false;}
    },5000);
    return ()=>{active=false;clearInterval(timer);};
  },[client,url,data,refreshTeam]);
  // Warm only the editor origin. Admission still requires a ready frame and a click.
  const liveOrigin=data?.panel?.origin;
  const [joining,setJoining]=useState("");
  useEffect(()=>{
    if(!liveOrigin || !client.openPanel)return;
    const link=document.createElement("link");
    link.rel="preconnect";
    link.href=liveOrigin;
    document.head.append(link);
    return ()=>link.remove();
  },[liveOrigin,client.openPanel]);
  if(data===null)return null;
  if(!data)return <p>공유 문서를 확인하고 있습니다.</p>;
  const owner=data.role==="owner",edit=canEdit(data.role);
  function change(m:Member,action:string){
    if(action==="remove"&&m.grantId!==team.grantId&&!confirm(m.name+"님의 초대 또는 접근 권한을 회수할까요?"))return;
    if(action==="transfer"&&!confirm(m.name+"님에게 관리를 넘길까요? 내 권한은 편집자로 바뀝니다."))return;
    void run(async()=>{await request(client,url+"/members/"+m.grantId,"PUT",{action});accessChanged();if(m.grantId===team.grantId){back();say("공유공간에서 나왔습니다.");}});
  }
  function newShared(){
    const title=blankName?.trim();
    if(!edit||!title||creatingBlank.current)return;
    const open=client.openPanel;
    const clickedAt=performance.now();
    void run(async()=>{
      creatingBlank.current=true;
      try {
        const saved=await request(client,url+"/blank","POST",{title});
        nameBlank(undefined);
        query("");page(0);filter("");
        say("새 문서를 팀에 저장했습니다. 편집창이 열리지 않으면 목록에서 공동편집을 누르세요.");
        const target=saved.team??team.id;
        const current:Library=await request(client,"/"+target+"?focus="+saved.doc);
        const doc=current.docs.find(d=>d.id===saved.doc);
        if(open && doc && current.live && current.panel && canEdit(current.role))await open({team:target,doc,...current.panel,owner,allowPrint:true},clickedAt);
      } finally {creatingBlank.current=false;}
    });
  }
  function upload(files:File[],doc?:FileRow){
    if(!files.length||!edit)return;
    void run(async()=>{
      const failed:string[]=[];
      for(const file of files){
        try{await request(client,url+"/upload"+(doc?"?doc="+doc.id+"&base="+doc.head:""),"POST",file);}
        catch(e){failed.push(file.name+" · "+(e as Error).message);}
      }
      if(failed.length)fail(failed.join(" / "));
      if(files.length>failed.length){say((files.length-failed.length)+"개 파일을 공유했습니다.");query("");page(0);filter("");}
    });
  }
  function live(doc:FileRow,action:"join"|"save"|"end",reviewMemos=false,confirmed=false){
    if(action==="join"){
      const open=client.openPanel;
      if(!data?.panel||!open)return;
      const target={team:team.id,doc,...data.panel,owner,reviewMemos,allowPrint:canEdit(data.role)};
      return void run(async()=>{
        setJoining(doc.id);
        try {await open(target);}
        finally {setJoining("");}
      });
    }
    if(action==="end"&&!confirmed){endDialog(doc);return;}
    void run(async()=>{
      const r=await request(client,url+"/docs/"+doc.id+"/live?base="+doc.head+"&action="+action+"&generation="+(doc.generation??""),"POST");
      if(action==="end"){
        linkChanged();
        say("저장하고 공동편집을 종료했습니다."+(r.number?" 마지막 저장본 v"+r.number:""));
      }else say(r.source===doc.head?"이미 저장된 버전입니다.":"공동 작업본을 새 버전으로 저장했습니다.");
    });
  }
  function download(d:FileRow,source:string){
    if(current===d.id&&reading&&reading!==source){
      const n=source===d.head?d.number:detail?.versions.find(v=>v.source===source)?.number;
      if(!confirm("보고 있는 버전과 다른 저장본 v"+n+"을 받습니다. 작업본 변경은 제외됩니다. 계속할까요?"))return;
    }
    void request(client,url+"/docs/"+d.id+"/"+source+"/download").then(blob=>{
      const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=d.name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }).catch(e=>fail(e.message));
  }
  return <>
    {preview&&!edit&&createPortal(<SharedReader call={callReader} team={team.id} grant={team.grantId}
      doc={preview.id} source={preview.head} name={preview.name+" · v"+preview.number}
      close={()=>previewFile(undefined)}/>,document.body)}
    {feedback.toast}
    {decision&&createPortal(<Modal title={decision.title} close={()=>askVersion(undefined)} variant="organize">
      <div className="panel-body"><p>{decision.question}</p>
        <p>{decision.note}</p>
        <button className="secondary" data-initial-focus onClick={()=>askVersion(undefined)}>취소</button>{" "}
        <button className="primary" onClick={()=>{askVersion(undefined);decision.submit();}}>{decision.title}</button>
      </div>
    </Modal>,document.body)}
    {ending&&<Modal title="모두의 편집을 종료할까요?" close={()=>endDialog(undefined)}>
      <div className="panel-body"><p>{ending.name} · 공동편집 링크와 링크로 받은 참여 권한도 종료됩니다. 참여자 모두 입력을 마쳤는지 확인하세요.</p>
      <button onClick={()=>endDialog(undefined)}>취소</button> <button className="danger" onClick={()=>{endDialog(undefined);live(ending,"end",false,true);}}>저장 후 편집 종료</button></div></Modal>}
    {team.kind==="workspace"&&<p>업무 메모와 이 공간에 직접 올린 파일을 공유합니다. 하위 업무공간은 별도로 초대하세요.</p>}
    <div className="team-bar"><h3>{team.kind==="file"?"공동 문서":team.title}</h3>
      {!owner&&!team.parent&&<button className="icon-btn" aria-label="공유공간 메뉴" aria-expanded={spaceMenu} onClick={()=>menu(!spaceMenu)}><Icon name="dots" size={18}/></button>}
      <button className="secondary" aria-expanded={people} onClick={()=>invite(!people)}><Icon name="user" size={16}/> 구성원 {data.members.filter(m=>m.joined).length}{owner?" · 초대":""}</button>
    </div>
    {team.kind==="workspace"&&<WorkspaceNote key={team.id} client={client} target={{team:team.id}}/>}
    {!owner&&spaceMenu&&<div className="team-card team-bar">
      <button className="danger" onClick={()=>{menu(false);setLeaveState("checking");askLeave(true);}}>공유공간 나가기</button>
    </div>}
    {!owner&&leaving&&createPortal(
      <Modal title="공유공간 나가기" close={()=>askLeave(false)} variant="team-leave">
        <div className="panel-body">
          <p>‘{team.title}’ 공유공간에서 나가시겠습니까? 나가면 이 공간의 문서를 볼 수 없습니다. 이미 전송된 수정과 의견은 남으며 정식 저장과는 별개입니다. 다른 창의 전송 상태는 이 브라우저에서 응답한 창만 확인할 수 있습니다. 입력 대기가 남았다면 취소하고 편집기에서 미전송 입력을 내려받으세요.</p>
          {leaveState!=="ready"&&<p role="status">{leaveState==="pending"?"같은 브라우저에 미반영 입력이 있습니다. 먼저 편집기에서 동기화를 확인하거나 입력을 백업하세요.":"미반영 입력 확인 중…"}</p>}
          {data.docs.map(d=><small key={d.id}>{d.name} · 마지막 저장본 v{d.number}{d.opened?" · 공동 작업본의 변경은 별도 저장 필요":""}</small>)}
          <div className="team-bar">
            <button className="secondary" data-initial-focus onClick={()=>askLeave(false)}>취소</button>
            <button className="primary" disabled={leaveState!=="ready"} onClick={()=>{askLeave(false);change(team,"remove");}}>공유공간 나가기</button>
          </div>
        </div>
      </Modal>, document.body)}
    {people&&<div className="team-card">
      {owner&&<form className="team-bar" onSubmit={e=>{
        e.preventDefault();const f=e.currentTarget;const fields=new FormData(f);
        void run(async()=>{await request(client,url+"/members","POST",invitationFields(fields));f.reset();say("상대방의 업무공간 → 공유 문서함에 초대가 표시됩니다.");});
      }}>
        <strong style={{flexBasis:"100%"}}>{team.kind==="file"?"이 파일만 초대합니다. 공유 이력과 이후 저장본을 내려받을 수 있습니다.":team.kind==="workspace"?"업무 메모와 이 공간에 직접 올린 파일, 이후 추가할 파일을 공유합니다. 하위 업무공간은 제외됩니다.":"초대받은 사람은 이 공간의 모든 문서와 이전 버전, 검토 의견을 볼 수 있고 원본을 내려받을 수 있습니다."}</strong>
        <small>지정한 회원이 로그인해 수락하면 기존 공동 작업본도 볼 수 있습니다. 회원 초대는 시간 제한이 없으며 수락 전 취소할 수 있습니다. 개인 대화와 하위 공간은 제외됩니다.</small>
        <MemberPicker key={team.id} client={client}/>
        <select name="role" aria-label="초대 권한" value={access} onChange={e=>chooseAccess(e.target.value)}>
          <option value="edit">편집자 · 문서 수정{!team.kind&&"과 파일 올리기"}</option>
          <option value="view">열람자 · 보기와 다운로드</option>
        </select>
        <button className="primary">{team.kind==="file"?"파일에 초대":team.kind?"업무공간에 초대":"공간에 초대"}</button>
      </form>}
      {team.kind&&<p>개인 대화, 기억, 임시본과 공유 전 개인 버전은 포함되지 않습니다.</p>}
      {owner&&<LinkInvite permission={access} onPermission={chooseAccess} key={team.id} client={client} team={team.id}/>}
      {data.members.map(m=><div key={m.grantId} className="team-bar team-member">
        <span>{m.name}{!m.joined&&" · 보낸 초대 · 수락 대기"}<small>{m.email}{!!m.inherited&&(m.direct?" · 업무공간 + 파일 초대":" · 업무공간에서 관리")}</small></span>
        {owner&&!m.inherited&&m.role!=="owner"?<>
          <select value={m.role} aria-label={m.name+" 권한"} onChange={e=>change(m,e.target.value)}>
            {roles}</select>
          {!team.kind&&!!m.joined&&m.role==="edit"&&<button className="team-link" onClick={()=>change(m,"transfer")}>관리 넘기기</button>}
          <button className="danger" onClick={()=>change(m,"remove")}>{m.joined?"내보내기":"초대 취소"}</button>
        </>:roleName[m.role]}
      </div>)}
      {owner&&team.kind&&!team.parent&&data.members.length===1&&<button className="danger" onClick={()=>{
        if(confirm(data.collection?"작성 링크와 초대를 해제할까요? 취합 업무와 제출 이력은 유지됩니다.":
          "공유를 종료할까요? 원본과 개인 버전은 유지되고 이 공유의 검토 의견은 닫힙니다. 별도 파일 초대는 유지됩니다."))
          void run(async()=>{await request(client,url+"/binding","DELETE");back();say("공유를 종료했습니다.");});
      }}>{data.collection?"작성 링크와 초대 해제":"공유 종료"}</button>}
      {owner&&!team.kind&&<button className="team-link" onClick={()=>{
        const title=prompt("공유 공간 이름",team.title);if(title?.trim())void run(async()=>{await request(client,url,"PUT",{title});});
      }}>공간 이름 변경</button>}
    </div>}
    {edit&&(!team.kind||owner||data.policy?.contribute)&&blankName!==undefined&&
      <form className="team-bar team-card" onSubmit={ev=>{ev.preventDefault();newShared();}}>
        <label>새 공동 문서 이름<input required autoFocus maxLength={195} value={blankName}
          onChange={ev=>nameBlank(ev.target.value)} placeholder="문서 제목"/></label>
        <small>이 공간의 모든 구성원이 볼 수 있습니다.</small>
        <button type="button" className="secondary" onClick={()=>nameBlank(undefined)}>취소</button>
        <button className="primary" disabled={!blankName.trim()}>{data.live&&data.panel&&client.openPanel?"만들고 열기":"만들기"}</button>
      </form>}
    {team.kind==="file"&&data.docs[0]&&data.collectionInfo&&<section className="team-card" aria-label="문서 취합 현황">
      <b>{data.collectionInfo.title} · {data.collectionInfo.closed?"취합 종료":"취합 진행 중"}</b>
      <div>{data.collectionInfo.agency} · 최신 저장본 v{data.docs[0].number}</div>
      {data.collectionInfo.review&&<div>제출 v{data.collectionInfo.review.number} · 확인 필요 · {localTime(data.collectionInfo.review.time*1000)}</div>}
      <div>{data.collectionInfo.applied?`제출 v${data.collectionInfo.applied.number} · 반영 완료 · 제출 시각 ${localTime(data.collectionInfo.applied.time*1000)}`:"반영된 제출본 없음"}</div>
    </section>}
    {team.kind==="file"&&data.docs[0]&&!data.docs[0].approved&&<small>AI 사용 차단 · 새 버전은 AI 검색 허용을 다시 확인해야 합니다. {owner?<button onClick={()=>void run(async()=>{
        const res=await fetch(client.apiRoot+"/files/"+data.docs[0].head+"/permission",{method:"PUT",headers:{...client.headers,"Content-Type":"application/json"},body:JSON.stringify({enabled:true})});
        if(!res.ok)throw Error("최신 버전과 권한을 다시 확인하세요.");
        accessChanged();say("이 버전의 AI 사용을 허용했습니다. 참여자 검색 범위도 확인하세요.");
      })}>이 버전 AI 사용 허용</button>:"문서 소유자에게 허용을 요청하세요."}</small>}
    {team.kind==="file"&&data.docs[0]&&<small>AI 자동 검색 · {data.docs[0].approved&&data.aiEnabled?"허용 (대화 범위 내)":"차단"}<br/>개인 대화 첨부 · 제한<br/>공동편집에서 선택 질문 · {edit&&data.live&&client.openPanel&&(data.panel?.phase??0)>=2&&/\.hwpx$/i.test(data.docs[0].name)?"최신본에서 가능":"최신 HWPX와 편집 권한, 선택 질문 지원 필요"}</small>}
    {team.kind==="file"&&!!data.docs[0]?.approved&&<label className="team-bar share-ai">
      <input type="checkbox" checked={data.aiEnabled} onChange={e=>{
        const enabled=e.target.checked;
        void run(async()=>{await request(client,url+"/ai","PUT",{source:data.docs[0].head,enabled});});
      }}/>
      {owner?"참여자가 현재 모델로 이 저장본을 AI 검색하도록 허용":"현재 모델로 이 저장본을 AI 검색 · 소유자 허용 시"}
    </label>}
    {team.kind==="workspace"?<>
      {data.policy&&edit&&<section className="team-card space-actions" aria-label="공유 업무공간 작업">
        {owner&&<fieldset><legend>편집자 권한</legend>
          {(["contribute","chat"] as const).map(key=><label key={key} className="team-bar share-ai">
            <input type="checkbox" checked={data.policy![key]} onChange={e=>{
              const policy={...data.policy,[key]:e.target.checked};
              void run(async()=>{await request(client,url+"/policy","PUT",policy);});
            }}/>
            {key==="contribute"?"문서 만들기와 파일 올리기 허용":"공유 업무 메모와 허용된 파일로 AI 질문 허용"}
          </label>)}
        </fieldset>}
        {(owner||data.policy.contribute)?<>
          <small>추가한 파일은 공간 소유자의 문서함에 저장됩니다. AI 사용은 처음에 차단됩니다.</small>
          <div className="team-bar">
            <button className="secondary" onClick={()=>nameBlank("")}>새 한글 문서</button>
            <button className="primary" onClick={()=>picker.current?.click()}>파일 올리기</button>
            <input hidden type="file" multiple ref={picker} aria-label="공유 공간 파일 선택" onChange={e=>{upload(Array.from(e.target.files??[]));e.target.value="";}}/>
          </div>
        </>:<small>문서를 추가하려면 공간 관리자에게 권한을 요청하세요.</small>}
        {data.policy.chat&&<details>
          <summary>이 공간으로 AI 대화</summary>
          <p>{modelLabel}로 이 공간의 업무 메모와 양쪽이 허용한 최신 파일만 검색합니다. 하위 공간은 제외됩니다.</p>
          <small>답변은 내 대화에 저장됩니다. 내 대화에서 이어서 질문하면 일반 검색 범위가 적용됩니다.</small>
          <label>질문<textarea rows={3} placeholder="이 공간의 자료를 바탕으로 질문하세요" value={question} disabled={!!progress} onChange={e=>ask(e.target.value)}/></label>
          <div className="team-bar">
            {progress?<><span role="status">{progress}</span><button onClick={()=>pending.current?.abort()}>중지</button></>:
              <button className="primary" disabled={!question.trim()} onClick={()=>void run(askSpace)}>질문 보내기</button>}
            {result&&<button onClick={()=>goChat(result)}>내 대화에서 답변 보기</button>}
          </div>
        </details>}
      </section>}
      {!childrenTeams.length&&<p>아직 공유된 파일이 없습니다.</p>}
      {childrenTeams.map(renderRow)}
    </>:<>
    {!team.kind&&data.live&&<p>공동편집은 HWPX 파일에서 시작할 수 있습니다. 다른 파일은 저장본과 의견을 공유하세요.</p>}
    {!team.kind&&<div className="team-bar team-tools">
      {focus?<button className="team-link" onClick={()=>filter("")}>이 공간의 전체 문서 보기</button>:
      <input type="search" placeholder="최신 저장본 검색 · 작업본 제외" aria-label="공유 문서 검색" value={q} onChange={e=>{query(e.target.value);page(0);}}/>}
      {edit&&data.live&&data.panel&&client.openPanel&&blankName===undefined&&
        <button className="secondary" onClick={()=>nameBlank("")}><Icon name="editor" size={16}/>새 공동 문서</button>}
      {edit&&<><button className="primary" onClick={()=>picker.current?.click()}>파일 올리기</button>
        <input hidden type="file" multiple ref={picker} aria-label="팀 파일 선택" onChange={e=>{upload(Array.from(e.target.files??[]));e.target.value="";}}/></>}
    </div>}
    {(!!q||data.more)&&<small role="status">현재 목록 {data.docs.length}개{data.more?" · 다음 페이지 있음":""}</small>}
    <div onDragOver={e=>e.preventDefault()} onDrop={e=>{e.stopPropagation();e.preventDefault();if(!team.kind)upload(Array.from(e.dataTransfer.files));}}>
    {!data.docs.length&&<div className="team-empty">{q?"검색 결과가 없습니다.":edit?"파일을 여기에 끌어 놓거나 업무공간에서 ‘팀 공간에 복사’를 선택하세요.":"공유된 파일이 없습니다."}</div>}
    {data.docs.map(d=>{
      const path=url+"/docs/"+d.id;
      const open=current===d.id;
      const canEnd=d.canEnd;
      const canJoin=(edit||!!d.opened)&&data.live&&!!data.panel&&!!client.openPanel&&/\.hwpx$/i.test(d.name);
      return <div className="team-card" key={d.id}>
        <div className="team-bar">
          <button className="team-title" aria-expanded={open} onClick={()=>{expand(open?"":d.id);info(undefined);read("");}}>
            <b>{d.name}</b><small>최신 저장본 v{d.number}{d.reviewing?" · 검토 중":""}{d.confirmed?" · 확정 v"+d.confirmed:""}{d.opened?" · 공동편집 중":""} <Icon name={open?"up":"down"} size={12}/></small>
            {d.status==="failed"&&<small>본문 검색 불가 · 원본 다운로드 가능</small>}
          </button>
          <button className="team-link" onClick={()=>{
            if(!open){expand(d.id);info(undefined);read("");}
            jump(d.id);
          }}>{/\.hwpx$/i.test(d.name)?"전체 의견 · ":""}미해결 의견 {d.notes}개</button>
          {!edit&&!canJoin&&/\.hwpx$/i.test(d.name)&&<button className="primary"
            onClick={()=>previewFile(d)}>저장본 열람</button>}
          {canJoin&&<div className="team-open-live">
            {!edit&&<small>읽기 전용</small>}
            <button className="primary" onClick={()=>live(d,"join")}>{joining===d.id?"공동편집 여는 중":edit?"공동편집":"문서 열람"}</button>
          </div>}
          <button className="team-link" title={"최신 저장본 v"+d.number+" 다운로드"} aria-label={d.name+" 저장본 다운로드"} onClick={()=>download(d,d.head)}><Icon name="download" size={15}/> 최신 v{d.number} 받기</button>
          {d.final&&d.final!==d.head&&d.confirmed&&<button className="team-link" onClick={()=>download(d,d.final!)}>확정본 v{d.confirmed} 받기</button>}
          {!!d.opened&&<small>다운로드에는 미저장 작업본 제외</small>}
        </div>
        {edit&&!data.live&&/\.hwpx$/i.test(d.name)&&open&&<p>공동편집이 연결되지 않았습니다. 저장본을 내려받고 새 버전을 올릴 수 있습니다.</p>}
        {canJoin&&edit&&!!d.opened&&<div className="team-bar team-live"><span>시작자나 관리자가 종료할 때까지 공동편집이 유지됩니다.</span>
          <button className="secondary" onClick={()=>live(d,"save")}>버전 저장</button>
          {canEnd&&<button className="secondary" aria-expanded={manage===d.id} onClick={()=>manageDoc(manage===d.id?"":d.id)}>문서 관리 <span aria-hidden="true">{manage===d.id?"▲":"▼"}</span></button>}
          {canEnd&&manage===d.id&&<button className="danger" onClick={()=>{manageDoc("");live(d,"end");}}>저장하고 모두의 편집 종료</button>}</div>}
        {open&&detail&&<>
          <section id={"notes-"+d.id} tabIndex={-1}>
          {/\.hwpx$/i.test(d.name)&&<DocumentMemos key={team.grantId+"/"+d.id} client={client} history={detail}
            review={canJoin&&edit?()=>live(d,"join",true):undefined}
            initial={reading||detail.head} path={path} role={data.role} revision={revision} refresh={refreshTeam}/>}
          {edit&&detail.final!==d.head&&<form className="team-bar hub-review" onSubmit={e=>{
            e.preventDefault();
            const grant=String(new FormData(e.currentTarget).get("grant")??"");
            void run(async()=>{
              await request(client,path+"/review","POST",{source:d.head,grant,finish:!!d.reviewing});
              say(d.reviewing?"검토를 마쳤습니다.":"검토 요청을 보냈습니다.");
            });
          }}>
            {d.reviewing?<><b>v{d.number} 검토 중</b><button className="secondary">검토 완료</button></>:
            reviewers.length>0&&<>
              {reviewers.length===1?<><input type="hidden" name="grant" value={reviewers[0].grantId}/><span>{reviewers[0].name}님에게</span></>:
              <select name="grant" aria-label="검토 요청 대상"><option value="">모든 편집자</option>
                {reviewers.map(m=><option key={m.grantId} value={m.grantId}>{m.name}</option>)}</select>}
              <button className="secondary">검토 요청</button></>}
          </form>}
          <b className="team-section">전체 의견</b><small>공유 문서함에 남긴 검토 의견입니다. {edit?"파일 안의 메모는 온편집에서 ‘메모로 수정’을 열어 확인하세요.":"파일 안의 메모는 원본을 내려받아 확인하세요."}</small>
          {detail.notes.some(n=>!n.done)&&<small>미해결 의견 · {Array.from(detail.notes.reduce((counts,n)=>{
            if(!n.done)counts.set(n.number,(counts.get(n.number)??0)+1);
            return counts;
          },new Map<number,number>()),([v,count])=>"v"+v+" "+count+"개").join(" · ")}</small>}
          {data.role!=="view"&&<form className="team-bar" onSubmit={e=>{e.preventDefault();void run(async()=>{
            await request(client,path+"/notes","POST",{source:commentBase,body:draft,mention});tag("");remember(commentBase,"");
          });}}>
            <small style={{flexBasis:"100%"}}>{detail.versions.length>1?"현재 저장본 v"+d.number+" · ":""}v{detail.versions.find(v=>v.source===commentBase)?.number}에 의견 남기기</small>
            {detail.versions.length>1&&<select aria-label="의견 대상 버전" value={commentBase} onChange={e=>{remember(e.target.value);read("");}}>
              {detail.versions.map(v=><option key={v.source} value={v.source}>v{v.number}{v.source===detail.final?" 확정":""}</option>)}
            </select>}
            {data.members.some(m=>m.joined&&m.grantId!==team.grantId)&&<select aria-label="의견 알림 대상" value={mention} onChange={e=>tag(e.target.value)}>
              <option value="">@ 지정</option>
              {data.members.filter(m=>m.joined&&m.grantId!==team.grantId).map(m=><option key={m.grantId} value={m.grantId}>{m.name}</option>)}
            </select>}
            <input value={draft} onChange={e=>remember(commentBase,e.target.value)} required maxLength={4000} aria-label="검토 의견" placeholder="의견 남기기"/>
            <button className="secondary" disabled={!draft.trim()||!detail.versions.some(v=>v.source===commentBase)}>등록</button>
          </form>}
          <ReviewList notes={detail.notes} resolve={edit?(id,done)=>void run(async()=>{
            await request(client,path+"/notes/"+id+"?done="+done,"PUT");
          }):undefined}/>
          </section>
          {reading&&<SavedText key={reading} client={client} path={path+"/"+reading} download={()=>download(d,reading)} close={()=>{remember(reading);read("");}}/>}
          <div className="team-bar team-section">{edit&&d.opened&&<small>새 버전을 올리거나 복원하려면 공동편집을 시작한 사람이나 관리자가 저장하고 모두의 편집을 종료해야 합니다. {canEnd&&<button onClick={()=>live(d,"end")}>저장하고 모두의 편집 종료</button>}</small>}{edit&&!d.opened&&<>
            <button className="team-link" onClick={()=>versionPicker.current?.click()}>새 버전 올리기</button>
            <input hidden type="file" ref={versionPicker} aria-label="새 버전 파일" onChange={e=>{upload(Array.from(e.target.files??[]),d);e.target.value="";}}/></>}</div>
          <details className="team-history">
            <summary>버전 기록 {detail.versions.length}개</summary>
            {team.kind==="file"&&detail.versions.length>0&&detail.versions.at(-1)!.number>1&&<small>공유가 시작된 v{detail.versions.at(-1)!.number}부터 확인할 수 있습니다.</small>}
          {detail.versions.map(v=><div key={v.source} className="team-bar team-version">
            <span>v{v.number}{v.source===detail.final?" · 확정":""} · {versionLabel({...v,sharedSave:v.point!=null})} · {v.author}<small>{localTime(v.created*1000)}{v.reviewed&&" · 검토 완료 "+localTime(Number(v.reviewed)*1000)}</small></span>
            <button aria-label={`v${v.number} 본문 보기`} onClick={()=>chooseVersion(v.source)}>본문 보기</button>
            {v.source!==detail.head && <TeamCompare key={detail.head} client={client}
              path={path+"/"+v.source+"/compare?base="+detail.head} version={v.number}/>}
            <button aria-label={`v${v.number} 링크 복사`} title="구성원에게만 열리는 저장본 링크" onClick={()=>void run(async()=>{
              await navigator.clipboard.writeText(location.origin+"/#team="+team.id+"."+d.id+"."+v.source);
              say("v"+v.number+" 링크를 복사했습니다. 공간 구성원만 열 수 있습니다.");
            })}>링크 복사</button>
            <button aria-label={`v${v.number} 원본 다운로드`} onClick={()=>download(d,v.source)}>{v.source===detail.final?"확정본 ":""}v{v.number} 다운로드</button>
            {owner&&["confirm",...(!d.opened&&v.source!==detail.head?["restore"]:[])].map(action=>{
              const label=action==="restore"?"새 버전으로 복원":detail.final===v.source?"확정 해제":"확정본 지정";
              return <button className="team-link" aria-label={`v${v.number} ${label}`} key={action} onClick={()=>{
                const submit=()=>void run(async()=>{
                  feedback.clear();
                  await request(client,path+"/versions","POST",{base:detail.head,final:detail.final,source:v.source,action});
                  feedback.done(v.number,action==="confirm"&&detail.final===v.source?"unconfirm":action);
                });
                const restoring=action==="restore", releasing=detail.final===v.source;
                askVersion({
                  title:`v${v.number} ${restoring?"복원":label}`,
                  question:`${d.name} v${v.number}`+(restoring?" 내용을 새 버전으로 복원할까요?":
                    releasing?"의 확정을 해제할까요?":" 버전을 확정본으로 지정할까요?"),
                  note:restoring?"현재 버전과 이전 기록은 그대로 유지됩니다.":releasing?
                    "확정 표시만 해제되며 저장본과 버전 기록은 유지됩니다.":
                    (v.source!==detail.head?`최신 v${d.number}보다 이전 버전입니다. `:"")+"저장하지 않은 공동 작업 내용은 포함되지 않습니다.",
                  submit,
                });
              }}>{label}</button>;
            })}
          </div>)}
          </details>
        </>}
      </div>;
    })}
    </div>
    <div className="team-bar">{offset>0&&<button onClick={()=>page(offset-50)}>이전 문서</button>}{data.more&&<button onClick={()=>page(offset+50)}>다음 문서</button>}</div>
    </>}
  </>;
}

type MemoEvent={action:"reply"|"resolve"|"reopen";author:string;created:number;body:string};
type MemoPage={number:number;partial:boolean;items:{
  number:number;parent?:number;text:string;key:string;done:boolean;events:MemoEvent[];
  author:string|null;created:string|null;target:{text:string;start:number;end:number}|null
}[]};

function DocumentMemos({client,path,history,role,initial,revision,refresh,review}:{
  review?:()=>void;
  client:TeamClient;path:string;history:History;role:Role;initial:string;revision:number;refresh:()=>void
}){
  const [opened,open]=useState(false);
  const [selected,select]=useState("");
  const source=selected||initial;
  const version=history.versions.find(v=>v.source===source);
  const url=path+"/"+source+"/memos";
  const [page,show]=useState<{url:string;data:MemoPage}>();
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [epoch,reload]=useState(0);
  const [drafts,write]=useState<Record<string,string>>({});
  const data=page?.url===url&&page.data.number===version?.number?page.data:undefined;
  useEffect(()=>{
    if(!opened)return;
    let active=true;
    request(client,url).then((data:MemoPage)=>{if(active)show({url,data});})
      .catch(e=>{if(active){show(undefined);fail(e.message);}});
    return ()=>{active=false;};
  },[client,url,opened,revision,epoch]);
  async function send(key:string,action:MemoEvent["action"]){
    if(busy)return;
    lock(true);fail("");
    try{
      await request(client,url+"/"+key,"POST",{action,body:action==="reply"?drafts[key].trim():""});
      if(action==="reply")write(prev=>({...prev,[key]:""}));
      reload(n=>n+1);
    }catch(e){
      show(undefined);fail(e instanceof Error?e.message:"다시 시도해 주세요.");refresh();
    }finally{lock(false);}
  }
  return <details className="team-section team-memos" onToggle={e=>{open(e.currentTarget.open);if(!e.currentTarget.open)show(undefined);}}>
    <summary>문서 메모{opened&&data?" · v"+data.number+" 미해결 "+data.items.filter(m=>!m.done).length+"개":""}</summary>
    {opened&&<>
      <div className="team-bar">
        <select aria-label="메모를 볼 저장본" value={source} disabled={busy} onChange={e=>{fail("");select(e.target.value);}}>
          {history.versions.map(v=><option key={v.source} value={v.source}>v{v.number}{v.source===history.head?" 최신":""}{v.source===history.final?" 확정":""}</option>)}
        </select>
        <button className="team-link" disabled={busy} onClick={()=>{fail("");reload(n=>n+1);}}>메모 새로고침</button>
        {source===history.head&&review&&!!data?.items.length&&<button className="secondary" disabled={busy} onClick={review}>공동편집에서 메모 검토</button>}
      </div>
      <small>한글 파일에서 읽은 메모입니다. 답글과 해결 상태는 이 저장본의 공동작업에만 남습니다.</small>
      {error?<p role="alert">{error}</p>:!data||!version?<p>메모를 확인하고 있습니다.</p>:<>
        {data.partial?<p role="status">일부 메모를 확인할 수 없습니다. 원본을 확인하세요.</p>:
          !data.items.length&&<p>이 저장본에서 읽은 메모가 없습니다.</p>}
        {data.items.map(m=><div className="team-comment" key={m.key}>
          <div className="team-bar"><span>메모 {m.number}{m.parent?" · 메모 "+m.parent+"의 답글":""}{m.done?" · 해결됨":""}</span>
            {(role==="owner"||role==="edit")&&<button className="team-link" disabled={busy}
              onClick={()=>void send(m.key,m.done?"reopen":"resolve")}>{m.done?"다시 열기":"해결"}</button>}
          </div>
          {m.target?<blockquote>{m.target.text}</blockquote>:<small>원문 위치를 확인할 수 없습니다.</small>}
          {(m.author||m.created)&&<small>파일에 기록된 정보 · {[m.author,memoTime(m.created)].filter(Boolean).join(" · ")}</small>}
          <div>{m.text}</div>
          {m.events.map((e,i)=><div className="memo-event" key={i}><small>{e.author} · {localTime(e.created*1000)}
            {e.action==="resolve"?" · 해결":e.action==="reopen"?" · 다시 열기":""}</small>{e.body}</div>)}
          {role!=="view"&&!m.done&&<form className="team-bar" onSubmit={e=>{e.preventDefault();void send(m.key,"reply");}}>
            <input aria-label={"메모 "+m.number+" 답글"} disabled={busy} maxLength={4000}
              placeholder={"v"+version.number+"에 답글 남기기"} value={drafts[m.key]??""}
              onChange={e=>write({...drafts,[m.key]:e.target.value})}/>
            <button className="secondary" disabled={busy||!drafts[m.key]?.trim()}>답글 등록</button>
          </form>}
        </div>)}
      </>}
    </>}
  </details>;
}

type Excerpt={number:number;blocks:{n:number;loc:string;body:string;review?:"unknown"|"separated"}[];more:boolean};
function SavedText({client,path,download,close}:{client:TeamClient;path:string;download:()=>void;close:()=>void}){
  const [page,show]=useState<Excerpt>();
  const [after,next]=useState([-1]);
  const [failed,fail]=useState(false);
  useEffect(()=>{
    let active=true;
    request(client,path+"/text?after="+after[after.length-1]).then((data:Excerpt)=>{
      if(active){show(data);fail(false);}
    }).catch(()=>{if(active){show(undefined);fail(true);}});
    return ()=>{active=false;};
  },[client,path,after]);
  return <section className="team-section">
    <div className="team-bar">
      <b>{page?"v"+page.number+" 저장본 · 추출 본문":"저장본"}</b>
      {page&&<button className="team-link" onClick={download}>v{page.number} 다운로드</button>}
      <button className="team-link" onClick={close}>닫기</button>
    </div>
    {failed?<p role="alert">본문을 열 수 없습니다. 접근 권한을 확인하세요.</p>:page?<>
      {page.blocks.some(b=>b.review)&&<small>{page.blocks.some(b=>b.review==="unknown")?
        "본문과 메모를 구분하기 어려운 구간은 생략했습니다. 원본을 확인하세요.":"메모를 제외한 본문입니다. 문서 메모에서 확인하세요."}</small>}
      <div className="team-comment team-text" key={after.length} tabIndex={0}>
        {page.blocks.length?<Body text={page.blocks.map(b=>b.body).join("\n\n")}/>:"추출된 본문이 없습니다. 저장본을 내려받아 확인하세요."}
      </div>
      <div className="team-bar">
        {after.length>1&&<button onClick={()=>next(after.slice(0,-1))}>이전 부분</button>}
        {page.more&&<button onClick={()=>next([...after,page.blocks[page.blocks.length-1].n])}>다음 부분</button>}
      </div>
    </>:<p>본문을 여는 중입니다.</p>}
  </section>;
}

type SharedHit=TeamLink & {selection?:boolean;space:string;name:string;number:number;head:string;final:string|null};
type Hits={items:SharedHit[];more:boolean};
export function SharedHits({picking,listed,origin,restored,drafts,client,term,latest,personal,clear,open}:{picking?:boolean;listed:ReadonlySet<string>;drafts?:boolean;clear:()=>void;personal?:string;client:TeamClient;term:string;latest:boolean;origin?:{source:string;offset:number};restored:()=>void;open:(target:TeamLink,offset:number)=>void}){
  const [offset,page]=useState(origin?.offset??0);
  const [result,show]=useState<Hits|null>();
  const section=useRef<HTMLElement>(null);
  useEffect(()=>{
    if(!origin||result===undefined)return;
    const row=Array.from(section.current?.querySelectorAll<HTMLButtonElement>(".doc-line")??[]).find(el=>el.dataset.source===origin.source);
    (row??section.current)?.focus();
    restored();
  },[result,origin,restored]);
  useEffect(()=>{
    let active=true;
    let seq=0;
    let lastRefresh=-Infinity;
    function reload(){
      lastRefresh=performance.now();
      const version=++seq;
      void request(client,"/search?q="+encodeURIComponent(term)+"&latest="+latest+"&offset="+offset)
      .then((data:Hits)=>{if(active&&seq===version)show(data);})
      .catch(()=>{if(active&&seq===version)show(null);});
    }
    // A tab return fires focus and visibilitychange together. Coalesce these
    // refreshes, but never delay access changes or accept a stale response.
    const timer=window.setTimeout(reload,250);
    const refresh=()=>{
      if(document.hidden||performance.now()-lastRefresh<50)return;
      clearTimeout(timer);
      reload();
    };
    const invalidate=()=>{clearTimeout(timer);show(undefined);reload();};
    document.addEventListener("visibilitychange",refresh);
    window.addEventListener("galpi-access-change",invalidate);
    const poll=setInterval(refresh,30000);
    window.addEventListener("focus",refresh);
    const changed=(e:StorageEvent)=>{if(e.key==="galpi-access-change")invalidate();};
    window.addEventListener("storage",changed);
    return ()=>{active=false;document.removeEventListener("visibilitychange",refresh);window.removeEventListener("galpi-access-change",invalidate);clearInterval(poll);clearTimeout(timer);window.removeEventListener("focus",refresh);window.removeEventListener("storage",changed);};
  },[client,term,latest,offset]);
  if(result===null)return <p role="alert">공동작업 문서 검색에 실패했습니다.</p>;
  if(!result)return <small role="status">공동작업 문서 검색 중…</small>;
  // Keep the personal row with its management actions and the link to the shared record.
  const hits=result.items.filter(hit=>!listed.has(hit.source));
  if(!hits.length&&result.items.length&&!offset&&!result.more)
    return <small>같은 버전의 공유 문서는 아래 파일 목록에서 한 번만 표시합니다.</small>;
  return <section ref={section} tabIndex={-1} className="team-panel team-card" aria-label="공유 문서 검색 결과">
    <div className="team-bar" role="status"><b>{personal!==undefined&&"개인 "+personal+"건 · "}공유{(offset>0||result.more)?" (현재 페이지)":""} 문서 {new Set(hits.map(hit=>hit.doc)).size}개 · 버전 {hits.length}개</b><small>{latest?"최신본":"최신본과 확정본"} · 버전 기준, 작업본 제외</small></div>
    {!drafts&&personal==="0"&&!hits.length&&!offset&&<div className="files-empty"><strong>일치하는 파일이 없습니다</strong><button className="secondary" onClick={clear}>현재 공간에서 검색어 지우기</button></div>}
    {hits.map(hit=><button disabled={picking} className="doc-line" data-source={hit.source} key={hit.source} onClick={()=>open({team:hit.team,doc:hit.doc,source:hit.source},offset)}>
      <Icon name="file" size={17}/><span>{hit.name}<small>{hit.space} · v{hit.number}
        {hit.head===hit.source?" · 최신":""}{hit.final===hit.source?" · 확정본":""}{!picking&&" · 본문 보기"}</small>
        <small>공유 문서는 개인 대화에 첨부할 수 없습니다.{hit.selection&&client.openPanel?" 공동편집에서 글을 선택해 질문할 수 있습니다.":hit.source!==hit.head?" 선택 질문은 최신 버전에서만 가능합니다.":" 선택 질문에는 HWPX 편집 권한과 공동편집 질문 기능이 필요합니다."}</small></span>
    </button>)}
    {!!offset&&<button onClick={()=>{show(undefined);page(offset-12);}}>이전 공유 문서</button>}
    {result.more&&<button onClick={()=>{show(undefined);page(offset+12);}}>다음 공유 문서</button>}
  </section>;
}

function TeamCompare({client,path,version}:{client:TeamClient;path:string;version:number}){
  const [open,toggle]=useState(false);
  const [result,show]=useState<Difference>();
  const comparison=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(result)comparison.current?.scrollIntoView({block:"nearest"});
  },[result]);
  const [error,fail]=useState("");
  useEffect(()=>{
    if(!open)return;
    let active=true;
    request(client,path).then((data:Difference)=>{if(active)show(data);})
      .catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[client,path,open]);
  return <>
    <button aria-expanded={open} aria-label={`v${version} ${open?"비교 닫기":"최신본과 비교"}`}
      onClick={()=>{show(undefined);fail("");toggle(!open);}}>{open?"비교 닫기":"최신본과 비교"}</button>
    {open&&<div ref={comparison} className="version-diff">{error?<p role="alert">{error}</p>:result?<DiffSummary result={result}/>:<p role="status">비교 중…</p>}</div>}
  </>;
}
