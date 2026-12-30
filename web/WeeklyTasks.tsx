import {useEffect,useRef,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";
import {WaitingForChanges} from "./WeeklyPlan";
import type {PlanLevel} from "./DepartmentPlan";
import {ScheduleSummary,type Schedule} from "./WeeklySchedule";
import {ManagerStatus,preparing,type Automation} from "./ManagerSchedule";
import {destinations} from "./WeeklyHandoff";

export type PlanEntry={preferredRoute?:string;level:"mine"|PlanLevel;job?:string;workspace?:string;source?:string;reviewChanges?:boolean;setup?:boolean};
type Role={id:string;title:string;name:string;level:PlanLevel};
type Route=Role&{
  inputLevel?:"personal"|"department"|"bureau"|"office";
  manager:string;deadline:string|null;state:keyof typeof states;submitted?:boolean;review?:boolean;
  job?:string;workspace?:string;source?:string;
};
type Managed={
  job:string;title:string;deadline:string;level?:PlanLevel;automation?:Automation;
  downstream?:string[];total:number;applied:number;review:number;changed:string[];closed:boolean;plans:number;source?:string;
};
type Connection=Role&{sender:string;email:string;active:boolean};
type Saved={workspace:string;title:string;level:PlanEntry["level"];source:string};
type Tasks={saved?:Saved[];schedules:Schedule[];start:string;end:string;outgoing:Route[];managed:Managed[];connections:Connection[]};
type Props={
  activity:(any:boolean)=>void;client:TeamClient;visit:(id:string)=>void;write?:(entry:PlanEntry)=>void;
  busy:boolean;lock:(pending:boolean)=>void;
};

const states={
  pending:"연결 요청 중",waiting:"요청 대기",ready:"작성 전",draft:"작성 중",submitted:"제출 완료",
  review:"보완 필요",changed:"수정 필요",replaced:"다른 버전 반영 중",closed:"마감"
};
function inputLevel(item:Route):PlanEntry["level"]{
  if(item.inputLevel)return item.inputLevel==="personal"?"mine":item.inputLevel;
  return item.level==="department"?"mine":item.level==="bureau"?"department":"bureau";
}

function SendTask({item,write,paired=false}:{item:Route;write:Props["write"];paired?:boolean}){
  const {state,job,source,workspace}=item;
  const entry={level:inputLevel(item),job,source,workspace,preferredRoute:item.id};
  const waiting=state==="waiting"||state==="pending";
  const label=state!=="pending"?states[state]:item.review?"보완 필요":item.submitted?"이번 주 제출 완료":"연결 요청 중";
  return <article className="weekly-task" data-kind="send" data-state={state}>
    <div>
      {paired?<b>{destinations[item.level]}에 제출 · {item.title}</b>:<>
        <small>{destinations[item.level]}에 제출 · {item.name}</small>
        <b>{item.title}</b>
      </>}
      <small>총괄 {item.manager}{item.deadline&&" · "+item.deadline+"까지"}</small>
      {state==="draft"&&<small>아직 제출하지 않았습니다. 저장한 계획을 검토한 뒤 ‘{destinations[item.level]}에 제출’을 누르세요.</small>}
      {state==="pending"&&<>
        {item.review&&<small>기존 작성 링크로 수정 제출하세요.</small>}
        <small>다음 회차 연결 대기 · 총괄자가 허용하면 매주 이 제출처가 표시됩니다.</small>
      </>}
      {state==="waiting"&&<small>이번 주에 연결할 회차가 없습니다. 요청이 있다면 최신 링크를 확인하세요.</small>}
      {state==="replaced"&&<small>수정 제출 전에 총괄자에게 현재 반영본을 확인하세요.</small>}
      {state==="changed"&&<small>바뀐 자료와 저장본을 검토한 뒤 수정 제출하세요.</small>}
    </div>
    <div className="weekly-task-action">
      <strong>{label}</strong>
      {write&&!waiting&&state!=="closed"&&(!paired||!!source)&&<button className={state==="submitted"?"secondary":"primary"} type="button" onClick={()=>write(entry)}>
        {source?state==="review"?"보완하기":"저장본 열기":"계획 작성"}
      </button>}
    </div>
  </article>;
}

function ManageTask({item,visit,write,preferredRoute}:{item:Managed;preferredRoute?:string;visit:Props["visit"];write:Props["write"]}){
  const {job,level,changed,automation}=item;
  const schedule=automation?.enabled?automation:undefined;
  const unit=level==="department"?"명":level?"곳":"건";
  const source=schedule?.source||item.source;
  const [choosing,choose]=useState(false);
  const pending=preparing(schedule);
  const revise=!pending&&(!!changed.length||schedule?.state==="proposal");
  return <article className="weekly-task" data-kind="manage">
    <div>
      <small>{level?destinations[level]+" 계획 취합":"주간보고 취합"} · {item.closed?"마감":item.deadline+"까지"}</small>
      <b>{item.title}</b>
      <small>{item.applied}/{item.total}{unit} 반영{!!item.review&&" · 보완 필요 "+item.review+unit}
        {!!item.plans&&" · 계획 "+item.plans+"건 작성"}</small>
      <WaitingForChanges names={item.downstream}/>
      {schedule&&<ManagerStatus item={schedule}/>}
      {!item.closed&&!item.applied&&!item.review&&<small>제출 현황에서 작성 링크를 복사해 한 명씩 전달하세요.</small>}
      {!!changed.length&&<div className="weekly-changes">
        <b>자료 변경 · {changed.join(", ")}</b>
        {!pending&&<small>저장한 계획에 바뀐 내용을 반영할지 확인하세요.</small>}
      </div>}
    </div>
    <div className="weekly-task-action">
      {write&&level&&((item.applied>0&&!pending)||source)&&<button className="primary" type="button"
        onClick={()=>write({level,job,preferredRoute,reviewChanges:revise,source:revise?undefined:source})}>
        {revise?"변경 내용 확인":source?schedule?.state==="ready"?"초안 열기":"저장본 열기":destinations[level]+" 계획 작성"}
      </button>}
      {write&&!level&&item.applied>0&&<button className="primary" type="button" aria-expanded={choosing}
        onClick={()=>choose(!choosing)}>받은 계획으로 작성</button>}
      <button className={item.applied||source?"collection-more":"primary"} type="button" onClick={()=>visit(job)}>제출 현황</button>
      {write&&(!item.closed||schedule)&&<button className="collection-more" type="button"
        onClick={()=>write({level:schedule?.level??level??"department",job,setup:true})}>
        {schedule?"예약 관리":"자동 작성 예약"}
      </button>}
    </div>
    {choosing&&!level&&write&&<div className="weekly-task-action weekly-choose">
      {(Object.keys(destinations) as PlanLevel[]).map(unit=><button type="button" key={unit}
        className="secondary" onClick={()=>write({job,level:unit})}>{destinations[unit]} 계획 작성</button>)}
    </div>}
  </article>;
}

function Connections({tasks,change}:{tasks:Tasks;change:(item:Role,accept:boolean,manager:boolean)=>void}){
  const pending=tasks.connections.filter(item=>!item.active).length;
  const [expanded,expand]=useState(pending>0);
  return <details className="weekly-connections" open={expanded} onToggle={e=>expand(e.currentTarget.open)}>
    <summary>연결 관리{pending>0&&" · 확인할 요청 "+pending+"건"}</summary>
    {!!tasks.connections.length&&<>
      <b>내가 받는 계획</b>
      <small>이름과 이메일로 담당자를 확인하세요. 연결을 허용하면 매주 이 대상에 직접 제출할 수 있습니다.</small>
      {tasks.connections.map(item=><div key={item.id} className="weekly-connection" data-kind="manage">
        <div>
          <b>{item.title} · {item.name}</b>
          <small>{item.sender} · {item.email}</small>
        </div>
        <div className="weekly-task-action">
          {item.active?<strong>연결됨</strong>:
            <button type="button" className="secondary" onClick={()=>change(item,true,true)}>연결 허용</button>}
          <button type="button" className="collection-more" onClick={()=>change(item,false,true)}>연결 해제</button>
        </div>
      </div>)}
    </>}
    {!!tasks.outgoing.length&&<>
      <b>내가 제출하는 곳</b>
      {tasks.outgoing.map(item=><div key={item.id} className="weekly-connection" data-kind="send">
        <div>
          <b>{item.title} · {item.name}</b>
          <small>총괄 {item.manager} · {item.state==="pending"?"연결 요청 중":"연결됨"}</small>
        </div>
        <button type="button" className="collection-more" onClick={()=>change(item,false,false)}>연결 해제</button>
      </div>)}
    </>}
  </details>;
}

export function WeeklyTasks({client,busy,lock,write,visit,activity}:Props){
  const [tasks,show]=useState<Tasks>();
  const [error,fail]=useState("");
  const [notice,say]=useState("");
  const [revision,reload]=useState(0);
  const pending=useRef(false);
  useEffect(()=>{
    let active=true,loading=false;
    async function load(){
      if(loading||pending.current||document.hidden)return;
      loading=true;
      try{
        const data:Tasks=await request(client,"/weekly/tasks");
        if(active&&!pending.current){show(data);fail("");}
      }catch{
        if(active&&!pending.current)fail("이번 주 할 일을 확인하지 못했습니다.");
      }finally{loading=false;}
    }
    void load();
    const timer=window.setInterval(load,15000);
    document.addEventListener("visibilitychange",load);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",load);};
  },[client,revision]);

  async function change(item:Role,accept:boolean,manager:boolean){
    if(pending.current||busy)return;
    if(!accept&&!confirm(item.title+" · "+item.name+"의 반복 제출 연결을 해제할까요? 이 계정의 반복 제출 권한만 사라지고 이전 제출본과 기존 작성 링크는 유지됩니다."+
      (manager?" 기존 링크도 차단하려면 제출 현황의 상세에서 링크를 재발급하거나 사용 중지하세요.":"")))return;
    pending.current=true;lock(true);say("");
    try{
      await request(client,"/weekly/routes/"+item.id,"POST",{action:accept?"accept":"remove"});
      say(item.name+(accept?" · 연결을 허용했습니다.":" · 연결을 해제했습니다."));
    }catch{
      say("연결이 변경됐거나 처리 결과를 확인하지 못했습니다. 최신 연결 상태를 확인하세요.");
    }finally{
      pending.current=false;lock(false);reload(n=>n+1);
    }
  }
  const any=tasks&&(tasks.saved?.length||tasks.schedules?.length||tasks.outgoing.length||tasks.managed.length||tasks.connections.length);
  useEffect(()=>{
    if(tasks||error)activity(!!any);
  },[tasks,error,activity,any]);
  // A coordinator often collects and sends the same plan. Keep the downstream
  // deadline next to its inputs and offer only one way to start that draft.
  const grouped=new Map(tasks?.managed.map(item=>[item.job,{item,routes:[] as Route[]}]));
  const personal=new Map(tasks?.schedules?.map(item=>[item.workspace,{item,routes:[] as Route[]}]));
  const other=tasks?.outgoing.filter(route=>{
    const mine=route.level==="department"&&route.workspace&&personal.get(route.workspace);
    if(mine&&mine.item.source===route.source){
      mine.routes.push(route);
      return false;
    }
    const group=route.job&&grouped.get(route.job);
    if(!group||group.item.level!==inputLevel(route))return true;
    group.routes.push(route);
    return false;
  });
  if(!any&&!error&&!notice)return null;
  return <section className="weekly-tasks" aria-label="이번 주 할 일">
    <div className="weekly-line">
      <h4>이번 주 할 일</h4>
      <button type="button" className="collection-more" disabled={busy} onClick={()=>reload(n=>n+1)}>
        <Icon name="refresh" size={14}/>할 일 새로고침
      </button>
    </div>
    {error&&<div role="alert">{error}</div>}
    {notice&&<div role="status">{notice}</div>}
    {tasks&&!!any&&<fieldset disabled={busy||!!error}>
      <small>계획 기간 {tasks.start} ~ {tasks.end}</small>
      {[...personal.values()].map(({item,routes})=><div className="weekly-assignment" key={item.workspace}>
        <article className="weekly-task" data-kind="schedule" data-state={item.state}>
        <div>
          <small>내 계획 자동 작성 · {item.title}</small>
          <ScheduleSummary item={item}/>
        </div>
        {write&&<div className="weekly-task-action">
          {item.source&&<button className="primary" type="button"
            onClick={()=>write({level:"mine",workspace:item.workspace,source:item.source,preferredRoute:routes.length===1?routes[0].id:undefined})}>
            {routes.some(r=>r.state==="review")?"보완하기":routes.length&&routes.every(r=>r.state==="submitted")?"저장본 열기":"초안 열기"}
          </button>}
          <button className="collection-more" type="button"
            onClick={()=>write({level:"mine",workspace:item.workspace,setup:true})}>예약 관리</button>
        </div>}
        </article>
        {routes.map(route=><SendTask key={route.id} paired={!!item.source} item={route} write={item.source?undefined:write}/>)}
      </div>)}
      {[...grouped.values()].map(({item,routes})=><div className="weekly-assignment" key={item.job}>
        <ManageTask item={item} visit={visit} write={write} preferredRoute={routes.length===1?routes[0].id:undefined}/>
        {routes.map(route=>{
          const sameDraft=(item.automation?.source||item.source)===route.source&&!!route.source;
          return <SendTask key={route.id} paired item={route} write={sameDraft?undefined:write}/>;
        })}
      </div>)}
      {other?.map(item=><SendTask key={item.id} item={item} write={write}/>)}
      {write&&tasks.saved?.map(({source,workspace,level,title})=>
        <article key={source} className="weekly-task" data-kind="saved">
          <div><small>{title}</small><b>{level==="mine"?"내":destinations[level]} 주간계획</b></div>
          <div className="weekly-task-action">
            <button className="primary" type="button" onClick={()=>write({source,workspace,level})}>저장본 열기</button>
          </div>
        </article>)}
      {!!(tasks.connections.length||tasks.outgoing.length)&&<Connections tasks={tasks} change={change}/>}
    </fieldset>}
  </section>;
}
