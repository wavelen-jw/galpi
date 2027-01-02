import {CollectionLinkDialog,type LinkQuestion} from "./CollectionLinkDialog";
import {useEffect,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Modal} from "./ui";
import {FormAgent} from "./FormAgent";
import type {Invitation} from "../scripts/form_lab/member";

const url=(code:string)=>location.origin+"/#"+code;
import {expiryText} from "./LinkOptions";
type Access={group:string;groupExpires?:number;edition:number;uploadOnly:boolean;password:boolean;updated?:number;duplicates?:number[][]};
type Recipient={id:string;name:string;protected?:boolean};
export function IntakeControls({client,job,title,targets}:{client:TeamClient;job:string;title:string;targets:Recipient[]}){
  const [preview,show]=useState(false);
  const [state,set]=useState<Access>(),[message,say]=useState(""),[busy,lock]=useState(false);
  const path="/forms/collection/"+job;
  const refresh=()=>request(client,path+"/access","POST",{action:"read"}) as Promise<Access>;
  const [question,ask]=useState<LinkQuestion>();
  type Action="read"|"mode"|"issue"|"stop"|"replace";
  function configure(action:Action,file?:File){
    if(busy)return;
    if(action==="read"||action==="mode")return apply(action);
    const label=file?"미제출자 서식 교체":action==="stop"?"공용 링크 회수":state?.group?"공용 링크 재발급":"공용 링크 발급";
    const revoke="기존 공용 링크와 여기서 발급한 개인 링크를 모두 회수합니다. 제출 이력은 보존됩니다.";
    ask({title:label,action:label,password:action==="issue",
      description:file?file.name+" 서식을 미제출·공동편집 시작 전인 대상에게 적용합니다. 기존 작성자는 사본을 보관한 뒤 새 서식을 열어야 합니다.":
        action==="stop"?revoke:(state?.group?revoke+" ":"")+"새 공용 링크는 7일간 유효합니다. 암호를 비우면 누구나 링크로 입장할 수 있습니다.",
      apply:password=>void apply(action,file,password)});
  }
  async function apply(action:Action,file?:File,password=""){
    lock(true);say("");
    try{
      if(action==="read"){
        set(await refresh());
      }else if(file){
        const r=await fetch(client.apiRoot+"/teams"+path+"/replace",{method:"POST",body:file,
          headers:{...client.headers,"X-Edition":String(state?.edition)}});
        if(r.status===401)client.onExpired?.();
        if(!r.ok)throw Object.assign(Error(),{status:r.status});
        const value=await r.json();set(value);say(value.updated+"곳에 새 배포판을 적용했습니다.");
      }else set(await request(client,path+"/access","POST",{action,password,previous:state?.group||"",uploadOnly:!state?.uploadOnly}));
    }catch(error){
      if((error as {status?:number}).status===409){
        try{
          const current=await refresh();
          set(current);
          say(file&&state?.edition!==current.edition?
            "다른 창에서 서식을 교체했습니다. 선택한 파일은 적용하지 않았습니다. 현재 배포판 v"+current.edition+"을 확인하세요.":
            file?"교체할 수 있는 미제출 기관이 없습니다. 제출과 공동편집 상태를 확인하세요.":
            "다른 창에서 수신 설정이 변경되었습니다. 최신 설정을 확인한 뒤 다시 시도하세요.");
        }catch{set(undefined);say("최신 수신 설정을 확인하지 못했습니다. 다시 열어 주세요.");}
      }else{
        if(action==="read")set(undefined);
        say("권한, 마감 여부, 암호 길이와 변경된 배포판을 확인하세요.");
      }
    }
    finally{lock(false);}
  }
  useEffect(()=>{void configure("read");},[job]);
  return <>
    <div className="weekly-line">
      <button type="button" className="secondary" onClick={()=>show(true)}>제출자 화면 미리보기</button>
      <small>담당자별 ‘제출 화면’은 실제 참여 링크입니다.</small>
    </div>
    {question&&<CollectionLinkDialog question={question} busy={busy} close={()=>ask(undefined)}/>}
    {preview&&<Modal title="제출자 화면 미리보기" variant="intake-preview" close={()=>show(false)}>
      <div className="panel-body">
        <strong>{title}</strong>
        <p role="note">미리보기 전용 · 참여 등록이나 제출이 되지 않으며 취합 실적에 반영되지 않습니다.</p>
        {state?<Preview targets={targets} uploadOnly={state.uploadOnly} group={!!state.group} edition={state.edition}/>:
          busy?<p role="status">수신 방식을 확인하고 있습니다…</p>:<p role="alert">수신 방식을 확인하지 못했습니다. <button className="secondary" onClick={()=>void configure("read")}>다시 확인</button></p>}
      </div>
    </Modal>}
    <details className="intake-controls" onToggle={ev=>{
    if(ev.currentTarget.open&&!busy)void configure("read");
  }}><summary>수신 방식 · 공용 링크 · 배포판 {state?"v"+state.edition:"확인 중"}
    {!!state?.duplicates?.length&&" · 중복 이메일 "+state.duplicates.length+"건"}</summary>
    {state&&<><label><input type="checkbox" disabled={busy} checked={state.uploadOnly} onChange={()=>configure("mode")}/>PC 한/글 파일로만 제출받기</label>
      <p>공용 링크에서는 이름·부서·이메일을 직접 입력합니다. 본인 인증을 거친 정보가 아닙니다.</p>
      <small>{state.group?"공용 링크 · "+expiryText(state.groupExpires):"새 공용 링크와 이 링크로 발급한 개인 링크는 공용 링크 발급일부터 7일간 유효합니다."}</small>
      {!!state.duplicates?.length&&<p role="status">같은 이메일을 입력한 참여자가 있습니다. 자기기입 번호 {state.duplicates.map(group=>group.join("·")).join(", ")}의 제출본을 대조하세요. 자동으로 합치지 않습니다.</p>}
      <div className="actions">
        <button className="secondary" disabled={busy} onClick={()=>configure("read")}>중복 참여 확인</button>
        <button className="secondary" disabled={busy} onClick={()=>configure("issue")}>{state.group?"공용 링크 재발급":"공용 링크 발급"}</button>
        {state.group&&<><button className="secondary" onClick={()=>navigator.clipboard.writeText(url("intake="+job+"."+state.group)).then(()=>say("공용 링크 복사됨"),()=>say("클립보드 권한을 확인하세요."))}>공용 링크 복사{state.password?" · 암호 있음":""}</button>
        <button className="secondary" disabled={busy} onClick={()=>configure("stop")}>공용 링크 회수</button></>}
        <label className="secondary">미제출자 서식 교체 <input type="file" aria-label="미제출자 서식 교체" accept=".hwpx" disabled={busy} onChange={e=>{const f=e.target.files?.[0];if(f)void configure("replace",f);e.target.value="";}}/></label>
      </div></>}{message&&<p role="status">{message}</p>}
  </details></>;
}

