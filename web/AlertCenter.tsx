import {useEffect,useState} from "react";
import {Icon,Modal} from "./ui";
import {request,type TeamClient,type TeamLink} from "./Teams";
import {localTime} from "./versionLabel";

type AlertItem={id:string;team:string;doc:string;name:string;source:string;actor:string;number:number;created:number;kind:string;unread:boolean};

export function useAlerts(client?:TeamClient,invitations=0){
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
  const unread=events.filter(e=>e.unread).length+invitations;
  const button=client&&<button className="icon-btn desk-alert" aria-haspopup="dialog" title="알림함"
    aria-label={"알림함 · 미확인 "+unread+"건"} onClick={()=>show(true)}>
    <Icon name="bell" size={20}/>{unread>0&&<b>{unread>99?"99+":unread}</b>}</button>;
  return {open,show,button,events,alertsReady,alertsFailed,refreshAlerts};
}

export function AlertCenter({alerts,client,invitations,openTeam,market}:{
  alerts:ReturnType<typeof useAlerts>;client:TeamClient;invitations:number;market?:()=>void;openTeam:(link?:TeamLink)=>void
}){
  const {events,alertsReady,alertsFailed,refreshAlerts}=alerts;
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
      {market&&<button className="secondary" onClick={()=>{alerts.show(false);market();}}>마켓 알림 · 검수 결과와 업데이트</button>}

      <div className="alert-controls">
        <div role="group" aria-label="알림 필터">
        <button aria-pressed={!onlyUnread} onClick={()=>toggleUnread(false)}>전체</button>
        <button aria-pressed={onlyUnread} onClick={()=>toggleUnread(true)}>읽지 않음</button>
        <select aria-label="알림 정렬" value={alertOrder} onChange={e=>orderAlerts(e.target.value)}>
          <option value="latest">최신순</option><option value="oldest">오래된순</option><option value="name">파일명순</option>
        </select>
        </div>
        <div role="group" aria-label="알림 관리">
        <button onClick={()=>refreshAlerts(n=>n+1)}>새로고침</button>
        <button disabled={blocked||!events.some(e=>e.unread)} onClick={()=>void perform(async()=>{
          try{await request(client,"/notifications/read","POST",{ids:events.filter(e=>e.unread).map(e=>e.id)});}
          finally{refreshAlerts(n=>n+1);}
        })}>모두 읽음</button>
        </div>
      </div>
      {alertsFailed&&<p role="alert">알림을 불러오지 못했습니다. 새로고침해 주세요.</p>}
      {!!invitations&&<button className="hub-line" onClick={()=>openTeam()}><Icon name="people"/>받은 초대 {invitations}건 확인</button>}
      {!alertsReady&&<p role="status">알림을 불러오는 중…</p>}
      {alertsReady&&!alertsFailed&&!events.some(e=>!onlyUnread||e.unread)&&!invitations&&<p>{onlyUnread?"읽지 않은 알림이 없습니다.":"알림이 없습니다."}</p>}
      {!onlyUnread&&events.some(e=>!e.unread)&&<small>읽은 알림을 포함해 최근 알림을 최대 80개까지 표시합니다.</small>}
      {events.filter(e=>!onlyUnread||e.unread)
        .sort((a,b)=>alertOrder==="name"?a.name.localeCompare(b.name,"ko"):alertOrder==="oldest"?a.created-b.created:b.created-a.created)
        .map(e=><button key={e.id} className="hub-line" onClick={()=>void perform(async()=>{
        await request(client,"/notifications/"+e.id,"PUT");
        refreshAlerts(n=>n+1);
        openTeam({team:e.team,doc:e.doc,source:e.source});
      })}>
        <Icon name="file"/><span>{e.unread&&<strong className="hub-state">새 알림</strong>} {e.actor} · {e.kind}
        <small>{e.name}{e.number>0&&" · v"+e.number} · {localTime(e.created*1000)}</small></span><Icon name="right"/></button>)}
      {error&&<p role="alert">{error}</p>}
    </div>
    </div>
  </Modal>;
}
