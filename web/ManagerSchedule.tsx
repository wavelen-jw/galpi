import {useEffect,useRef,useState} from "react";
import {request} from "./Teams";
import {failure} from "./CollectionMail";
import {days,ScheduleTime} from "./WeeklySchedule";
import {destinations} from "./WeeklyHandoff";
import {PlanQuestions,type Plan,type Controls} from "./WeeklyPlan";
import type {PlanLevel} from "./DepartmentPlan";
import "./weeklyManager.css";

const states={
  off:"예약 안 함",waiting:"초안 예약됨",pending:"새 제출 자료 확인 중",writing:"초안 작성 중",
  ready:"초안 준비됨",reviewing:"변경안 작성 중",proposal:"변경안 준비됨",failed:"자동 작성 실패",
  paused:"자동 작성 일시정지",blocked:"확인 필요",changed:"자료 변경"
};
export type Automation={
  enabled:boolean;expected:string;level:PlanLevel;model:string;
  weekday:number;time:string;early:boolean;updates:boolean;
  state:keyof typeof states;problem:string;source:string;questions?:Plan["questions"];
  totalTasks?:number;merged?:number;check?:number;
};
export function preparing(item?:Automation){
  return !!item?.enabled&&["pending","writing","reviewing"].includes(item.state);
}
export function ManagerStatus({item}:{item:Automation}){
  return <>
    <small className="manager-state" data-state={item.state}>
      {states[item.state]} · 매주 {days[item.weekday]} {item.time} (한국 시간)
    </small>
    {item.state==="ready"&&item.totalTasks!==undefined&&<small>
      주요 업무 {item.totalTasks}건
      {!!item.merged&&" · "+(item.level==="department"?"중복 통합":"공동 업무")+" "+item.merged+"건"}
      {!!item.check&&" · 확인 필요 "+item.check+"건"}
    </small>}
    {item.problem&&<small>{item.problem}</small>}
  </>;
}

type Props=Pick<Controls,"client"|"busy"|"lock">&{
  item:Automation;level:PlanLevel;setLevel:(level:PlanLevel)=>void;job:string;
  model:string;title:string;version:string;files:{name:string;allowed:boolean;reason:string}[];
  editing:boolean;edit:(on:boolean)=>void;notice:string;saved:(message:string)=>void;unavailable:boolean;
};
const success={save:"예약을 저장했습니다.",remove:"예약을 해제했습니다.",retry:"다시 작성을 요청했습니다."};

