import {useEffect,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";
import {WeeklyTasks,type PlanEntry} from "./WeeklyTasks";
import {WeeklyPlan,type PlanActions} from "./WeeklyPlan";
import {DepartmentPlan,DepartmentStart} from "./DepartmentPlan";
import {dayOff} from "./collectionDates";
import {failure} from "./CollectionMail";
import "./weeklyReports.css";

type Job={id:string;title:string;deadline:string;total:number;applied:number;closed?:number};
type Round={job:string|null;week:string;deadline:string;time:string;ready:boolean;state:"created"|"missed"|"skipped"};
type Schedule={
  id:string;title:string;version:number;base:string;paused:boolean;problem:string;rounds:Round[];
  next:string;deadline:string;time:string;once:boolean;weekday:number;clock:string;
};
type Overview={today:string;series:Schedule[]};
type Props={
  planActions?:PlanActions;refresh:()=>void;
  client:TeamClient;jobs?:Job[];busy:boolean;lock:(pending:boolean)=>void;home:()=>void;
  visit:(id:string)=>void;create:(today:string,reuse:boolean)=>void;
};
type Mutation=(path:string,body:object)=>Promise<void>;

const shift=(value:string,n:number)=>new Date(Date.parse(value)+n*86400000).toISOString().slice(0,10);
const offset=(value:string)=>(new Date(value).getUTCDay()+6)%7;
const monday=(value:string)=>shift(value,-offset(value));
const days="월화수목금토일";
export const firstThursday=(today:string)=>shift(today,(10-offset(today))%7);

// Prefer bringing the deadline forward so the meeting can stay on schedule.
function alternateDay(due:string,today:string){
  const week=monday(due);
  for(const direction of [-1,1]){
    for(let i=1;i<=6;i++){
      const candidate=shift(due,i*direction);
      if(candidate<today||monday(candidate)!==week)break;
      if(!dayOff(candidate))return candidate;
    }
  }
}

export function WeeklyTime({deadline,time,edit}:{deadline:string;time:string;edit:(t:string)=>void}){
  if(!deadline)return null;
  const week=monday(deadline);
  return <div className="weekly-time">
    <label>제출 시각<input type="time" required value={time} onChange={e=>edit(e.target.value)}/></label>
    <div><b>매주 {days[offset(deadline)]}요일 {time}까지</b>
      <small>첫 보고 주 {week} ~ {shift(week,6).slice(5)} · 다음 준비 {shift(week,7)}(월)</small>
      <small>원본 서식과 명단으로 매주 새 링크를 만듭니다. 메일은 직접 발송하며 AI 자동 작성은 별도로 예약할 수 있습니다.</small>
    </div>
  </div>;
}

function ScheduleCard({item,save,jobs,visit,today}:{
  item:Schedule;save:Mutation;jobs:Job[];visit:Props["visit"];today:string;
}){
  const [editing,edit]=useState(false);
  const [date,setDate]=useState(item.deadline);
  const [time,setTime]=useState(item.time);
  const [base,setBase]=useState(item.base);
  const [permanent,setPermanent]=useState(false);
  const [all,expand]=useState(false);
  const holiday=dayOff(item.deadline);
  const suggestion=holiday&&alternateDay(item.deadline,today);
  const apply=(action:string)=>save("/"+item.id,{action,version:item.version,
    ...(["once","schedule"].includes(action)?{time,deadline:date,base:permanent?base:undefined}:{})});
  const thisWeek=monday(today);
  const selected=jobs.find(job=>job.id===base);
  const rows=all?item.rounds:item.rounds.slice(0,4);
  return <article className="weekly-series">
    <div className="weekly-line">
      <strong>{item.title}</strong>
      {item.paused?<button type="button" className="secondary" onClick={()=>void apply("resume")}>반복 재개</button>:
        <button type="button" className="collection-more" onClick={()=>{
          if(confirm("새 회차 준비를 중지할까요? 이미 만든 회차와 작성 링크는 유지됩니다."))void apply("pause");
        }}>반복 중지</button>}
    </div>
    {item.paused?<small>반복 중지 중 · 재개하면 다음 주부터 준비합니다.</small>:
    <>
      <small>매주 월요일 준비 · {days[item.weekday]}요일 {item.clock} 제출</small>
      <div className="weekly-next">
        <div className="weekly-line"><span>다음 제출 {item.deadline} {item.time}{item.once?" · 이번만":""}<small>{item.next} 월요일에 새 회차 준비</small></span>
          <button type="button" className="collection-more" aria-expanded={editing} onClick={()=>edit(!editing)}>
            {editing?"조정 닫기":"다음 회차 조정"}</button></div>
        {holiday&&<small role="status">{holiday}입니다. 제출일을 조정하거나 한 주 건너뛸 수 있습니다.</small>}
        {suggestion&&!editing&&<button type="button" className="collection-more" onClick={()=>{
          setDate(suggestion);setTime(item.time);setPermanent(false);edit(true);
        }}>{suggestion}({days[offset(suggestion)]})로 조정 검토</button>}
        {item.problem&&<small role="alert">{item.problem}</small>}
        {editing&&<div className="weekly-adjust">
          <label>적용 범위<select aria-label="적용 범위" value={permanent?"schedule":"once"} onChange={e=>setPermanent(e.target.value==="schedule")}>
            <option value="once">다음 한 주만</option><option value="schedule">다음 주부터 계속</option></select></label>
          <div className="weekly-pair">
            <label>{permanent?"다음 제출일":"이번만 제출일"}<input type="date" min={item.next} max={shift(item.next,6)}
              value={date} onChange={e=>setDate(e.target.value)}/></label>
            <label>{permanent?"매주 제출 시각":"이번만 제출 시각"}<input type="time" value={time} onChange={e=>setTime(e.target.value)}/></label>
          </div>
          {date!==item.deadline&&dayOff(date)&&<small>{dayOff(date)}입니다. 제출일을 확인하세요.</small>}
          {permanent&&<label>원본 서식과 명단을 가져올 취합<select aria-label="원본 서식과 명단을 가져올 취합" value={base} onChange={e=>setBase(e.target.value)}>
            {jobs.map(job=><option key={job.id} value={job.id}>{job.title} · {job.deadline} · {job.total}곳</option>)}
          </select><small>{selected?.total}곳 · 새 회차에만 적용하며 이전 제출본은 가져오지 않습니다.</small></label>}
          <div className="weekly-line">
            <button className="collection-more" type="button" onClick={()=>{
              if(confirm(item.next+" 시작 주를 건너뛸까요? 다음 회차는 "+shift(item.next,7)+"에 준비합니다."))void apply("skip");
            }}>한 주 건너뛰기</button>
            <button type="button" className="primary" disabled={!time||!date||date<today||date<item.next||date>shift(item.next,6)}
              onClick={()=>void apply(permanent?"schedule":"once")}>{permanent?"매주 적용":"이번만 적용"}</button>
          </div>
        </div>}
      </div>
    </>}
    {rows.map(r=>{
      const job=jobs.find(j=>j.id===r.job);
      const period=r.week===thisWeek?"이번 주":r.week===shift(thisWeek,-7)?"지난주":r.week>thisWeek?"예정":"이전";
      return job?<button type="button" key={r.week} className="collection-job" aria-label={r.week+" 회차 열기"} onClick={()=>visit(job.id)}>
        <span><b>{period} · {r.week} ~ {shift(r.week,6).slice(5)}</b>
          <small>{job.closed?"마감":r.deadline+" "+r.time+"까지"}{!r.ready&&" · 작성 링크 준비 중"}</small></span>
        <b>{job.applied}/{job.total}곳 반영</b><Icon name="right" size={16}/>
      </button>:<small className="weekly-gap" key={r.week}>{r.week} 주 · {r.state==="skipped"?"건너뜀":r.state==="missed"?"기한 경과로 미생성":"회차 불러오는 중"}</small>;
    })}
    {item.rounds.length>4&&<button className="collection-more" onClick={()=>expand(!all)}>{all?"접기":"이전 회차 모두 보기"}</button>}
  </article>;
}

export function WeeklyReports({client,jobs,busy,lock,home,visit,create,planActions,refresh}:Props){
  const [writing,write]=useState<PlanEntry>();
  const [overview,update]=useState<Overview>();
  const [retry,reload]=useState(0);
  const [error,fail]=useState("");
  const [connecting,connect]=useState(false);
  const [job,pick]=useState("");
  const [clock,setTime]=useState("16:00");
  useEffect(()=>{
    let active=true;
    let loading=false;
    async function refresh(){
      if(loading||document.hidden)return;
      loading=true;
      try{
        const next=await request(client,"/weekly");
        if(active)update(next);
      }catch(e){if(active)fail(failure(e));}
      finally{loading=false;}
    }
    void refresh();
    const timer=setInterval(refresh,15000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh);};
  },[client,retry]);
  async function save(path:string,body:object){
    lock(true);fail("");
    try{
      await request(client,"/weekly"+path,"POST",body);
      if(!path){pick("");connect(false);}
    }catch(e){fail(failure(e));}
    finally{reload(n=>n+1);lock(false);}
  }
  const linked=new Set(overview?.series.flatMap(s=>s.rounds.map(r=>r.job)));
  const eligible=jobs?.filter(j=>overview&&!j.closed&&!linked.has(j.id)&&j.deadline>=monday(overview.today));
  const selected=eligible?.find(j=>j.id===job);
  if(writing&&planActions){
    const controls={client,actions:planActions,home:()=>write(undefined),busy,lock,refresh};
    const {level,workspace,job,source}=writing;
    return level==="mine"?<WeeklyPlan {...controls} initialSpace={workspace} initialPlan={source}/>:
      <DepartmentPlan {...controls} level={level} job={job} initialSpace={workspace} initialPlan={source} reviewChanges={writing.reviewChanges} setup={writing.setup} fromHome/>;
  }
  return <div className="panel-body weekly-reports">
    <button type="button" className="collection-back" disabled={busy} onClick={home}><Icon name="right" size={16}/>자료 취합 목록</button>
    <h3>주간업무보고</h3>
    <WeeklyTasks client={client} busy={busy} lock={lock} visit={visit} write={planActions?write:undefined}/>
    {planActions&&<button type="button" className="weekly-plan-start" aria-label="다음 주 계획 작성" disabled={busy} onClick={()=>write({level:"mine"})}>
      <Icon name="memoEdit" size={22}/>
      <span>다음 주 계획 작성<small>지난주 계획과 내 업무자료로 지금 작성하거나 매주 초안을 예약합니다.</small></span>
      <Icon name="right" size={18}/>
    </button>}
    {planActions&&<DepartmentStart busy={busy} open={level=>write({level})}/>}
    <h4>부서별 주간보고 취합</h4>
    {error&&<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");reload(n=>n+1);}}>새로고침</button></div>}
    {(!overview||!jobs)&&!error&&<p>회차를 확인하고 있습니다…</p>}
    {overview&&jobs&&<fieldset disabled={busy}>
      {overview.series.map(s=><ScheduleCard key={s.id+"-"+s.version} item={s} jobs={jobs} today={overview.today} visit={visit} save={save}/>)}
      {overview.series.length?<h4>다른 주간보고 시작</h4>:<p>매주 월요일, 같은 한글 서식과 부서 명단으로 새 취합을 준비합니다. 요청 메일은 직접 확인한 뒤 발송하세요.</p>}
      <div className="collection-starts">
        <button type="button" onClick={()=>create(overview.today,false)}><Icon name="file" size={21}/>새 한글 서식으로 요청하기</button>
        {jobs.length>0&&<button type="button" onClick={()=>create(overview.today,true)}><Icon name="copy" size={21}/>이전 취합의 명단·서식 사용</button>}
      </div>
      {!!eligible?.length&&<button className="collection-more" onClick={()=>connect(!connecting)} aria-expanded={connecting}>이미 시작한 취합을 첫 회차로 연결</button>}
      {connecting&&<div className="weekly-adjust">
        <label>기존 취합<select aria-label="기존 취합" value={job} onChange={e=>pick(e.target.value)}><option value="">이번 주 이후의 진행 중인 취합 선택</option>
          {eligible?.map(j=><option key={j.id} value={j.id}>{j.title} · {j.deadline} · {j.total}곳</option>)}</select></label>
        {selected&&<>
          <WeeklyTime deadline={selected.deadline} time={clock} edit={setTime}/>
          <small>현재 링크와 회신은 유지됩니다. 첫 회차에도 위 시각을 표시하며 기존 수신처에 다시 보내지 않습니다.</small>
          <button type="button" className="primary" disabled={!clock} onClick={()=>void save("",{job,time:clock})}>정기 보고로 연결</button>
        </>}
      </div>}
    </fieldset>}
  </div>;
}
