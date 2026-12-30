import {useEffect,useRef,useState} from "react";
import {request} from "./Teams";
import {failure} from "./CollectionMail";
import type {Controls,Space} from "./WeeklyPlan";

export type Schedule={
  workspace:string;title:string;version:string;weekday:number;time:string;next:string;model:string;
  paused:boolean;state:"waiting"|"running"|"ready"|"existing"|"skipped"|"failed";message:string;
  source?:string;sources:string[];previous:string;usePrevious:boolean;discover?:boolean;
  update?:{state:"working"|"ready"|"failed"|"blocked";message:string;changes:number};
};
export const days=["월요일","화요일","수요일","목요일","금요일","토요일","일요일"];
const states={waiting:"예약 대기",running:"초안 작성 중",ready:"초안 준비됨",existing:"저장본 있음",skipped:"건너뜀",failed:"작성 실패"};
const success={
  save:"예약을 저장했습니다.",pause:"예약을 일시정지했습니다.",skip:"다음 한 번은 건너뜁니다.",
  remove:"예약을 해제했습니다.",retry:"다시 작성을 요청했습니다.",retryUpdate:"변경안 작성을 다시 요청했습니다."
};

export function ScheduleTime({weekday,day,time,at}:{
  weekday:number;day:(n:number)=>void;time:string;at:(value:string)=>void;
}){
  return <div className="weekly-line">
    <label>예약 요일
      <select aria-label="예약 요일" value={weekday} onChange={e=>day(Number(e.target.value))}>
        {days.map((name,i)=><option key={name} value={i}>{name}</option>)}
      </select>
    </label>
    <label>예약 시각 (한국 시간)
      <input aria-label="예약 시각" type="time" value={time} onChange={e=>at(e.target.value)}/>
    </label>
  </div>;
}

export function ScheduleSummary({item}:{item:Schedule}){
  const update=!item.paused&&item.update;
  return <>
    <b>{item.paused?"예약 일시정지":states[item.state]} · 매주 {days[item.weekday]} {item.time} (한국 시간)</b>
    {item.message&&<small>{item.message}</small>}
    {update&&<b className="plan-update-status" data-state={update.state}>
      {update.message||(update.state==="working"?"업무자료 변경 · 변경안 작성 중":update.state==="failed"?
        "변경안을 준비하지 못했습니다. 예약 관리에서 다시 시도하세요.":
        update.changes?"변경안 "+update.changes+"건 · 초안에서 확인하세요.":"자료 변경 · 초안에서 확인하세요.")}
    </b>}
    {!item.paused&&item.next&&<small>다음 예약일 {item.next}</small>}
  </>;
}

// The owner can still cancel an existing schedule after losing access to its files.
export function UnavailableSchedule({client,workspace,busy,lock}:Pick<Controls,"client"|"busy"|"lock">&{workspace:string}){
  const [schedule,show]=useState<Schedule>();
  const [notice,say]=useState("");
  const [error,fail]=useState("");
  const pending=useRef(false);
  useEffect(()=>{
    let active=true;
    request(client,"/weekly/tasks").then(({schedules}:{schedules:Schedule[]})=>{
      if(!active)return;
      const item=schedules.find(s=>s.workspace===workspace);
      if(item)show(item);
      else say("이 업무공간에는 남아 있는 예약이 없습니다.");
    }).catch(e=>{if(active)fail(failure(e));});
    return ()=>{active=false;};
  },[client,workspace]);
  async function remove(){
    if(!schedule||schedule.workspace!==workspace||pending.current||busy||
      !confirm("‘"+schedule.title+"’의 매주 초안 예약을 해제할까요? 저장한 계획은 그대로 남습니다."))return;
    pending.current=true;lock(true);fail("");
    try{
      await request(client,"/weekly/plan/schedule","POST",{action:"remove",workspace,expected:schedule.version});
      show(undefined);say(success.remove);
    }catch(e){fail(failure(e));}
    finally{pending.current=false;lock(false);}
  }
  if(error)return <small role="alert">{error} 새로고침 후 예약 상태를 확인하세요.</small>;
  if(!schedule)return <small role="status">{notice||"이 업무공간의 예약을 확인하고 있습니다…"}</small>;
  return <>
    <small>{schedule.title} · 매주 {days[schedule.weekday]} {schedule.time} (한국 시간)</small>
    <button type="button" className="collection-more" disabled={busy} onClick={()=>void remove()}>예약 해제</button>
  </>;
}

type Props=Pick<Controls,"client"|"busy"|"lock">&{
  space:Space;model:string;sources:string[];previous:string;
  editing:boolean;edit:(on:boolean)=>void;notice:string;saved:(message:string)=>void;
};

