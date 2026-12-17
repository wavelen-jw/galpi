import { useRef, useState, type FormEvent } from "react";
import { Brand, Icon } from "./ui";
import { SERVICE_NAME } from "./serviceName";

type Props = {
  previous?:boolean;
  delivery?:"email"|"screen";
  initialError:string;
  connected:()=>Promise<void>;
};
type Issued = {email:string; password:string; persistent:boolean};
const errors: Record<string,string> = {
  recovery:"이메일과 복구 코드를 확인해 주세요. 이미 사용한 복구 코드는 다시 쓸 수 없습니다.",
  credentials:"이메일 주소와 비밀번호를 확인해 주세요.",
  name:"이름을 1~80자로 입력해 주세요. 공백만 사용할 수 없습니다.",
  email:"올바른 이메일 주소를 입력해 주세요.",
  code:"가입용 접속 코드를 확인해 주세요.",
  invite_unavailable:"현재 회원가입 코드를 사용할 수 없습니다. 운영자에게 문의해 주세요.",
  registered:"이미 가입한 이메일입니다. 발급받은 비밀번호로 로그인해 주세요.",
  original_browser:"기존 작업을 확인할 수 없습니다. 가입할 때 사용한 브라우저에서 다시 시도해 주세요.",
  link_pending:"이 브라우저의 기존 작업을 연결하는 가입 절차가 진행 중입니다. 기존 신청 메일을 확인해 주세요.",
  too_many:"시도 횟수가 많습니다. 잠시 후 다시 시도해 주세요.",
  delivery:"메일을 보내지 못했습니다. 잠시 후 회원가입을 다시 시도해 주세요.",
};

async function request(mode:"login"|"register"|"recover"|"recovery-code", body:Record<string,string|boolean>) {
  const response=await fetch("/work/account/"+mode,{
    method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify(body), cache:"no-store", redirect:"error",
  });
  const data=await response.json();
  if (!response.ok) throw Error(errors[data.detail] || "요청을 처리하지 못했습니다. 다시 시도해 주세요.");
  return data;
}

