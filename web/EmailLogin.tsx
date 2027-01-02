import {accountClient, LoginRequired, recoveryWorkspace} from "./accountRequest";
import {localTime} from "./versionLabel";
import {useEffect,useRef,useState} from "react";
import {ServiceWordmark,Icon,Modal} from "./ui";

const errors:Record<string,string>={
  too_many:"요청이 많습니다. 잠시 후 다시 시도하세요.",
  credentials:"아이디 또는 이메일과 발급 비밀번호를 확인하세요.",
  identifier:"아이디는 영문이나 숫자로 시작하는 3~32자로 입력하세요. 점, 밑줄, 붙임표도 사용할 수 있습니다.",
  recovery:"아이디와 일회용 복구 코드를 확인하세요.",
  otp:"번호가 틀렸거나 만료됐습니다. 필요하면 새 번호를 받으세요.",
  legacy:"기존 비밀번호를 확인하세요. 분실했다면 기존 기기에서 인증하거나 관리자에게 문의하세요.",
  unavailable:"계정 상태를 관리자에게 확인하세요.",
  code:"가입코드를 확인하세요.",registered:"이미 가입한 계정입니다.",
  delivery:"메일을 발송하지 못했습니다. 관리자에게 문의하세요.",
  enrollment:"가입 조건이 변경되었습니다. 다시 인증하세요.",
  email:"이메일 주소 또는 도메인을 확인하세요.",
};
const post = accountClient(errors, "요청을 처리할 수 없습니다. 입력 내용과 로그인 상태를 확인하세요.", "");

