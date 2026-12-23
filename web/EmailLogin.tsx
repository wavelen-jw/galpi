import {useEffect,useState} from "react";
import {Brand,Modal} from "./ui";

const errors:Record<string,string>={
  too_many:"요청이 많습니다. 잠시 후 다시 시도하세요.",
  otp:"번호가 틀렸거나 만료됐습니다. 필요하면 새 번호를 받으세요.",
  legacy:"기존 비밀번호를 확인하세요. 분실했다면 기존 기기에서 인증하거나 관리자에게 문의하세요.",
  unavailable:"계정 상태를 관리자에게 확인하세요.",
  code:"가입코드를 확인하세요.",registered:"이미 등록된 이메일입니다.",
  delivery:"메일을 발송하지 못했습니다. 관리자에게 문의하세요.",
  enrollment:"가입 조건이 변경되었습니다. 다시 인증하세요.",
  email:"이메일 주소 또는 도메인을 확인하세요.",
};
async function post(path:string,data:object,workspace=""){
  const r=await fetch("/work/account/"+path,{method:"POST",headers:{"X-Galpi-Workspace":workspace,"Content-Type":"application/json"},
    body:JSON.stringify(data),cache:"no-store",redirect:"error"});
  const v=await r.json();
  if(!r.ok)throw Error(errors[v.detail]||"요청을 처리할 수 없습니다. 입력 내용과 로그인 상태를 확인하세요.");
  return v;
}
export function EmailLogin({connected,initial}:{connected:()=>Promise<void>;initial?:string}){
  const [email,address]=useState(initial||""),[step,go]=useState("email"),[challenge,set]=useState("");
  const [code,requireCode]=useState(false),[busy,lock]=useState(false),[error,warn]=useState("");
  const [wait,tick]=useState(0);
  useEffect(()=>{if(wait){const id=setTimeout(()=>tick(wait-1),1000);return ()=>clearTimeout(id);}},[wait]);
  async function run(form:FormData,resend=false){
    if(busy)return;
    lock(true);warn("");
    try{
      if(step==="email"||resend){
        const r=await post("send-code",{email:email.trim()});
        tick(60);set(r.challenge);go("otp");return;
      }
      let ticket=challenge;
      if(step==="otp"){
        const r=await post("verify-code",{email:email.trim(),challenge,otp:form.get("otp")});
        ticket=r.challenge;set(ticket);requireCode(r.requiresCode);go(r.step);
        if(r.step!=="login")return;
      }
      await post("complete",{email:email.trim(),challenge:ticket,name:form.get("name"),password:form.get("password"),
        code:form.get("code"),remember:form.has("remember")});
      await connected();
    }catch(e){warn(String(e).replace(/^Error: /,""));}finally{lock(false);}
  }
  return <main className="entry account-entry">
    <a className="wordmark" href="#home"><Brand size={33}/>모두의 행정AI</a>
    <div className="entry-body"><div className="entry-content">
    <h1>{({email:"로그인 또는 가입",otp:"이메일을 확인하세요",legacy:"기존 계정 확인",signup:"회원가입",login:"로그인"} as Record<string,string>)[step]}</h1>
    <p>{step==="email"?"가입 가능한 주소로 Gmail을 통해 인증번호를 보내 드립니다.":email}</p>
    <form className="email-auth" onSubmit={e=>{e.preventDefault();void run(new FormData(e.currentTarget));}}>
      {step==="email"&&<label>이메일<input autoFocus type="email" autoComplete="email" required value={email} onChange={e=>address(e.target.value)}/></label>}
      {step==="otp"&&<><label>인증번호 · 5분 이내 입력<input key={challenge} autoFocus name="otp" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required/></label>
        <button type="button" className="account-switch" disabled={busy||!!wait} onClick={()=>void run(new FormData(),true)}>다시 보내기 {wait?wait+"초":""}</button></>}
      {step==="legacy"&&<label>기존 자료 보호를 위해 처음 한 번만 발급 비밀번호를 입력하세요.<input type="password" name="password" required autoComplete="current-password"/></label>}
      {step==="signup"&&<><label>이름<input name="name" maxLength={80} required autoComplete="name"/></label>
        {code&&<label>가입코드<input name="code" type="password" autoComplete="off" required/></label>}
        <small><a href="/about/#terms" target="_blank" rel="noreferrer">서비스 이용약관</a>과 <a href="/about/#privacy" target="_blank" rel="noreferrer">개인정보 처리방침</a>을 확인하세요. 모델 개선 참여는 개인화에서 끌 수 있습니다.</small></>}
      <label><input type="checkbox" name="remember" /> 개인 기기에서 90일간 로그인 유지</label>
      {error&&<div role="alert">{error}</div>}
      <button disabled={busy} className="primary full">{busy?"처리 중…":step==="email"?"인증번호 받기":step==="signup"?"가입하기":"계속하기"}</button>
      {step!=="email"&&<button type="button" disabled={busy} className="account-switch" onClick={()=>{set("");go("email");warn("");}}>이메일 다시 입력</button>}
    </form></div></div>
  </main>;
}