function ClaimFields(){
  return <>
    <h1>문서 취합 참여</h1><p>직접 입력한 정보로 새 제출 링크를 받습니다. 이전에 받은 개인 링크는 다시 표시되지 않습니다.</p>
    {["name","dept","email","password"].map((k,i)=><label key={k}>{["이름","부서","이메일","입장 암호 (설정된 경우)"][i]}
      <input name={k} type={i<2?"text":k} maxLength={64} required={i!==3}/></label>)}
  </>;
}

// No invitation code, guest session or submission handlers in the preview.
function Preview({targets,uploadOnly,group,edition}:{targets:Recipient[];uploadOnly:boolean;group:boolean;edition:number}){
  const [selected,select]=useState(group?"":targets[0]?.id??"");
  const target=targets.find(t=>t.id===selected);
  return <>
    <label>미리 볼 입장 화면
      <select value={target?.id??""} onChange={e=>select(e.target.value)}>
        <option value="">공용 링크{group?"":" (발급 전 예시)"}</option>
        {targets.map(t=><option key={t.id} value={t.id}>{t.name} · 개인 링크</option>)}
      </select>
    </label>
    <fieldset disabled className="organize">
      {target?<><h2>문서 취합</h2>
        {!uploadOnly&&<label>이름<input placeholder="참여자에게 표시할 이름"/></label>}
        {target.protected&&<label>입장 암호<input type="password" autoComplete="off"/></label>}
        {uploadOnly?<p>배포 서식을 내려받아 PC에서 작성한 뒤 HWPX를 제출하세요.</p>:<>
          <p>로그인 없이 함께 작성하고 제출할 수 있습니다. 이름과 편집 내용은 다른 참여자에게 보입니다.</p>
          <button type="button" className="primary">참여하기</button>
        </>}
        <button type="button" className="secondary">{uploadOnly?"PC 한/글 파일 제출":"서식 채우기로 작성"}</button>
      </>:<><ClaimFields/><button type="button" className="primary">개인 제출 링크 받기</button></>}
    </fieldset>
    <small>비로그인 화면 예시 · 배포판 v{edition} · {uploadOnly?"PC에서 작성한 HWPX만 제출":"공동편집 또는 서식 채우기"}</small>
  </>;
}

export function IntakeClaim({code}:{code:string}){
  const [error,fail]=useState(""),[busy,lock]=useState(false);
  const [duplicate,warn]=useState(false);
  async function receive(form:HTMLFormElement){
    const [job,group]=code.split(".");
    lock(true);fail("");
    try{
      const r=await fetch("/work/guest/forms/claim",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({job,group,acknowledgeDuplicate:duplicate,...Object.fromEntries(["name","dept","email","password"].map(k=>[k,new FormData(form).get(k)]))})});
      if(r.status===409&&(await r.json()).duplicate){
        warn(true);lock(false);return;
      }
      if(!r.ok)throw Error();
      const {doc,token}=await r.json();
      location.replace(url("join="+doc+"."+token));
    }catch{fail("접근할 수 없습니다. 로그인 필요 여부, 링크와 암호를 확인하세요.");lock(false);}
  }
  return <main className="guest-page"><form className="organize" onInput={()=>warn(false)} onSubmit={e=>{e.preventDefault();void receive(e.currentTarget);}}>
    <ClaimFields/>
    {duplicate&&<p role="alert">이 계정 또는 브라우저에서 같은 이메일로 이미 개인 링크를 받았습니다. 수정 제출은 기존 링크를 이용하세요. 새로 발급하면 별도 참여자로 집계됩니다.</p>}
    <button disabled={busy} className="primary">{duplicate?"별도 참여자로 새 링크 받기":"개인 제출 링크 받기"}</button>{error&&<p role="alert">{error}</p>}
  </form></main>;
}

export function GuestForm({invitation,close}:{invitation:Invitation;close:()=>void}){
  return <FormAgent initial={{account:"",guest:true,invitation}} client={{apiRoot:"",headers:{}}}
    model="" close={close} collect={()=>{}} editor={async()=>{}}/>;
}
