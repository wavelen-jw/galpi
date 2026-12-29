import {useEffect,useRef,useState} from "react";
import {request} from "./Teams";
import {failure} from "./CollectionMail";
import type {Controls,Space} from "./WeeklyPlan";

export type Schedule={
  workspace:string;title:string;version:string;weekday:number;time:string;next:string;model:string;
  paused:boolean;state:"waiting"|"running"|"ready"|"existing"|"skipped"|"failed";message:string;
  source?:string;sources:string[];previous:string;usePrevious:boolean;
};
const days=["월요일","화요일","수요일","목요일","금요일","토요일","일요일"];
const states={waiting:"예약 대기",running:"초안 작성 중",ready:"초안 준비됨",existing:"저장본 있음",skipped:"건너뜀",failed:"작성 실패"};
const success={
  save:"예약을 저장했습니다.",pause:"예약을 일시정지했습니다.",skip:"다음 한 번은 건너뜁니다.",
  remove:"예약을 해제했습니다.",retry:"다시 작성을 요청했습니다."
};

export function ScheduleSummary({item}:{item:Schedule}){
  return <>
    <b>{item.paused?"예약 일시정지":states[item.state]} · 매주 {days[item.weekday]} {item.time} (한국 시간)</b>
    {item.message&&<small>{item.message}</small>}
    {!item.paused&&item.next&&<small>다음 예약일 {item.next}</small>}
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
  const [consent,agree]=useState("");
  const [error,fail]=useState("");
  const pending=useRef(false);
  const form=useRef<HTMLElement>(null);
  useEffect(()=>{if(editing)form.current?.scrollIntoView({block:"nearest"});},[editing]);
  const usePrevious=!!previous||reuse;
  const scope=JSON.stringify([model,space.version,sources,previous,usePrevious,weekday,time]);
  useEffect(()=>agree(""),[scope]);
  const valid=!!model&&!!time&&!!sources.length;
  function toggle(on:boolean){
    day(item?.weekday??3);at(item?.time??"07:00");roll(item?.usePrevious??false);
    agree("");fail("");edit(on);
  }
  async function send(action:keyof typeof success){
    if(pending.current||busy||action==="save"&&(!valid||consent!==scope))return;
    if(action==="remove"&&!confirm("매주 초안 예약을 해제할까요? 저장한 계획은 그대로 남습니다."))return;
    pending.current=true;lock(true);fail("");
    try{
      await request(client,"/weekly/plan/schedule","POST",{
        action,workspace:space.id,expected:item?.version??"",
        ...(action==="skip"?{expectedNext:item?.next}:{}),
        ...(action==="save"?{model,fullText:true,version:space.version,weekday,time,sources,previous,usePrevious}:{})
      });
      saved(success[action]);
    }catch(e){fail(failure(e));agree("");}
    finally{pending.current=false;lock(false);}
  }
  return <section ref={form} className="plan-schedule" aria-label="주간 초안 예약">
    {notice&&!editing&&!error&&<div role="status">{notice}</div>}
    {editing?<>
      <b>다음 주 계획을 매주 자동으로 작성합니다</b>
      <div className="weekly-line">
        <label>예약 요일
          <select aria-label="예약 요일" value={weekday} onChange={e=>day(Number(e.target.value))}>
            {days.map((name,i)=><option key={name} value={i}>{name}</option>)}
          </select>
        </label>
        <label>예약 시각 (한국 시간)
          <input aria-label="예약 시각" type="time" value={time} onChange={e=>at(e.target.value)}/>
        </label>
      </div>
      <b>{model||"현재 AI를 사용할 수 없습니다."}{model&&"에 매주 보낼 자료"}</b>
      {!!sources.length&&<ul>{files.filter(f=>sources.includes(f.id)).map(f=>
        <li key={f.id}>{f.id===previous&&"지난주 계획 · "}{f.name} (현재 v{f.version})</li>)}</ul>}
      {!sources.length&&<small>AI 사용을 허용한 파일을 선택해 주세요.</small>}
      <small>선택한 참고 자료는 매주 최신 저장본을 보냅니다. 새로 추가한 파일은 자동으로 보내지 않습니다.</small>
      {previous?<small>첫 예약일에는 선택한 지난주 계획을, 이후에는 직전 주에 저장한 내 계획이 있으면 그 최신본을 함께 보냅니다.</small>:
        <label><input type="checkbox" checked={reuse} onChange={e=>roll(e.target.checked)}/>
          다음 회차부터 지난주 계획이 있으면 내 최신 저장본 함께 보내기</label>}
      <small>예약 시각마다 자료의 본문·표 텍스트 전체와 날짜, 작성 대상 기간을 보냅니다. 개인정보가 포함될 수 있습니다.
        초안은 자동 제출하지 않습니다.</small>
      <label><input type="checkbox" checked={consent===scope} disabled={!valid}
        onChange={e=>agree(e.target.checked?scope:"")}/>매주 선택한 자료의 전문 전송에 동의합니다.</label>
      <div className="weekly-line">
        <button type="button" className="collection-more" onClick={()=>toggle(false)}>취소</button>
        <button type="button" className="primary" disabled={!valid||consent!==scope} onClick={()=>void send("save")}>예약 저장</button>
      </div>
    </>:item?<>
      <ScheduleSummary item={item}/>
      <small>{item.model} · 참고 자료 {item.sources.length}개{item.usePrevious&&" · 지난주 계획 포함"} · 자동 제출 안 함</small>
      <div className="weekly-line">
        <button type="button" className="secondary" onClick={()=>toggle(true)}>{item.paused?"예약 재개":"예약 변경"}</button>
        {!item.paused&&<>
          {item.state==="failed"&&<button type="button" className="secondary" onClick={()=>void send("retry")}>지금 다시 작성</button>}
          <button type="button" className="collection-more" onClick={()=>void send("skip")}>다음 한 번 건너뛰기</button>
          <button type="button" className="collection-more" onClick={()=>void send("pause")}>예약 일시정지</button>
        </>}
        <button type="button" className="collection-more" onClick={()=>void send("remove")}>예약 해제</button>
      </div>
    </>:!!files.length&&<button type="button" className="secondary" onClick={()=>toggle(true)}>매주 초안 예약</button>}
    {error&&<div role="alert">{error}</div>}
  </section>;
}