type Member={name:string;email:string;id:string;models:string[];last:string;created:number;admin:boolean;verified:boolean;suspended:boolean};
type Listing={devices?:{label:string;expires:number;id:string;current:boolean}[];members?:Member[];models?:string[];mode:string;domains:string[]};
const date=(t:string|number)=>new Date(Number(t)*1000).toLocaleString("ko-KR");
export function AccountManager({admin,close,workspace}:{workspace:string;admin:boolean;close:()=>void}){
  const [list,show]=useState<Listing>(),[busy,lock]=useState(false),[message,notify]=useState("");
  const action=admin?"members":"devices";
  useEffect(()=>{let active=true;post("manage",{action},workspace).then(v=>{if(active)show(v);}).catch(e=>notify(e.message));return()=>{active=false;};},[action,workspace]);
  async function change(data:object){
    lock(true);notify("");
    try{
      await post("manage",data,workspace);
      show(await post("manage",{action},workspace));notify("처리했습니다.");
    }catch(e){notify(String(e));}finally{lock(false);}
  }
  return <Modal title={admin?"회원 관리":"로그인 기기"} close={close}>
    <fieldset className="email-auth" disabled={busy}>
      {message&&<div role="status">{message}</div>}
      {list?.devices?.map(d=><div className="login-device" key={d.id}><span>{d.label||"브라우저"}<small>{date(d.expires)} 만료</small></span>
        {d.current?"현재 기기":<button className="secondary" onClick={()=>void change({action:"revoke",id:d.id})}>로그아웃</button>}</div>)}
      {(list?.devices?.length??0)>1&&<button className="secondary" onClick={()=>void change({action:"revoke",id:"others"})}>다른 모든 기기 로그아웃</button>}
      {list?.members&&<>
        <form onSubmit={e=>{e.preventDefault();void change({action:"invite",email:new FormData(e.currentTarget).get("email")});}}>
          <label>이메일 초대 · 24시간 유효<input type="email" name="email" required/></label><button className="secondary">초대 보내기</button>
        </form>
        <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void change({action:"policy",mode:f.get("mode"),domains:f.get("domains")});}}>
          <label>가입 방식 <select name="mode" defaultValue={list.mode}><option value="code">가입코드</option><option value="invite">초대 전용</option><option value="domain">허용 도메인</option><option value="open">자유 가입</option></select></label>
          <label>허용 도메인 (쉼표로 구분)<input name="domains" placeholder="korea.kr" defaultValue={list.domains.join(", ")}/></label>
          <button className="secondary">가입 방식 저장</button>
        </form>
        <b>회원 {list.members.length}명</b>
        {list.members.map(m=><details key={m.id}><summary>{m.name} · {m.email} {m.admin?"관리자":m.suspended?"이용 정지":m.verified?"":"전환 전"}</summary>
          <small>가입 {date(m.created)} · 마지막 인증 {m.last?date(m.last):"기록 없음"}</small>
          <form onSubmit={e=>{e.preventDefault();const models=new FormData(e.currentTarget).getAll("models");if(models.length)void change({action:"models",id:m.id,models});else notify("모델을 하나 이상 선택하세요.");}}>
            {list.models?.map(k=><label key={k}><input type="checkbox" name="models" value={k} defaultChecked={m.models.includes(k)}/> {k} </label>)}
            <button className="secondary">모델 저장</button>
          </form>
          {!m.admin&&<button className="secondary" onClick={()=>{if(m.suspended||confirm(m.email+" 계정을 정지하고 모든 기기에서 로그아웃할까요?"))void change({action:"suspend",id:m.id,enabled:!m.suspended});}}>{m.suspended?"정지 해제":"이용 정지"}</button>}
        </details>)}
      </>}
    </fieldset>
  </Modal>;
}
