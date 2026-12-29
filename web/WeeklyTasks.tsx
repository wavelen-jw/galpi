import {useEffect,useRef,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";
import type {PlanLevel} from "./DepartmentPlan";
import {ScheduleSummary,type Schedule} from "./WeeklySchedule";
import {ManagerStatus,preparing,type Automation} from "./ManagerSchedule";
import {destinations} from "./WeeklyHandoff";

export type PlanEntry={level:"mine"|PlanLevel;job?:string;workspace?:string;source?:string;reviewChanges?:boolean;setup?:boolean};
type Role={id:string;title:string;name:string;level:PlanLevel};
type Route=Role&{
  manager:string;deadline:string|null;state:keyof typeof states;submitted?:boolean;review?:boolean;
  job?:string;workspace?:string;source?:string;
};
type Managed={
  job:string;title:string;deadline:string;level?:PlanLevel;automation?:Automation;
  total:number;applied:number;review:number;changed:string[];closed:boolean;plans:number;
};
type Connection=Role&{sender:string;email:string;active:boolean};
type Tasks={schedules:Schedule[];start:string;end:string;outgoing:Route[];managed:Managed[];connections:Connection[]};
type Props={
  client:TeamClient;visit:(id:string)=>void;write?:(entry:PlanEntry)=>void;
  busy:boolean;lock:(pending:boolean)=>void;
};

const states={
  pending:"연결 요청 중",waiting:"요청 대기",ready:"작성 전",draft:"작성 중",submitted:"제출 완료",
  review:"보완 필요",changed:"수정 필요",replaced:"다른 판본 반영 중",closed:"마감"
};
const fromLevel={department:"mine",bureau:"department",agency:"bureau"} as const;

function SendTask({item,write,paired=false}:{item:Route;write:Props["write"];paired?:boolean}){
  const {state,job,source,workspace}=item;
  const entry={level:fromLevel[item.level],job,source,workspace};
  const waiting=state==="waiting"||state==="pending";
  const label=state!=="pending"?states[state]:item.review?"보완 필요":item.submitted?"이번 주 제출 완료":"연결 요청 중";
  return <article className="weekly-task" data-kind="send" data-state={state}>
    <div>
      {paired?<b>{destinations[item.level]}에 제출 · {item.title}</b>:<>
        <small>{destinations[item.level]}에 제출 · {item.name}</small>
        <b>{item.title}</b>
      </>}
      <small>총괄 {item.manager}{item.deadline&&" · "+item.deadline+"까지"}</small>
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
      {write&&!waiting&&state!=="closed"&&(!paired||!!source)&&<button className="secondary" type="button" onClick={()=>write(entry)}>
        {source?state==="review"?"보완하기":"저장본 열기":"계획 작성"}
      </button>}
    </div>
  </article>;
}

function ManageTask({item,visit,write}:{item:Managed;visit:Props["visit"];write:Props["write"]}){
  const {job,level,changed,automation}=item;
  const schedule=automation?.enabled?automation:undefined;
  const unit=level==="department"?"명":"곳";
  const pending=preparing(schedule);
  const revise=!pending&&(!!changed.length||schedule?.state==="proposal");
  return <article className="weekly-task" data-kind="manage">
    <div>
      <small>{level?destinations[level]+" 계획 취합":"주간보고 취합"} · {item.closed?"마감":item.deadline+"까지"}</small>
      <b>{item.title}</b>
      <small>{item.applied}/{item.total}{unit} 반영{!!item.review&&" · 보완 필요 "+item.review+unit}
        {!!item.plans&&" · 계획 "+item.plans+"건 작성"}</small>
      {schedule&&<ManagerStatus item={schedule}/>}
      {!!changed.length&&<div className="weekly-changes">
        <b>자료 변경 · {changed.join(", ")}</b>
        {!pending&&<small>저장한 계획에 바뀐 내용을 반영할지 확인하세요.</small>}
      </div>}
    </div>
    <div className="weekly-task-action">
      {write&&level&&((item.applied>0&&!pending)||schedule?.source)&&<button className="secondary" type="button"
        onClick={()=>write({level,job,reviewChanges:revise,source:revise?undefined:schedule?.source})}>
        {revise?"변경 내용 확인":pending&&schedule?.source?"저장본 열기":schedule?.source?"초안 열기":destinations[level]+" 계획 작성"}
      </button>}
      {write&&<button className="collection-more" type="button" onClick={()=>write({level:schedule?.level??level??"department",job,setup:!schedule})}>
        {schedule?"예약 관리":"자동 작성 예약"}
      </button>}
      <button className="collection-more" type="button" onClick={()=>visit(job)}>제출 현황</button>
    </div>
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

export function WeeklyTasks({client,busy,lock,write,visit}:Props){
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
  const any=tasks&&(tasks.schedules?.length||tasks.outgoing.length||tasks.managed.length||tasks.connections.length);
  // A coordinator often collects and sends the same plan. Keep the downstream
  // deadline next to its inputs and offer only one way to start that draft.
  const grouped=new Map(tasks?.managed.map(item=>[item.job,{item,routes:[] as Route[]}]));
  const other=tasks?.outgoing.filter(route=>{
    const group=route.job&&grouped.get(route.job);
    if(!group||group.item.level!==fromLevel[route.level])return true;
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
      {tasks.schedules?.map(item=><article key={item.workspace} className="weekly-task" data-kind="schedule" data-state={item.state}>
        <div>
          <small>내 계획 자동 작성 · {item.title}</small>
          <ScheduleSummary item={item}/>
        </div>
        {write&&<div className="weekly-task-action">
          {item.source&&<button className="secondary" type="button"
            onClick={()=>write({level:"mine",workspace:item.workspace,source:item.source})}>초안 열기</button>}
          <button className="collection-more" type="button"
            onClick={()=>write({level:"mine",workspace:item.workspace})}>예약 관리</button>
        </div>}
      </article>)}
      {[...grouped.values()].map(({item,routes})=><div className="weekly-assignment" key={item.job}>
        <ManageTask item={item} visit={visit} write={write}/>
        {routes.map(route=>{
          const sameDraft=item.automation?.state==="ready"&&item.automation.source===route.source&&route.state==="draft";
          return <SendTask key={route.id} paired item={route} write={sameDraft?undefined:write}/>;
        })}
      </div>)}
      {other?.map(item=><SendTask key={item.id} item={item} write={write}/>)}
      {!!(tasks.connections.length||tasks.outgoing.length)&&<Connections tasks={tasks} change={change}/>}
    </fieldset>}
  </section>;
}