type LoginMode="id"|"backup"|"password"|"email"|"signup"|"recover";
export function EmailLogin({connected,initial,signup,idSignup}:{idSignup?:string;signup:boolean;connected:()=>Promise<void>;initial?:string}){
  const allowId=idSignup==="open"||idSignup==="code";
  const localDefault=signup&&allowId&&!initial;
  const [recoveryReady,ready]=useState(false);
  const [backup,setBackup]=useState("");
  const [email,address]=useState(initial||""),[step,go]=useState(localDefault?"id":signup?"email":"password"),[challenge,set]=useState("");
  const [code,requireCode]=useState(false),[busy,lock]=useState(false),[error,warn]=useState("");
  const [mode,modeTo]=useState<LoginMode>(localDefault?"id":signup?"signup":"password");
  const [visible,reveal]=useState(false);
  const local=mode==="id"||mode==="backup";
  const recovering=mode==="recover"||mode==="backup";
  const [issued,showPassword]=useState(""),[notice,notify]=useState("");
  const field=useRef<HTMLInputElement>(null);
  const formRef=useRef<HTMLFormElement>(null);
  function checkRecovery(){
    if(recovering&&formRef.current)ready(Array.from(formRef.current.querySelectorAll<HTMLInputElement>("input[required]"))
      .every(field=>!!field.value.trim()&&field.validity.valid));
  }
  useEffect(checkRecovery,[recovering,step,email,challenge]);
  const entering=local||step==="email"||step==="password";
  function reset(next:LoginMode){
    const wantsId=next==="id"||next==="backup";
    if(next!=="password" && (wantsId ? email.includes("@") : !email.includes("@")))address("");
    ready(false);set("");go(next==="id"||next==="backup"||next==="password"?next:"email");warn("");modeTo(next);reveal(false);requireCode(false);
  }
  async function copy(){
    try{await navigator.clipboard.writeText(issued);notify("비밀번호를 복사했습니다.");}
    catch{field.current?.select();notify("선택한 비밀번호를 직접 복사하세요.");}
  }
  async function getBackup(){
    lock(true);warn("");
    try{
      const workspace = await recoveryWorkspace(email, "로그인한 계정을 확인하세요.");
      const r=await post("recovery-code",{method:"id",email,workspace});
      setBackup(r.recovery);
    }catch(e){warn(String(e).replace(/^Error: /,""));}finally{lock(false);}
  }
  const [wait,tick]=useState(0);
  useEffect(()=>{if(wait){const id=setTimeout(()=>tick(wait-1),1000);return ()=>clearTimeout(id);}},[wait]);
  async function run(form:FormData,resend=false,codeOnly=false){
    if(busy)return;
    lock(true);warn("");
    try{
      if(issued){await connected();return;}
      if(local){
        const account={method:"id",email:email.trim()};
        const r=recovering?await post("recover",{...account,recovery:form.get("recovery")}):
          await post("register",{...account,name:form.get("name"),code:form.get("code")});
        address(r.email);showPassword(r.password);return;
      }
      if(step==="password"){
        await post("login",{method:"password",email:email.trim(),password:form.get("password"),remember:form.has("remember")});
        await connected();return;
      }
      if(step==="email"||resend){
        const r=await post("send-code",{email:email.trim()});
        if(r.step==="trial"){go("trial");return;}
        tick(60);set(r.challenge);ready(false);go("otp");return;
      }
      if(step==="trial"){
        await post("login",{email:email.trim(),password:form.get("password")});
        await connected();return;
      }
      let ticket=challenge;
      if(step==="otp"){
        const r=await post("verify-code",{email:email.trim(),challenge,otp:form.get("otp")});
        ticket=r.challenge;set(ticket);requireCode(r.requiresCode);go(r.step);
        if(r.step==="signup" && recovering){
          reset("recover");warn("가입된 계정이 없습니다. 이메일을 확인하거나 회원가입을 진행하세요.");return;
        }
        if(r.step==="login" && mode==="signup")return;
        if(r.step!=="login")return;
      }
      const result=await post("complete",{issuePassword:recovering || (step==="signup" && !codeOnly),email:email.trim(),challenge:ticket,name:form.get("name"),password:form.get("password"),
        code:form.get("code"),remember:form.has("remember")});
      if(result.password){showPassword(result.password);return;}
      await connected();
    }catch(e){warn(String(e).replace(/^Error: /,""));}finally{lock(false);}
  }
  const choosing=entering && (mode==="password"||mode==="email");
  const title=choosing?"로그인":step==="signup"?"회원가입":step==="trial"?"시험 계정 로그인":
    step==="legacy"?"기존 계정 확인":recovering?"비밀번호 재발급":step==="otp"?"이메일 인증":
    step==="login"?(mode==="signup"?"이미 가입한 이메일입니다":busy?"로그인 중…":"로그인"):"회원가입";
  const action=step==="password"||step==="trial"?"로그인":step==="id"||step==="signup"?"가입하고 비밀번호 받기":
    step==="email"?"인증번호 받기":recovering?"새 비밀번호 발급받기":
    step==="otp"&&mode==="signup"?"이메일 인증하기":"로그인";
  return <main className="entry account-entry">
    <a className="wordmark" href={busy||issued?undefined:"#home"}><ServiceWordmark size={33}/></a>
    <div className="entry-body"><div className="entry-content">
    {issued?<div className="account-issued">
      <h1>비밀번호가 발급됐습니다</h1>
      <p>{email} 계정으로 로그인했습니다. 다른 기기에서도 쓸 수 있도록 비밀번호를 보관하세요.</p>
      <label htmlFor="issued-password">발급 비밀번호</label>
      <div className="issued-box">
        <input id="issued-password" ref={field} value={issued} readOnly autoComplete="off"
          spellCheck={false} onFocus={e=>e.currentTarget.select()}/>
        <button className="icon-btn" type="button" aria-label="비밀번호 복사" onClick={copy}>
          <Icon name="copy" size={17}/></button>
      </div>
      <div className="copy-status" role="status">{notice||"이 화면에서 한 번만 표시됩니다."}</div>
      {local&&(backup?<label>일회용 복구 코드<input value={backup} readOnly autoComplete="off" onFocus={e=>e.currentTarget.select()}/><small>비밀번호와 따로 보관하세요.</small></label>:
        <button className="account-switch" type="button" disabled={busy} onClick={()=>void getBackup()}>비밀번호 분실에 대비해 복구 코드 받기</button>)}
      {error&&<div role="alert">{error}</div>}
      <button type="button" className="primary full" disabled={busy} onClick={()=>void run(new FormData())}>보관했어요. 시작하기</button>
    </div>:<>
    <h1 className="auth-title">{title}</h1>
    {signup&&allowId&&entering?<div className="auth-methods" role="group" aria-label="가입 방법">
      <button type="button" aria-pressed={local} disabled={busy} onClick={()=>reset("id")}>비밀번호 발급</button>
      <button type="button" aria-pressed={!local} disabled={busy} onClick={()=>reset("signup")}>이메일 인증</button>
    </div>:recovering&&entering?<div className="auth-methods" role="group" aria-label="복구 방법">
      <button type="button" aria-pressed={local} disabled={busy} onClick={()=>reset("backup")}>아이디 복구 코드</button>
      <button type="button" aria-pressed={!local} disabled={busy} onClick={()=>reset("recover")}>이메일 인증</button>
    </div>:choosing ? <div className="auth-methods" role="group" aria-label="로그인 방법">
      <button type="button" aria-pressed={mode==="password"} disabled={busy} onClick={()=>reset("password")}>비밀번호</button>
      <button type="button" aria-pressed={mode==="email"} disabled={busy} onClick={()=>reset("email")}>이메일 인증번호</button>
    </div> : <p className="auth-caption">{step==="email" ? recovering?
      "가입한 이메일로 본인 확인 후 새 비밀번호를 발급합니다.":"이메일을 인증한 뒤 회원 정보를 입력하세요." :
      step==="otp"?<>{email}로 보낸 인증번호 6자리를 입력하세요.</>:email}</p>}
    <form key={mode+step} method="post" className="email-auth" ref={formRef} onInput={checkRecovery} onSubmit={e=>{
      e.preventDefault();
      const button=(e.nativeEvent as SubmitEvent).submitter;
      void run(new FormData(e.currentTarget),false,button?.id==="code-only");
    }}>
      {signup&&entering&&!recovering&&<small className="auth-hint">
        소속 기관이 승인한 공무원만 가입할 수 있습니다.{idSignup==="code"&&!local&&" 가입코드는 소속 기관 담당자에게 받으세요."}
      </small>}
      {local&&<span className="auth-hint">{recovering?"가입할 때 보관한 일회용 복구 코드를 입력하세요.":"메일 인증 없이 가입하면 비밀번호가 자동으로 발급됩니다."}</span>}
      {entering&&<label>{local?"아이디":step==="password"?"아이디 또는 이메일":"이메일"}<input autoFocus name="email" type={step==="email"?"email":"text"} autoComplete={signup&&!local?"email":"username"}
        placeholder={local?"영문, 숫자 등 3~32자":step==="password"?"아이디 또는 이메일 주소":"name@example.com"} readOnly={busy} required value={email} onChange={e=>address(e.target.value)}/></label>}
      {step==="password"&&(
        <div><label htmlFor="login-password">비밀번호</label>
          <div className="auth-secret"><input id="login-password" type={visible?"text":"password"} name="password" required readOnly={busy}
            maxLength={128} autoComplete="current-password"/>
            <button type="button" disabled={busy} aria-label={visible?"비밀번호 숨기기":"비밀번호 보기"}
              onClick={()=>reveal(!visible)}>{visible?"숨기기":"보기"}</button>
          </div>
        </div>
      )}
      {step==="password"&&error&&email.includes("@")&&<span className="auth-hint">이메일 인증을 한 적이 없다면 위의 이메일 인증번호로 먼저 본인 확인을 해 주세요.</span>}
      {step==="email" && mode==="email" && <span className="auth-hint">비밀번호 없이 이메일로 받은 인증번호로 로그인합니다.</span>}
      {recovering&&step!=="trial"&&<span className="auth-hint">새 비밀번호를 발급하면 기존 비밀번호는 사용할 수 없고 다른 기기에서는 로그아웃됩니다.</span>}
      {step==="otp"&&<><label>인증번호<input key={challenge} autoFocus name="otp" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required readOnly={busy}/></label>
        <div className="auth-options"><span>5분 이내 입력</span>
          <button type="button" className="account-switch" disabled={busy||!!wait} onClick={()=>void run(new FormData(),true)}>다시 보내기{wait?" ("+wait+"초)":""}</button></div></>}
      {step==="trial"&&<label>시험 계정 비밀번호<input autoFocus type="password" name="password" required autoComplete="current-password"/></label>}
      {step==="legacy"&&<label>기존 자료 보호를 위해 처음 한 번만 발급 비밀번호를 입력하세요.<input type="password" name="password" required autoComplete="current-password"/></label>}
      {step==="backup"&&<label>일회용 복구 코드<input type="password" name="recovery" autoComplete="off" maxLength={128} required/></label>}
      {(step==="signup"||step==="id")&&<><label>이름<input autoFocus={!local} name="name" maxLength={80} required autoComplete="name"/></label>
        {(code||(step==="id"&&idSignup==="code"))&&<label>가입코드<input name="code" type="password" autoComplete="off" required/></label>}
        { (code||step==="id"&&idSignup==="code")&&<small>필수 · 소속 기관 담당자에게 받은 가입코드를 입력하세요.</small>}</>}
      {step==="email"&&signup&&<small>{idSignup==="domain"?"기관이 허용한 도메인의 이메일만 등록할 수 있습니다.":idSignup==="invite"?"초대받은 이메일만 등록할 수 있습니다.":idSignup==="code"?"가입코드가 필요합니다. 기관 메일과 일반 메일 모두 인증할 수 있습니다.":"인증번호를 받을 수 있는 이메일을 입력하세요."}</small>}
      {(step==="signup"||step==="id"||step==="email"&&signup)&&<><small><a href="/about/#terms" target="_blank" rel="noreferrer">서비스 이용약관</a>과 <a href="/about/#privacy" target="_blank" rel="noreferrer">개인정보 처리방침</a>을 확인하세요. 기억 활용·자동 기억 생성·모델 개선 참여는 기본으로 켜지며 개인화에서 끌 수 있습니다.</small></>}
      {!local&&step!=="trial"&&step!=="email"&&<div className="auth-options">
        <label><input type="checkbox" name="remember"/> 90일간 로그인 유지</label>
        {step==="password"&&<button type="button" disabled={busy} className="account-switch" onClick={()=>reset(email&&!email.includes("@")?"backup":"recover")}>비밀번호를 잊으셨나요?</button>}
      </div>}
      {error&&<div role="alert">{error}</div>}
      <button type="submit" disabled={busy||(recovering&&step!=="trial"&&(!recoveryReady||step==="otp"&&!challenge))} className="primary full">{busy?"처리 중…":action}</button>
      {step==="signup"&&<button id="code-only" disabled={busy} type="submit" className="secondary full">이메일 인증번호만 사용해 가입</button>}
      {!entering&&<button type="button" disabled={busy} className="account-switch" onClick={()=>reset(mode)}>이메일 다시 입력</button>}
      {recovering&&<button type="button" disabled={busy} className="account-switch" onClick={()=>reset("password")}>로그인으로 돌아가기</button>}
      {entering&&!busy&&<div className="account-row">{signup?<>이미 계정이 있으신가요? <a href="#login">로그인</a></>:
        <>처음이신가요? <a href="#signup">회원가입</a></>}</div>}
    </form></>}</div></div>
  </main>;
}

