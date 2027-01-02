import {useEffect,useState} from "react";
import {taskLabel,type Activity} from "./sidebar";
import {marketRequest} from "./marketRequest";
import type {MarketNotice} from "./MarketActivity";
import {Icon,Modal} from "./ui";
import {request,type TeamClient,type TeamLink} from "./Teams";
import {fileTime} from "./versionLabel";

type AlertItem={id:string;team:string;doc:string;name:string;source:string;actor:string;number:number;created:number;kind:string;unread:boolean};

export function useAlerts(client:TeamClient|undefined,invitations:number,tasks:Activity[],account:string,model:string,workspace:string){
  const [open,show]=useState(false);
  const [reloadAlerts,refreshAlerts]=useState(0);
  const [alertsFailed,failAlerts]=useState(false);
  const [batch,setBatch]=useState<{owner:TeamClient;items:AlertItem[]}>();
  const events=batch?.owner===client?batch?.items??[]:[];
  const alertsReady=!!batch&&batch.owner===client;
  useEffect(()=>{
    if(!client)return;
    let active=true,checking=false,expired=false;
    const scoped={...client,onExpired:()=>{expired=true;client.onExpired?.();}};
    const check=()=>{
      if(document.hidden||checking||expired)return;
      checking=true;
      void request(scoped,"/notifications").then(items=>{
        if(active){failAlerts(false);setBatch({owner:client,items});}
      }).catch(()=>{if(active)failAlerts(true);}).finally(()=>{checking=false;});
    };
    check();
    const timer=window.setInterval(check,60000);
    window.addEventListener("focus",check);
    return ()=>{active=false;clearInterval(timer);window.removeEventListener("focus",check);};
  },[client,open,reloadAlerts]);
  const [inbox,setInbox]=useState<{account:string;items:MarketNotice[];failed?:boolean}>();
  const notices=account&&inbox?.account===account?inbox.items:[];
  const marketReady=!account||inbox?.account===account;
  useEffect(()=>{
    if(!client||!account)return;
    let controller:AbortController|undefined;
    function check(){
      if(document.hidden)return;
      controller?.abort();
      const next=new AbortController();
      controller=next;
      void marketRequest(account,{action:"market.list",inboxOnly:true,model,workspace},next.signal)
        .then(({response,result})=>{
          if(!response.ok||!Array.isArray(result.notifications))throw Error();
          if(!next.signal.aborted)setInbox({account,items:result.notifications});
        }).catch(()=>{if(!next.signal.aborted)setInbox(old=>({account,items:old?.account===account?old.items:[],failed:true}));});
    }
    check();
    const timer=setInterval(check,300000);
    window.addEventListener("market-inbox-changed",check);
    return ()=>{controller?.abort();clearInterval(timer);window.removeEventListener("market-inbox-changed",check);};
  },[client,account,model,workspace,open,reloadAlerts]);
  async function markNotice(notification?:string){
    const {response}=await marketRequest(account,{action:"market.read",inboxOnly:true,model,workspace,notification},new AbortController().signal);
    if(!response.ok)throw Error();
    refreshAlerts(n=>n+1);
  }
  const unread=events.filter(e=>e.unread).length+invitations+notices.filter(n=>!n.read).length+tasks.filter(t=>t.head_status!=="running").length;
  const button=client&&<button className="icon-btn desk-alert" aria-haspopup="dialog" title="알림함"
    aria-label={"알림함 · 미확인 "+unread+"건"} onClick={()=>show(true)}>
    <Icon name="bell" size={20}/>{unread>0&&<b>{unread>99?"99+":unread}</b>}</button>;
  return {open,show,button,events,notices,markNotice,marketReady,marketFailed:!!account&&inbox?.account===account&&inbox.failed,alertsReady,alertsFailed,refreshAlerts};
}