// A server session already exists when the one-time credential is displayed.
// Never replay the password or copy it to URLs, storage or the chat model.
export function AccountEntry({previous,delivery,initialError,connected}:Props) {
  const [signup,signingUp]=useState(false);
  const [recovery,reset]=useState(false);
  const [email,setEmail]=useState("");
  const [issued,setIssued]=useState<Issued|null>(null);
  const [mailed,notice]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,report]=useState(initialError);
  const [copyStatus,feedback]=useState("");
  const password=useRef<HTMLInputElement>(null);

  const emailMode=delivery==="email";
  const title=issued?(recovery?"계정을 복구했습니다":"가입이 완료됐습니다"):recovery?"계정 복구":signup?"회원가입":"로그인";
  const hint=issued && recovery ? "기존 비밀번호와 다른 기기의 로그인이 해제됐습니다. 이 브라우저에 자동 로그인됩니다. 새 비밀번호를 보관하고 개인화에서 복구 코드를 다시 발급하세요." :
    recovery ? "개인화에서 발급한 일회용 복구 코드를 입력하세요. 이 브라우저가 새 자동 로그인 기기가 되며 다른 기기에서는 로그아웃됩니다." :
    issued?(issued.persistent?"이 브라우저에서는 자동 로그인됩니다. 다른 기기나 브라우저에서 사용할 비밀번호를 보관해 주세요.":
    "로그인했습니다. 다음에 사용할 새 비밀번호를 보관해 주세요."):
    signup?(emailMode?"가입하면 이메일로 임시 비밀번호를 보내 드립니다.":"가입하면 이 브라우저에서 자동 로그인됩니다. 다른 기기에서 쓸 비밀번호도 함께 발급됩니다."):
    mailed?"메일로 보낸 임시 비밀번호를 30분 안에 입력해 주세요.":"내 대화와 자료를 다른 기기에서도 이어서 이용하세요.";

  function changeMode(next:boolean,restore=false) {
    reset(restore);
    signingUp(next);
    report("");
    notice(false);
    feedback("");
    setIssued(null);
  }
  async function copyPassword() {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.password);
      feedback("비밀번호를 복사했습니다.");
    } catch {
      password.current?.select();
      feedback("선택한 비밀번호를 직접 복사해 주세요.");
    }
  }
  async function perform(action:()=>Promise<void>) {
    if (busy) return;
    setBusy(true);
    report("");
    try { await action(); }
    catch (e) {
      report(e instanceof Error && Object.values(errors).includes(e.message) ? e.message :
        "연결을 확인한 후 다시 시도해 주세요.");
    } finally {setBusy(false);}
  }
  async function signIn(value:string) {
    const data=await request("login",{email:email.trim(),password:value});
    // A mailed first-login password is replaced once. Only the authenticated
    // browser gets the permanent value, even when SMTP is enabled.
    if (data.password) {
      setIssued({email:data.email,password:data.password,persistent:data.persistent});
      return;
    }
    await connected();
  }
  function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const data=new FormData(e.currentTarget);
    void perform(async()=>{
      if (recovery) {
        const result=await request("recover",{email:email.trim(),recovery:String(data.get("recovery")||"").trim()});
        setIssued({email:result.email,password:result.password,persistent:true});
      } else if (signup) {
        const name=String(data.get("name")||"").trim();
        if (!name) throw Error(errors.name);
        const result=await request("register",{name,email:email.trim(), code:String(data.get("code")||"").trim(),
          link:data.has("link")});
        setEmail(result.email);
        if(result.delivery==="email"){
          signingUp(false);
          notice(true);
        } else {
          setIssued({email:result.email,password:result.password,persistent:true});
        }
      } else {
        await signIn(String(data.get("password")||""));
      }
    });
  }
  return <main className="entry account-entry">
    <div className="entry-art" aria-hidden="true" />
    <div className="wordmark"><Brand size={33}/>{SERVICE_NAME}</div>
    <div className="entry-body"><div className="entry-content">
      <h1>{title}</h1>
      <p>{hint}</p>
      {issued ? <div className="account-issued">
        <div className="account-address"><Icon name="user" size={17}/><b>{issued.email}</b></div>
        <label htmlFor="issued-password">발급 비밀번호</label>
        <div className="issued-box">
          <input id="issued-password" value={issued.password} readOnly ref={password}
            autoComplete="off" spellCheck={false} onFocus={e=>e.currentTarget.select()}/>
          <button className="icon-btn" type="button" aria-label="비밀번호 복사" title="비밀번호 복사"
            onClick={copyPassword}><Icon name={copyStatus.startsWith("비밀번호를 복사")?"check":"copy"}/></button>
        </div>
        <div className="copy-status" role="status">{copyStatus||"비밀번호는 이 화면에서 한 번만 표시됩니다."}</div>
        {error&&<div role="alert">{error}</div>}
        <button className="primary full" type="button" disabled={busy}
          onClick={()=>void perform(connected)}>
          {busy?"확인 중…":"보관했어요. 시작하기"}<Icon name="arrow" size={17}/>
        </button>
      </div> : <>
        <form key={signup?"register":recovery?"recover":"login"} method="post" onSubmit={submit}>
          {signup && <>
            <label htmlFor="account-name">이름</label>
            <div className="entry-field"><Icon name="user" size={18}/>
              <input id="account-name" name="name" type="text" autoComplete="name"
                placeholder="이름을 입력하세요" required readOnly={busy} maxLength={80} spellCheck={false}
                autoFocus={!window.matchMedia("(pointer: coarse)").matches}/>
            </div>
          </>}
          <label htmlFor="account-email">이메일 주소</label>
          <div className="entry-field"><Icon name="mail" size={18}/>
            <input id="account-email" name="email" type="email" autoComplete={signup?"email":"username"}
              value={email} onChange={e=>setEmail(e.target.value)} required readOnly={busy}
              placeholder="name@example.com" maxLength={254} autoCapitalize="none" spellCheck={false}
              autoFocus={!window.matchMedia("(pointer: coarse)").matches && !signup && !mailed}/>
          </div>
          {recovery ? <>
            <label htmlFor="recovery-key">일회용 복구 코드</label>
            <div className="entry-field"><Icon name="lock" size={18}/>
              <input id="recovery-key" type="password" name="recovery" required readOnly={busy} autoComplete="one-time-code"
                maxLength={128} placeholder="RK-로 시작하는 복구 코드"/>
            </div>
            <p>코드가 없으면 로그인된 가입 브라우저에서 개인화 → 계정 복구를 열어 발급하세요.</p>
          </> : signup ? <>
            <label htmlFor="signup-code">가입용 접속 코드</label>
            <div className="entry-field"><Icon name="lock" size={18}/>
              <input id="signup-code" type="password" name="code" required autoComplete="one-time-code"
                placeholder="발급된 가입 코드" maxLength={128} readOnly={busy}/>
            </div>
            {previous && <label className="account-link">
              <input type="checkbox" name="link" disabled={busy}/>
              <span>이 브라우저의 기존 작업 연결
                <small>내 대화·자료·기억·섹션이 맞을 때만 선택하세요.{emailMode?" 첫 로그인은 이 브라우저에서 해 주세요.":""}</small>
              </span>
            </label>}
          </> : <>
            <label htmlFor="account-password">{mailed?"임시 비밀번호":"비밀번호"}</label>
            <div className="entry-field"><Icon name="lock" size={18}/>
              <input id="account-password" name="password" type="password" required readOnly={busy}
                autoComplete={mailed?"one-time-code":"current-password"} maxLength={128}
                placeholder={mailed?"메일에서 받은 임시 비밀번호":"발급받은 비밀번호"} autoFocus={mailed}/>
            </div>
          </>}
          {error&&<div role="alert">{error}</div>}
          <button className="primary full" type="submit" disabled={busy}>
            {busy?"확인 중…":signup?"가입하고 비밀번호 받기":recovery?"복구하고 새 비밀번호 받기":"로그인"}
            <Icon name="arrow" size={18}/>
          </button>
        </form>
        <div className="account-row">{signup || recovery?"이미 계정이 있으신가요?":"처음 오셨나요?"}
          <button type="button" className="account-switch" onClick={()=>changeMode(!signup && !recovery)} disabled={busy}>
            {signup || recovery?"로그인":"회원가입"}
          </button>
        </div>
        {!signup && !recovery && <div className="account-row"><button className="account-switch" disabled={busy}
          onClick={()=>changeMode(false,true)}>비밀번호를 잊으셨나요?</button></div>}
      </>}
      <a className="intro-link" href="/about/" target="_blank" rel="noopener noreferrer">서비스 소개<Icon name="external" size={15}/></a>
    </div></div>
  </main>;
}