type Member={name:string;email:string;id:string;models:string[];last:string;created:number;admin:boolean;verified:boolean;suspended:boolean};
type Listing={internalModels?:Record<string,string>;codes?:{id:string;label:string;remaining:number;expires:number}[];devices?:{label:string;expires:number;id:string;current:boolean}[];members?:Member[];models?:string[];mode:string;domains:string[]};
const date=(t:string|number)=>localTime(Number(t)*1000);
const policies:Record<string,string>={code:"가입코드",invite:"초대 전용",domain:"허용 도메인",open:"자유 가입"};
const memberStatus=(m:Member)=>m.suspended?"이용 정지":m.verified?"인증 완료":m.email.includes("@")?"이메일 미인증":"아이디 가입";
export function AccountManager({admin,close,workspace,operations}:{operations?:boolean;workspace:string;admin:boolean;close:()=>void}){
  const [list,show]=useState<Listing>(),[busy,lock]=useState(false),[message,notify]=useState("");
  const [settings,setSettings]=useState(false),[query,search]=useState(""),[filter,select]=useState("");
  const [policy,setPolicy]=useState("");
  const members=list?.members??[];
  const visible=members.filter(m=>(!filter||memberStatus(m)===filter)&&
    (m.name+" "+m.email).toLowerCase().includes(query.trim().toLowerCase()));
  const action=admin?"members":"devices";
  const [attempt,retry]=useState(0),[canRetry,allowRetry]=useState(false);
  function unavailable(error:unknown){
    show(undefined);allowRetry(!(error instanceof LoginRequired));
    notify(error instanceof LoginRequired?error.message:"목록을 불러오지 못했습니다. 잠시 후 다시 시도하세요.");
  }
  useEffect(()=>{
    let active=true;
    show(undefined);notify("");allowRetry(false);
    post("manage",{action},workspace).then(v=>{if(active)show(v);}).catch(e=>{if(active)unavailable(e);});
    return()=>{active=false;};
  },[action,workspace,attempt]);
  async function change(data:object){
    lock(true);notify("");
    try{
      const result=await post("manage",data,workspace);
      try{show(await post("manage",{action},workspace));notify(result.issued?"한 번만 표시됩니다. 안전하게 전달하세요. "+result.issued:"처리했습니다.");}catch(e){unavailable(e);}
    }catch(e){if(e instanceof LoginRequired)unavailable(e);else notify(e instanceof Error?e.message:"요청을 처리하지 못했습니다.");}finally{lock(false);}
  }
  return <Modal variant={admin?"member-panel":""} title={admin?"회원 관리":"로그인 기기"} close={close}>
    <div className="panel-body">
    <fieldset className="email-auth" disabled={busy}>
      {!list&&!message&&<span>불러오는 중…</span>}
      {message&&<div role="status">{message}</div>}
      {canRetry&&<button className="secondary" onClick={()=>retry(n=>n+1)}>다시 시도</button>}
      {list?.devices?.map(d=><div className="login-device" key={d.id}><span>{d.label||"브라우저"}<small>{date(d.expires)} 만료</small></span>
        {d.current?"현재 기기":<button className="secondary" onClick={()=>void change({action:"revoke",id:d.id})}>로그아웃</button>}</div>)}
      {(list?.devices?.length??0)>1&&<button className="secondary" onClick={()=>void change({action:"revoke",id:"others"})}>다른 모든 기기 로그아웃</button>}
      {list?.members&&<>
        <div className="member-nav">
          <button aria-pressed={!settings} onClick={()=>setSettings(false)}>회원 목록</button>
          <button aria-pressed={settings} onClick={()=>setSettings(true)}>초대·가입 설정</button>
          {operations&&<a href="/work/ops" target="_blank" rel="noreferrer">운영 현황 ↗</a>}
        </div>
        {settings?<div className="member-settings" key={list.mode}>
        <h3>회원 초대</h3>
        <form onSubmit={e=>{e.preventDefault();void change({action:"invite",email:new FormData(e.currentTarget).get("email")});}}>
          <label>이메일 초대 · 24시간 유효<input type="email" name="email" required/></label><button className="secondary">초대 보내기</button>
        </form>
        <h3>가입 설정</h3>
        <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void change({action:"policy",mode:f.get("mode"),domains:f.get("domains")});}}>
          <label>가입 방식<select name="mode" value={policy||list.mode} onChange={e=>setPolicy(e.target.value)}>
            {Object.entries(policies).map(([k,label])=><option key={k} value={k}>{label}</option>)}
          </select></label>
          <label hidden={(policy||list.mode)!=="domain"}>허용 도메인 (쉼표로 구분)<input name="domains" placeholder="korea.kr" defaultValue={list.domains.join(", ")}/></label>
          <button className="secondary">가입 방식 저장</button>
        </form>
        {(policy||list.mode)==="code"&&<section><h3>가입코드 관리</h3>
          <small>관리자 발급분만 표시합니다. 설치 시 지정한 공통 코드는 별도 관리합니다. 공개 게시하지 마세요.</small>
          {list.mode!=="code"?<p>가입 방식을 먼저 저장하세요.</p>:<form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void change({action:"issue-code",days:Number(f.get("days")),uses:Number(f.get("uses"))});}}>
          <label>유효 일수<input type="number" required min="1" max="90" defaultValue="1" name="days"/></label>
          <label>사용 횟수<input type="number" required min="1" max="500" defaultValue="1" name="uses"/></label><button className="primary" type="submit">가입코드 생성</button></form>}
          {!list.codes?.length&&<p>유효한 관리자 발급 코드가 없습니다.</p>}
          {list.codes?.map(c=><p key={c.id}>…{c.label} · {date(c.expires)} 만료 · {c.remaining}회 남음 <button onClick={()=>{if(confirm("이 가입코드를 폐기할까요?"))void change({action:"discard-code",id:c.id});}}>폐기</button></p>)}
        </section>}
        </div>:<>
        <div className="member-counts">
          <span>전체 회원<b>{members.length}명</b></span>
          <span>이메일 미인증<b>{members.filter(m=>memberStatus(m)==="이메일 미인증").length}명</b></span>
          <span>이용 정지<b>{members.filter(m=>m.suspended).length}명</b></span>
          <span>가입 방식<b>{policies[list.mode]}</b></span>
        </div>
        <div className="member-search">
          <input type="search" aria-label="회원 검색" placeholder="이름, 아이디 또는 이메일 검색" value={query} onChange={e=>search(e.target.value)}/>
          <select aria-label="회원 상태" value={filter} onChange={e=>select(e.target.value)}>
            <option value="">모든 상태</option><option>인증 완료</option><option>아이디 가입</option><option>이메일 미인증</option><option>이용 정지</option>
          </select>
        </div>
        <div className="member-list">
        {!visible.length&&<p>조건에 맞는 회원이 없습니다.</p>}
        {visible.map(m=><details key={m.id}>
          <summary>
            <span><b>{m.name||"이름 없음"} {m.admin&&"· 관리자"}</b><small>{m.email}</small></span>
            <span className="member-last">마지막 로그인<small>{m.last?date(m.last):"기록 없음"}</small></span>
            <span className={m.suspended?"member-state suspended":"member-state"}>{memberStatus(m)}</span>
          </summary>
          <div className="member-permissions">
          <small>가입 {date(m.created)} · 마지막 로그인 {m.last?date(m.last):"기록 없음"}</small>
          <b>{list.internalModels?"사용을 허용할 내부 AI":"사용 가능한 모델"}</b>
          {list.internalModels&&<small>현재 운영 중인 모델에만 연결됩니다. 모두 해제하면 문서 전용으로 이용합니다.</small>}
          <form onSubmit={e=>{e.preventDefault();const models=new FormData(e.currentTarget).getAll("models");if(models.length||list.internalModels)void change({action:"models",id:m.id,models});else notify("모델을 하나 이상 선택하세요.");}}>
            {list.models?.map(k=><label key={k}><input type="checkbox" name="models" value={k} defaultChecked={m.models.includes(k)}/> {list.internalModels?.[k]??k} </label>)}
            <button className="secondary">모델 저장</button>
          </form>
          {!m.admin&&<button className="secondary" onClick={()=>{if(m.suspended||confirm(m.email+" 계정을 정지하고 모든 기기에서 로그아웃할까요?"))void change({action:"suspend",id:m.id,enabled:!m.suspended});}}>{m.suspended?"정지 해제":"이용 정지"}</button>}
          </div>
        </details>)}
        </div>
        </>}
      </>}
    </fieldset></div>
  </Modal>;
}