export function AlertCenter({alerts,client,invitations,openTeam,tasks,markTask,openTask,busy}:{
  alerts:ReturnType<typeof useAlerts>;client:TeamClient;invitations:number;tasks:Activity[];busy:boolean;openTask:(task:Activity)=>void;markTask:(task:Activity)=>Promise<void>;openTeam:(link?:TeamLink)=>void
}){
  const {events,notices,alertsReady,alertsFailed,refreshAlerts}=alerts;
  const [onlyUnread,toggleUnread]=useState(false);
  const [alertOrder,orderAlerts]=useState("latest");
  const [blocked,lock]=useState(false);
  const [error,fail]=useState("");
  async function perform(fn:()=>Promise<void>){
    if(blocked)return;
    lock(true);fail("");
    try{await fn();}catch{fail("알림을 처리하지 못했습니다. 새로고침 후 다시 시도해 주세요.");}
    finally{lock(false);}
  }
  return <Modal title="알림함" variant="alert-center" close={()=>alerts.show(false)}>
    <div className="panel-body">
    <div className="workspace-files">
      <div className="alert-controls">
        <div role="group" aria-label="알림 필터">
        <button aria-pressed={!onlyUnread} onClick={()=>toggleUnread(false)}>전체</button>
        <button aria-pressed={onlyUnread} onClick={()=>toggleUnread(true)}>읽지 않음</button>
        <select aria-label="알림 정렬" value={alertOrder} onChange={e=>orderAlerts(e.target.value)}>
          <option value="latest">최신순</option><option value="oldest">오래된순</option><option value="name">이름순</option>
        </select>
        </div>
        <div role="group" aria-label="알림 관리">
        <button onClick={()=>refreshAlerts(n=>n+1)}>새로고침</button>
        <button disabled={blocked||!(events.some(e=>e.unread)||notices.some(n=>!n.read)||tasks.some(t=>t.head_status!=="running"))} onClick={()=>void perform(async()=>{
          try{
            for(const task of tasks)if(task.head_status!=="running")await markTask(task);
            if(notices.some(n=>!n.read))await alerts.markNotice();
            if(events.some(e=>e.unread))await request(client,"/notifications/read","POST",{ids:events.filter(e=>e.unread).map(e=>e.id)});
          }
          finally{refreshAlerts(n=>n+1);}
        })}>모두 읽음</button>
        </div>
      </div>
      {tasks.length>0&&<section aria-label="대화 작업">
        <h3>대화 작업</h3><small>작업을 누르면 대화로 이동합니다. 읽은 작업은 목록에서 사라집니다.</small>
        {[...tasks].sort((a,b)=>alertOrder==="name"?a.title.localeCompare(b.title,"ko"):alertOrder==="oldest"?a.started-b.started:b.started-a.started).map(t=><div key={t.head} className="notice-row">
          <button className="hub-line" title="대화에서 보기" disabled={busy||blocked} onClick={()=>openTask(t)}>
            <Icon name="file"/><span><b>{taskLabel(t)}</b><small>{t.title||"새 대화"} · {fileTime(t.started*1000)}</small></span>
          </button>
          {t.head_status!=="running"&&<button className="secondary" disabled={blocked} onClick={()=>void perform(()=>markTask(t))}>읽음</button>}
        </div>)}
      </section>}
      {alerts.marketFailed&&<p role="alert">업무도구 알림을 불러오지 못했습니다.</p>}
      {notices.some(n=>!onlyUnread||!n.read)&&<section aria-label="업무도구 알림">
        <h3>업무도구</h3>
        {notices.filter(n=>!onlyUnread||!n.read).sort((a,b)=>alertOrder==="name"?a.name.localeCompare(b.name,"ko"):alertOrder==="oldest"?a.created-b.created:b.created-a.created)
          .map(n=><div key={n.id} className="notice-row">
            <span><b>{n.name} · {n.action}</b><small>{n.message} · {fileTime(n.created*1000)}</small></span>
            {!n.read&&<button className="secondary" disabled={blocked} onClick={()=>void perform(()=>alerts.markNotice(n.id))}>읽음</button>}
          </div>)}
      </section>}
      {(!!invitations||events.some(e=>!onlyUnread||e.unread))&&<h3>초대 · 공유 문서</h3>}
      {alertsFailed&&<p role="alert">알림을 불러오지 못했습니다. 새로고침해 주세요.</p>}
      {!!invitations&&<button className="hub-line" onClick={()=>openTeam()}><Icon name="people"/>받은 초대 {invitations}건 확인</button>}
      {(!alertsReady||!alerts.marketReady)&&<p role="status">알림을 불러오는 중…</p>}
      {alertsReady&&alerts.marketReady&&!alertsFailed&&!alerts.marketFailed&&!tasks.length&&!notices.some(n=>!onlyUnread||!n.read)&&!events.some(e=>!onlyUnread||e.unread)&&!invitations&&<p>{onlyUnread?"읽지 않은 알림이 없습니다.":"알림이 없습니다."}</p>}
      {!onlyUnread&&events.some(e=>!e.unread)&&<small>읽은 알림을 포함해 최근 알림을 최대 80개까지 표시합니다.</small>}
      {events.filter(e=>!onlyUnread||e.unread)
        .sort((a,b)=>alertOrder==="name"?a.name.localeCompare(b.name,"ko"):alertOrder==="oldest"?a.created-b.created:b.created-a.created)
        .map(e=><button key={e.id} className="hub-line" onClick={()=>void perform(async()=>{
        await request(client,"/notifications/"+e.id,"PUT");
        refreshAlerts(n=>n+1);
        openTeam({team:e.team,doc:e.doc,source:e.source});
      })}>
        <Icon name="file"/><span>{e.unread&&<strong className="hub-state">새 알림</strong>} {e.actor} · {e.kind}
        <small>{e.name}{e.number>0&&" · v"+e.number} · {fileTime(e.created*1000)}</small></span><Icon name="right"/></button>)}
      {error&&<p role="alert">{error}</p>}
    </div>
    </div>
  </Modal>;
}