export function WeeklySchedule({client,busy,lock,space,model,sources,previous,editing,edit,notice,saved}:Props){
  const {schedule:item,files}=space;
  const [weekday,day]=useState(item?.weekday??3);
  const [time,at]=useState(item?.time??"07:00");
  const [reuse,roll]=useState(item?.usePrevious??false);
  const [discover,include]=useState(item?.discover??false);
  const [consent,agree]=useState("");
  const [error,fail]=useState("");
  const pending=useRef(false);
  const form=useRef<HTMLElement>(null);
  useEffect(()=>{if(editing)form.current?.scrollIntoView({block:"nearest"});},[editing]);
  const usePrevious=!!previous||reuse;
  const scope=JSON.stringify([model,space.version,sources,previous,usePrevious,weekday,time,discover]);
  useEffect(()=>agree(""),[scope]);
  const valid=!!model&&!!time&&(discover||!!sources.length);
  function toggle(on:boolean){
    day(item?.weekday??3);at(item?.time??"07:00");roll(item?.usePrevious??false);
    include(item?.discover??false);agree("");fail("");edit(on);
  }
  async function send(action:keyof typeof success){
    if(pending.current||busy||action==="save"&&(!valid||consent!==scope))return;
    if(action==="remove"&&!confirm("매주 초안 예약을 해제할까요? 저장한 계획은 그대로 남습니다."))return;
    pending.current=true;lock(true);fail("");
    try{
      await request(client,"/weekly/plan/schedule","POST",{
        action,workspace:space.id,expected:item?.version??"",
        ...(action==="skip"?{expectedNext:item?.next}:{}),
        ...(action==="save"?{model,fullText:true,version:space.version,weekday,time,sources,previous,usePrevious,discover}:{})
      });
      saved(success[action]);
    }catch(e){fail(failure(e));agree("");}
    finally{pending.current=false;lock(false);}
  }
  return <section ref={form} className="plan-schedule" aria-label="주간 초안 예약">
    {notice&&!editing&&!error&&<div role="status">{notice}</div>}
    {editing?<>
      <b>매주 초안을 언제 준비할까요?</b>
      <ScheduleTime weekday={weekday} day={day} time={time} at={at}/>
      <label><input type="checkbox" checked={discover} onChange={e=>include(e.target.checked)}/>
        새로 추가한 업무자료 자동 포함</label>
      {discover?<small>‘{space.title}’에 새로 올린 AI 사용 가능 자료도 보냅니다. 지금 제외한 자료와 이전 주간계획은 자동 추가하지 않습니다.</small>:
        <small>지금 선택한 참고 자료의 최신 저장본만 보냅니다.</small>}
      {sources.length?<details>
        <summary>{model||"AI"}에 보낼 자료 {sources.length}개 확인</summary>
        <ul>{files.filter(f=>sources.includes(f.id)).map(f=>
          <li key={f.id}>{f.id===previous&&"지난주 계획 · "}{f.name} (현재 v{f.version})</li>)}</ul>
      </details>:model&&<b>{model}에 보낼 자료 · 현재 0개</b>}
      {!model&&<small>현재 AI를 사용할 수 없습니다.</small>}
      {!sources.length&&!discover&&<small>파일을 선택하거나 새 자료 자동 포함을 켜세요.</small>}
      {previous?<small>처음에는 선택한 지난주 계획을, 이후에는 직전 주에 저장한 내 계획이 있으면 최신본을 함께 보냅니다.</small>:
        <label><input type="checkbox" checked={reuse} onChange={e=>roll(e.target.checked)}/>
          다음 회차부터 지난주 계획이 있으면 내 최신 저장본 함께 보내기</label>}
      <small>예약 시각에 본문·표 전문과 날짜, 계획 기간을 보냅니다. 개인정보가 있는지 확인하세요. 제출은 직접 합니다.</small>
      {discover&&<small>다음 주가 시작되기 전에 자료가 바뀌면 자료 전문과 AI 초안을 보내 변경안을 준비합니다. 직접 고친 문장은 모두의 행정AI 안에서만 비교합니다.</small>}
      <label className="personal-agree"><input type="checkbox" checked={consent===scope} disabled={!valid}
        onChange={e=>agree(e.target.checked?scope:"")}/>
        {discover?"새 자료를 포함한 전문 전송과 변경안 작성에 동의합니다.":"매주 선택한 자료의 전문 전송에 동의합니다."}</label>
      <div className="weekly-line">
        <button type="button" className="collection-more" onClick={()=>toggle(false)}>취소</button>
        <button type="button" className="primary" disabled={!valid||consent!==scope} onClick={()=>void send("save")}>예약 저장</button>
      </div>
    </>:item?<>
      <ScheduleSummary item={item}/>
      <small>{item.model} · 참고 자료 {item.sources.length}개{item.usePrevious&&" · 지난주 계획 포함"}{item.discover&&" · 새 자료 자동 포함"} · 자동 제출 안 함</small>
      <div className="weekly-line">
        <button type="button" className="secondary" onClick={()=>toggle(true)}>{item.paused?"예약 재개":"예약 변경"}</button>
        {!item.paused&&<>
          {item.state==="failed"&&<button type="button" className="secondary" onClick={()=>void send("retry")}>지금 다시 작성</button>}
          {item.update?.state==="failed"&&<button type="button" className="secondary" onClick={()=>void send("retryUpdate")}>변경안 다시 준비</button>}
          <button type="button" className="collection-more" onClick={()=>void send("skip")}>다음 한 번 건너뛰기</button>
          <button type="button" className="collection-more" onClick={()=>void send("pause")}>예약 일시정지</button>
        </>}
        <button type="button" className="collection-more" onClick={()=>void send("remove")}>예약 해제</button>
      </div>
    </>:<button type="button" className="secondary" onClick={()=>toggle(true)}>매주 초안 예약</button>}
    {error&&<div role="alert">{error}</div>}
  </section>;
}
