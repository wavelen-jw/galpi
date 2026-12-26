import {useEffect,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";

export type Provider="imap"|"works";
type Status={imap:boolean;works:{available:boolean;connected:boolean;reauth:boolean;generation:string;revokeFailed?:boolean}};
const path="/collections/mail";

export function useMailbox(client:TeamClient){
  const [status,update]=useState<Status>();
  const [pending,wait]=useState<{popup:Window;generation?:string;expires:number}>();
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
      const closed=pending?.popup.closed;
      try{
        const result:Status=await request(client,path);
        if(!active)return;
        if(!pending){update(result);return;}
        if(result.works.connected&&result.works.generation!==pending.generation){
          update(result);wait(undefined);fail("");return;
        }
      }catch{
        if(!active)return;
        if(!pending){fail("메일함 연결 상태를 확인하지 못했습니다.");return;}
      }finally{loading=false;}
      // Cross-origin isolation can sever the window reference during sign-in.
      if((closed&&document.hasFocus())||Date.now()>=pending.expires){
        wait(undefined);fail("네이버웍스 인증을 완료하지 못했습니다. 다시 연결해 주세요.");return;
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
  },[client,pending,busy,retry]);

  async function connect(){
    fail("");show("");
    const popup=window.open("about:blank","_blank","popup,width=520,height=720");
    if(!popup){fail("이 사이트의 팝업을 허용한 뒤 다시 연결해 주세요.");return;}
    // Open synchronously for popup blockers. The provider cannot navigate the manager's window.
    popup.opener=null;
    lock(true);
    try{
      const {url}=await request(client,path+"/works/connect","POST");
      if(popup.closed||new URL(url).protocol!=="https:")throw Error();
      popup.location.replace(url);
      wait({popup,generation:status?.works?.generation,expires:Date.now()+600000});
    }catch{
      popup.close();fail("네이버웍스 인증 화면을 열지 못했습니다. 다시 시도해 주세요.");
    }finally{lock(false);}
  }
  async function disconnect(){
    if(!confirm("네이버웍스 연결을 해제할까요? 모든 취합에서 이 메일함의 자동 확인이 중지됩니다. 기존 제출 이력은 유지됩니다."))return;
    fail("");lock(true);
    try{
      const result:Status=await request(client,path+"/works/disconnect","POST");
      update(result);
      if(result.works.revokeFailed)show("갈피에서 연결을 해제했습니다. 네이버웍스에서 앱 접근 권한이 해제됐는지 확인하세요.");
    }catch{fail("네이버웍스 연결을 해제하지 못했습니다. 다시 시도해 주세요.");}
    finally{lock(false);}
  }
  const imap=status?.imap;
  const works=status?.works;
  return {enabled:imap||works?.available,imap,works,connect,disconnect,error,notice,busy:busy||!!pending,
    pending:!!pending,refresh:()=>{fail("");reload(n=>n+1);}};
}

export type Mailbox=ReturnType<typeof useMailbox>;
type Controls={mailbox:Mailbox;busy:boolean};

export function WorksButton({mailbox,busy}:Controls){
  return <button type="button" className="secondary" disabled={busy||mailbox.busy} onClick={()=>void mailbox.connect()}>
    <Icon name="mail" size={16}/>{mailbox.pending?"인증 대기 중…":mailbox.works?.connected||mailbox.works?.reauth?"네이버웍스 재인증":"네이버웍스 연결"}
  </button>;
}

export function WorksAccount({mailbox,busy}:Controls){
  const {works,error}=mailbox;
  if(!works?.available&&!error)return null;
  return <div className="collection-account">
    {works?.available&&<div className="collection-tools">
      <span>{works.reauth?"네이버웍스 재인증 필요":works.connected?"네이버웍스 연결됨":"보낸 메일을 선택해 HWPX 회신을 취합하세요."}</span>
      <div className="collection-mail-actions">
        <WorksButton mailbox={mailbox} busy={busy}/>
        {(works.connected||works.reauth)&&<button type="button" className="collection-more" disabled={busy||mailbox.busy}
          aria-label="네이버웍스 연결 해제" onClick={()=>void mailbox.disconnect()}>연결 해제</button>}
      </div>
    </div>}
    {mailbox.notice&&<div className="collection-notice" role="status">{mailbox.notice}</div>}
    {error&&<div role="alert">{error} <button className="secondary" onClick={mailbox.refresh}>다시 확인</button></div>}
  </div>;
}

export function MailStart({mailbox,busy,pick,label}:Controls & {pick:(p:Provider)=>void;label:string}){
  if(!mailbox.enabled)return null;
  const {works,imap}=mailbox;
  const connected=works?.connected&&!works.reauth;
  return <div className="collection-mail-actions collection-mail-start">
    {works?.available&&!connected&&<WorksButton mailbox={mailbox} busy={busy}/>}
    {(connected||imap)&&<button type="button" className="secondary" disabled={busy||mailbox.busy}
      onClick={()=>pick(connected?"works":"imap")}><Icon name="mail" size={16}/>{label}</button>}
    {connected&&imap&&<button type="button" className="collection-more" disabled={busy||mailbox.busy}
      onClick={()=>pick("imap")}>IMAP에서 선택</button>}
    {mailbox.error&&<div role="alert">{mailbox.error}</div>}
  </div>;
}