export function RecoveryCode({email,workspace,trusted}:{email:string;workspace:string;trusted:boolean}) {
  const [secret,setSecret]=useState("");
  const [error,fail]=useState("");
  const [busy,wait]=useState(false);
  async function issue() {
    if (!trusted || busy || !window.confirm("새 복구 코드를 발급하면 이전 복구 코드는 만료됩니다. 계속할까요?")) return;
    wait(true); fail("");
    try {
      const reply=await request("recovery-code",{email,workspace});
      setSecret(reply.recovery);
    } catch { fail("로그인을 확인하고 가입 브라우저에서 다시 시도하세요."); }
    finally { wait(false); }
  }
  return <details className="work-detail" onToggle={e=>{if(!e.currentTarget.open)setSecret("");}}>
    <summary>계정 복구</summary>
    {trusted ? <>
      <p>비밀번호를 잊거나 기기를 바꾸면 이 코드로 새 비밀번호를 받을 수 있습니다. 비밀번호와 따로 보관하세요.</p>
      {secret ? <div className="data-actions">
        <input aria-label="발급된 복구 코드" value={secret} readOnly autoComplete="off" spellCheck={false}
          style={{minWidth:0,width:"min(25em,100%)"}} onFocus={e=>e.currentTarget.select()}/>
        <button type="button" onClick={()=>setSecret("")}>보관했어요</button>
        <small>화면을 닫으면 다시 볼 수 없습니다.</small>
      </div> : <button type="button" className="secondary" disabled={busy} onClick={()=>void issue()}>일회용 복구 코드 발급</button>}
      {error && <p role="alert">{error}</p>}
    </>:<p>가입하거나 마지막으로 계정을 복구한 브라우저에서 일회용 복구 코드를 발급할 수 있습니다.</p>}
  </details>;
}