export function ManagerSchedule({client,busy,lock,item,level,setLevel,job,model,title,version,files,
  editing,edit,notice,saved,unavailable}:Props){
  const [weekday,day]=useState(item.weekday);
  const [time,at]=useState(item.time);
  const [early,advance]=useState(item.early);
  const [updates,track]=useState(item.updates);
  const [consent,agree]=useState("");
  const [error,fail]=useState("");
  const pending=useRef(false);
  const form=useRef<HTMLElement>(null);
  const original=useRef(level);
  const scope=JSON.stringify([item.expected,version,job,level,model,weekday,time,early,updates]);
  useEffect(()=>agree(""),[scope]);
  useEffect(()=>{if(editing)form.current?.scrollIntoView({block:"nearest"});},[editing]);
  const valid=!!model&&!!time&&!unavailable;
  const different=item.enabled&&item.level!==level;
  const count=files.filter(f=>f.allowed).length;
  const changed=item.weekday!==weekday||item.time!==time||item.early!==early||item.updates!==updates;
  const retry=!different&&item.state==="failed"&&<button type="button" className="secondary"
    disabled={unavailable||changed} onClick={()=>void send("retry")}>다시 시도</button>;
  const remove=item.enabled&&<button type="button" className="collection-more" disabled={unavailable}
    onClick={()=>void send("remove")}>예약 해제</button>;
  function toggle(on:boolean){
    if(!on)setLevel(original.current);
    day(item.weekday);at(item.time);advance(item.early);track(item.updates);
    agree("");fail("");edit(on);
  }
  async function send(action:keyof typeof success){
    if(pending.current||busy||unavailable||action==="save"&&(!valid||consent!==scope))return;
    if(action==="remove"&&!confirm("이 주간보고의 자동 작성 예약을 해제할까요? 저장한 계획과 제출본은 그대로 남습니다."))return;
    pending.current=true;lock(true);fail("");
    try{
      await request(client,"/weekly/department/automation","POST",{
        action,job,level:action==="save"?level:item.level,expected:item.expected,
        ...(action==="save"?{model,version,fullText:true,weekday,time,early,updates}:{})
      });
      saved(success[action]);
    }catch(e){fail(failure(e));agree("");}
    finally{pending.current=false;lock(false);}
  }
  return <section ref={form} className="plan-schedule" data-kind="manager" data-level={level} aria-label="취합 초안 예약">
    {notice&&!editing&&!error&&<div role="status">{notice}</div>}
    {editing?<>
      <div className="weekly-line"><b>{title}</b>{remove}</div>
      {item.enabled&&item.problem&&<>
        <ManagerStatus item={item}/>
        {!different&&item.questions&&<PlanQuestions questions={item.questions}/>}
        {retry}
      </>}
      <label className="manager-level">어떤 계획을 만들까요?
        <select aria-label="작성 단위" value={level} onChange={e=>setLevel(e.target.value as PlanLevel)}>
          <option value="department">담당자별 계획 → 과 계획</option>
          <option value="bureau">과별 계획 → 국 계획</option>
          <option value="office">국별 계획 → 실 계획</option>
          <option value="agency">국·실별 계획 → 기관 계획</option>
        </select>
      </label>
      {different&&<small>저장하면 기존 {destinations[item.level]} 계획 예약이 {destinations[level]} 계획 예약으로 바뀝니다.</small>}
      <ScheduleTime weekday={weekday} day={day} time={time} at={at}/>
      <details className="manager-options">
        <summary>{early?"모두 제출하면 미리 작성":"예약 시각부터 작성"} · {updates?"추가·정정 시 변경안 준비":"초안만 작성"}</summary>
        <label><input type="checkbox" checked={early} onChange={e=>advance(e.target.checked)}/>
          모두 제출하면 예약 시각 전에 작성</label>
        <label><input type="checkbox" checked={updates} onChange={e=>track(e.target.checked)}/>
          추가·수정 제출 시 변경안도 자동 준비</label>
      </details>
      <details>
        <summary>대상 {files.length}{level==="department"?"명":"곳"} · 현재 제출본 {count}건 사용</summary>
        <ul>{files.map((file,i)=><li key={i}>{file.name}{file.reason&&" · "+file.reason}</li>)}</ul>
      </details>
      {!model?<small>현재 AI를 사용할 수 없습니다.</small>:<>
        <small>매주 같은 명단의 제출본 본문·표 전문과 계획 기간을 {model}에 보냅니다. 개인정보가 포함될 수 있습니다.</small>
        {updates&&<small>변경안에는 현재 반영본 전체와 정정 전 제출본, AI 초안을 보냅니다. 직접 고친 문장은 모두의 행정AI에서 비교합니다.</small>}
      </>}
      <small>예약 시각이 지나면 받은 자료로 바로 작성합니다.{updates&&" 변경안은 검토 후 저장하세요."}{level!=="agency"&&" 상위 제출은 직접 합니다."}</small>
      <label><input type="checkbox" checked={consent===scope} disabled={!valid}
        onChange={e=>agree(e.target.checked?scope:"")}/>매주 제출 자료의 전문 전송에 동의합니다.</label>
      <div className="weekly-line">
        <button type="button" className="collection-more" onClick={()=>toggle(false)}>취소</button>
        <button type="button" className="primary" disabled={!valid||consent!==scope} onClick={()=>void send("save")}>예약 저장</button>
      </div>
    </>:item.enabled?<>
      <b>{destinations[item.level]} 계획 자동 작성 · {item.model}</b>
      <ManagerStatus item={item}/>
      <small>{item.early?"모두 제출하면 미리 작성":"예약 시각부터 작성"} · {item.updates?"변경안 자동 준비":"초안만 자동 작성"}</small>
      {!different&&item.questions&&<PlanQuestions questions={item.questions}/>}
      <div className="weekly-line">
        <button type="button" className="secondary" onClick={()=>toggle(true)}>예약 변경</button>
        {retry}
        {remove}
      </div>
    </>:<button type="button" className="secondary" onClick={()=>toggle(true)}>자동 작성 예약</button>}
    {error&&<div role="alert">{error}</div>}
  </section>;
}
