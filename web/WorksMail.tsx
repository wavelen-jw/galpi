import {useEffect,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";

export type Provider="imap"|"works";
type Step="waiting"|"returned"|"exchange"|"rejected"|"failed"|"expired"|"";
type Status={imap:boolean;works:{features?:string[];sync?:boolean;dispatch?:boolean;delegated?:boolean;allowContacts?:boolean;allowSend?:boolean;canSend?:boolean;canReadContacts?:boolean;canReadDirectory?:boolean;available:boolean;connected:boolean;reauth:boolean;generation:string;revokeFailed?:boolean;step?:Step}};
const problems={
  rejected:"네이버웍스에서 연결이 승인되지 않았습니다. 권한을 확인하고 다시 연결해 주세요.",
  failed:"네이버웍스 응답을 받았지만 연결을 마치지 못했습니다. 다시 연결해 주세요.",
  expired:"인증 시간이 만료되었습니다. 다시 연결해 주세요.",
};
const path="/collections/mail";

export function useMailbox(client:TeamClient){
  const [status,update]=useState<Status>();
  const [pending,wait]=useState<{generation?:string;expires:number}>();
  const generation=status?.works.generation;
  const [busy,lock]=useState(false);
  const [error,fail]=useState("");
  const [notice,show]=useState("");
  const [retry,reload]=useState(0);

  useEffect(()=>{
    if(!notice)return;
    const timer=window.setTimeout(()=>show(""),12000);
    return ()=>clearTimeout(timer);
  },[notice]);

  // The popup is untrusted. Only the server can confirm a new grant for this login.
  useEffect(()=>{
    if(busy)return;
    let active=true,loading=false,timer:number;
    async function refresh(){
      if(loading||document.hidden)return;
      clearTimeout(timer);loading=true;
      try{
        const result:Status=await request(client,path);
        if(!active)return;
        update(result);
        const {connected,step}=result.works;
        if(connected&&result.works.generation!==(pending?.generation??generation)){
          wait(undefined);fail("");return;
        }
        if(step==="rejected"||step==="failed"||step==="expired"){
          wait(undefined);fail(problems[step]);return;
        }
        if(step===""&&pending){
          wait(undefined);fail("인증 요청이 종료되었습니다. 다시 연결해 주세요.");
          return;
        }
        if(!pending){
          if(step==="waiting"||step==="returned"||step==="exchange"){
            fail("");wait({generation:result.works.generation,expires:Date.now()+600000});
          }
          return;
        }
      }catch{
        if(!active)return;
        if(!pending){fail("메일함 연결 상태를 확인하지 못했습니다.");return;}
      }finally{loading=false;}
      // A provider can sever the window reference via COOP while sign-in is still in progress.
      if(Date.now()>=pending.expires){
        wait(undefined);fail(problems.expired);return;
      }
      timer=window.setTimeout(refresh,1500);
    }
    void refresh();
    document.addEventListener("visibilitychange",refresh);
    window.addEventListener("focus",refresh);
    return ()=>{
      active=false;clearTimeout(timer);
      document.removeEventListener("visibilitychange",refresh);
      window.removeEventListener("focus",refresh);
    };
  },[client,pending,busy,retry,generation]);

  async function connect(send=false,contacts=false,directory=false){
    fail("");show("");
    if(status?.works.delegated){
      const extra=contacts?" 및 주소록 읽기":send?" 및 메일 발송":"";
      if(!confirm("기관에 등록된 본인 계정으로 메일 조회"+extra+" 권한을 연결할까요? 연결한 취합은 해제할 때까지 자동으로 회신을 확인합니다."))return;
      lock(true);
      try{
        await request(client,path+"/works/connect?consent=true"+(contacts?"&contacts=true":send?"&send=true":""),"POST");
        update(await request(client,path,"GET"));show("본인 메일 연결을 확인했습니다.");
      }catch{fail("기관 계정 매핑과 앱 권한을 확인하세요. 기존 제출본은 유지됩니다.");}
      finally{lock(false);}
      return;
    }
    const popup=window.open("about:blank","_blank",pending?"":"popup,width=520,height=720");
    if(!popup){fail("이 사이트의 팝업을 허용한 뒤 다시 연결해 주세요.");return;}
    // Open synchronously for popup blockers. The provider cannot navigate the manager's window.
    popup.opener=null;
    lock(true);
    try{
      const {url}=await request(client,path+"/works/connect"+(directory?"?directory=true":contacts?"?contacts=true":send?"?send=true":""),"POST");
      if(popup.closed||new URL(url).protocol!=="https:")throw Error();
      popup.location.replace(url);
      wait({generation,expires:Date.now()+600000});
    }catch{
      popup.close();fail("네이버웍스 인증 화면을 열지 못했습니다. 다시 시도해 주세요.");
    }finally{lock(false);}
  }
  async function disconnect(){
    if(!confirm("네이버웍스 연결을 해제할까요? 모든 취합에서 이 메일함의 자동 확인이 중지됩니다. 기존 제출 이력은 유지됩니다."))return;
    fail("");lock(true);
    try{
      const result:Status=await request(client,path+"/works/disconnect","POST");
      update(result);wait(undefined);
      if(result.works.revokeFailed)show("온편집에서 연결을 해제했습니다. 네이버웍스에서 앱 접근 권한이 해제됐는지 확인하세요.");
    }catch{fail("네이버웍스 연결을 해제하지 못했습니다. 다시 시도해 주세요.");}
    finally{lock(false);}
  }
  const imap=status?.imap;
  const works=status?.works;
  return {enabled:imap||works?.available,imap,works,connect,disconnect,error,notice,busy:busy||!!pending,
    pending:!!pending,starting:busy,refresh:()=>{fail("");reload(n=>n+1);}};
}

export type Mailbox=ReturnType<typeof useMailbox>;
type Controls={mailbox:Mailbox;busy:boolean};

export function WorksButton({mailbox,busy}:Controls){
  const step=mailbox.works?.step;
  return <>
    {mailbox.pending&&<small role="status">
      {step==="returned"?"네이버웍스 응답을 받았습니다. 온편집 로그인을 확인하고 있습니다.":
        step==="exchange"?"네이버웍스 메일 권한을 확인하고 있습니다.":
          "인증 결과를 기다리고 있습니다. 다시 시작하면 새 탭이 열리고 이전 요청은 취소됩니다."}
    </small>}
    <button type="button" className="secondary" disabled={busy||mailbox.starting} onClick={()=>void mailbox.connect()}>
      <Icon name="mail" size={16}/>{mailbox.pending?"인증 다시 시작":mailbox.works?.connected||mailbox.works?.reauth?"네이버웍스 재인증":"네이버웍스 연결"}
    </button>
  </>;
}

export function WorksAccount({mailbox,busy}:Controls){
  const {works,error}=mailbox;
  const connected=works?.connected&&!works.reauth&&works.sync!==false;
  // The task card already offers sign-in when this is the only mailbox.
  const controls=works?.available&&(connected||works.reauth||mailbox.imap||mailbox.pending);
  if(!controls&&!error&&!mailbox.notice)return null;
  const actions=<div className="collection-mail-actions">
    <WorksButton mailbox={mailbox} busy={busy}/>
    {(works?.connected||works?.reauth)&&<button type="button" className="collection-more" disabled={busy||mailbox.starting}
      aria-label="네이버웍스 연결 해제" onClick={()=>void mailbox.disconnect()}>연결 해제</button>}
  </div>;
  return <div className="collection-account">
    {controls&&(connected&&!mailbox.pending&&!error?
      <details><summary>네이버웍스 연결됨 · 관리</summary>{actions}</details>:
      <div className="collection-tools">{works?.reauth&&<span>네이버웍스 재인증 필요</span>}{actions}</div>)}
    {mailbox.notice&&<div className="collection-notice" role="status">{mailbox.notice}</div>}
    {error&&<div role="alert">{error} <button className="secondary" onClick={mailbox.refresh}>다시 확인</button></div>}
  </div>;
}

export function MailStart({mailbox,busy,pick,label}:Controls & {pick:(p:Provider)=>void;label:string}){
  if(!mailbox.enabled)return null;
  const {works,imap}=mailbox;
  const connected=works?.connected&&!works.reauth&&works.sync!==false;
  return <div className="collection-mail-actions collection-mail-start">
    {works?.available&&works.sync!==false&&(!connected||mailbox.pending)&&<WorksButton mailbox={mailbox} busy={busy}/>}
    {(connected||imap)&&<button type="button" className="secondary" disabled={busy||!!connected&&mailbox.busy}
      onClick={()=>pick(connected?"works":"imap")}><Icon name="mail" size={16}/>{label}</button>}
    {connected&&imap&&<button type="button" className="collection-more" disabled={busy}
      onClick={()=>pick("imap")}>IMAP에서 선택</button>}
    {mailbox.error&&<div role="alert">{mailbox.error}</div>}
  </div>;
}
