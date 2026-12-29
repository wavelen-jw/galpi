import {useEffect,useRef,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";
import {failure,stamp} from "./CollectionMail";
import {PlanHandoff,destinations} from "./WeeklyHandoff";
import {UnavailableSchedule,WeeklySchedule,type Schedule} from "./WeeklySchedule";
import {PersonalUpdate,type Preview} from "./WeeklyUpdate";
import "./weeklyPlan.css";
import "./weeklyPersonal.css";

type Material={id:string;name:string;time:number;version:number;allowed:boolean;reason:string;hwpx:boolean;historical:boolean};
type Evidence={source:string;name:string;location:string;text:string};
export type Plan={
  source:string;name:string;time:number;start:string;end:string;workspace:string;template:boolean;edited:boolean;revised?:boolean;
  scan?:{workspace:string;files:number;newTasks:number;ongoing:number;check:number;excluded:number};
  update?:Preview;
  tasks:{title:string;details:string[];evidence:Evidence[];mergedDetails?:number[]}[];questions:{text:string;evidence:Evidence[]}[];
};
export type Space={schedule?:Schedule;id:string;title:string;version:string;files:Material[];previous:string;plans:Plan[];shared:boolean};
type Inputs={model:string;start:string;end:string;spaces:Space[]};
export type PlanActions={
  edit?:(plan:Plan)=>Promise<void>;download:(doc:{id:string;name:string})=>Promise<void>;
  library:(space?:string,level?:import("./DepartmentPlan").PlanLevel)=>void;
};
export type Controls={preferredRoute?:string;client:TeamClient;actions:PlanActions;busy:boolean;lock:(b:boolean)=>void;refresh:()=>void};

const path="/weekly/plan";
export const period=({start,end}:Pick<Plan,"start"|"end">)=>start+" (월) ~ "+end+" (일)";

export function WeeklyPlan({home,initialSpace,initialPlan,setup,...props}:Controls&{home:()=>void;initialSpace?:string;initialPlan?:string;setup?:boolean}){
  const {client,actions,busy}=props;
  const [inputs,show]=useState<Inputs>();
  const [error,fail]=useState("");
  const [revision,retry]=useState(0);
  const [choice,choose]=useState(initialSpace);
  const [notice,say]=useState("");
  const pendingPlan=useRef(initialPlan);
  const [plan,view]=useState<Plan>();
  const body=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let active=true;
    request(client,path).then((data:Inputs)=>{
      if(!active)return;
      show(data);
      if(pendingPlan.current){
        const space=data.spaces.find(s=>s.plans.some(p=>p.source===pendingPlan.current));
        const item=space?.plans.find(p=>p.source===pendingPlan.current);
        pendingPlan.current=undefined;
        if(space&&item){choose(space.id);view(item);return;}
        fail("저장본이 변경됐습니다. 최신 계획을 다시 선택하세요.");
      }
      const continuing=data.spaces.filter(s=>s.previous&&s.plans.length>0);
      // Keep a missing choice explicit. Never replace a revoked workspace with another one.
      choose(last=>last??(data.spaces.length===1?data.spaces[0].id:continuing.length===1?continuing[0].id:undefined));
    }).catch(e=>{if(active)fail(failure(e));});
    return ()=>{active=false;};
  },[client,revision]);

  function reload(){
    fail("");show(undefined);view(undefined);retry(n=>n+1);
  }
  function result(item:Plan){
    say("");
    view(item);
    body.current?.scrollTo(0,0);
  }
  function applied(item:Plan){
    result(item);
    say(item.source===plan?.source?"기존 문서를 유지하고 변경 사항을 확인했습니다.":"변경안을 새 한글 파일에 저장했습니다. 기존 저장본과 제출본은 유지됩니다.");
    props.refresh();
  }
  const space=inputs?.spaces.find(s=>s.id===choice);
  const first=inputs&&!inputs.spaces.length;
  return <div className="panel-body weekly-reports weekly-plan personal-plan" ref={body}>
    <div className="weekly-line">
      <button className="collection-back" disabled={busy} onClick={plan?reload:home}>
        <Icon name="right" size={16}/>{plan?"내 계획 목록":"주간업무보고"}
      </button>
      {(!plan||plan.scan)&&<button className="collection-more" disabled={busy} onClick={()=>{
        pendingPlan.current=plan?.source;say("");reload();
      }}><Icon name="refresh" size={15}/>새로고침</button>}
    </div>
    {error&&<div role="alert">{error}</div>}
    {!inputs&&!error&&<div role="status">내 업무자료를 확인하고 있습니다…</div>}
    {plan&&notice&&<div role="status">{notice}</div>}
    {plan?<PlanResult key={plan.source} plan={plan} {...props} applied={applied}/>:
      inputs&&choice&&!space?<section className="plan-schedule">
        <b>선택한 업무공간을 열 수 없습니다.</b>
        <small>업무공간이 삭제됐거나 접근 권한이 바뀌었는지 확인하세요.</small>
        {setup&&choice===initialSpace&&<UnavailableSchedule workspace={choice} client={client} busy={busy} lock={props.lock}/>}
        <button type="button" className="secondary" disabled={busy} onClick={home}>이번 주 할 일로 돌아가기</button>
      </section>:inputs&&<>
      <div className="weekly-line plan-heading"><h3>다음 주 계획 작성</h3><span>{period(inputs)}</span></div>
      <fieldset disabled={busy}>
        {inputs.spaces.length>0&&<label className="plan-select">내 업무공간
          <select aria-label="내 업무공간" value={choice??""} onChange={e=>{say("");choose(e.target.value);}}>
            <option value="" disabled>자료를 모아 둔 업무공간 선택</option>
            {inputs.spaces.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}
          </select>
        </label>}
        {space?<Sources key={space.id} {...props} inputs={inputs} space={space} result={result}
          recheck={initialSpace===space.id&&!setup&&!initialPlan&&!notice} setup={!!setup&&initialSpace===space.id}
          notice={notice} saved={message=>{say(message);reload();}}/>:
          !first&&<small>회의자료나 공문이 있는 업무공간을 고르세요. 지난주 계획은 없어도 됩니다.</small>}
        {first&&<div className="personal-intro">
          <b>먼저 다음 주 일정이 담긴 자료를 올려 주세요.</b>
          <p>‘새 업무공간’을 만들고 회의자료나 공문을 올리세요. 지난주 한글 계획이 있으면 서식도 참고할 수 있습니다.</p>
          <small>자료를 올린 업무공간에서 ‘주간계획으로 돌아가기’를 누르세요.</small>
        </div>}
        <button type="button" className={first||space&&!space.files.length?"primary personal-library":"collection-more"} onClick={()=>actions.library(space?.id)}>
          <Icon name="folder" size={16}/>{first?"업무공간 열기":space&&!space.files.length?"업무공간에 자료 추가":"업무공간에서 자료 관리"}
        </button>
      </fieldset>
    </>}
  </div>;
}

function Sources({client,space,inputs,busy,lock,refresh,result,notice,saved,setup,recheck}:Controls&{
  setup:boolean;recheck:boolean;
  notice:string;saved:(message:string)=>void;
  space:Space;inputs:Inputs;result:(item:Plan)=>void;
}){
  const {files}=space;
  const plans=files.filter(f=>f.hwpx&&f.allowed);
  const [previous,pick]=useState(()=>plans.find(f=>f.id===space.previous)?.id??"");
  // Older weekly plans are available on demand, without resending the whole archive.
  const [skipped,exclude]=useState(()=>new Set(files.filter(f=>f.historical).map(f=>f.id)));
  const [consent,agree]=useState(false);
  const [error,fail]=useState("");
  type Mode="manual"|"manage"|"reserve";
  const [mode,selectMode]=useState<Mode>(space.schedule&&(setup||notice)?"manage":"manual");
  const scheduled=mode!=="manual";
  const editing=mode==="reserve";
  const [expanded,expand]=useState(recheck);
  const manual=useRef({previous,skipped});
  function changeMode(next:Mode){
    if(next===mode)return;
    reset();selectMode(next);expand(false);
    if(next==="reserve"){
      manual.current={previous,skipped};
      const item=space.schedule;
      if(item){
        pick(plans.find(f=>f.id===item.previous)?.id??"");
        exclude(new Set(files.filter(f=>!item.sources.includes(f.id)).map(f=>f.id)));
      }
    }else if(editing){
      pick(manual.current.previous);exclude(manual.current.skipped);
    }
  }
  const requestId=useRef("");
  const inflight=useRef(false);
  const others=files.filter(f=>f.id!==previous);
  const selected=others.filter(f=>f.allowed&&!skipped.has(f.id));
  const sources=[...(previous?[previous]:[]),...selected.map(f=>f.id)];
  function reset(){
    requestId.current="";
    agree(false);fail("");
  }
  async function write(){
    if(!consent||busy||inflight.current||!inputs.model||!sources.length)return;
    inflight.current=true;lock(true);fail("");
    try{
      const plan:Plan=await request(client,path,"POST",{
        workspace:space.id,version:space.version,previous,sources,model:inputs.model,fullText:true,
        requestId:requestId.current||=crypto.randomUUID()
      });
      result(plan);refresh();
    }catch(e){fail(failure(e));agree(false);}
    finally{lock(false);inflight.current=false;}
  }
  const reservation=space.schedule?"manage":"reserve";
  const history=space.plans.map(item=><button type="button" key={item.source} className="collection-job" onClick={()=>result(item)}>
    <Icon name="file" size={17}/><span>{item.name}
      <small>{item.edited?"수정한 저장본":"초안"} · {stamp(item.time)}</small>
    </span><Icon name="right" size={16}/>
  </button>);
  return <>
    <div className="personal-mode" role="group" aria-label="작성 방법">
      <button type="button" aria-pressed={!scheduled} onClick={()=>changeMode("manual")}>지금 작성</button>
      <button type="button" aria-pressed={scheduled} onClick={()=>{if(!scheduled)changeMode(reservation);}}>
        {space.schedule?"예약 관리":"매주 초안 예약"}
      </button>
    </div>
    {notice&&!scheduled&&<div role="status">{notice}</div>}
    {!scheduled&&!!history.length&&<section className="weekly-plan-history">
      <h4>저장한 계획</h4>
      {history[0]}
      {history.length>1&&<details><summary>이전 저장본 {history.length-1}개</summary>{history.slice(1)}</details>}
    </section>}
    {(!scheduled||editing)&&(files.length===0?
      <small>{editing?"‘새로 추가한 업무자료 자동 포함’을 켜면 나중에 올린 자료로 작성할 수 있습니다.":
        "다음 주 일정이 담긴 회의자료나 공문을 올리고 ‘주간계획으로 돌아가기’를 누르세요."}</small>:<>
      {!!plans.length&&<label className="plan-select">지난주 계획 <span>선택 사항</span>
        <select aria-label="지난주 계획" value={previous} onChange={e=>{
          reset();pick(e.target.value);
          // Switching the template must not silently retain the previous selection.
          if(previous)exclude(new Set(skipped).add(previous));
        }}>
          <option value="">지난주 계획 없이 작성</option>
          {plans.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}
        </select>
      </label>}
      {previous&&<small>지난주 업무와 한글 서식을 참고해 새 파일로 만듭니다.</small>}
      {others.length>0&&<details className="plan-files" open={expanded} onToggle={e=>expand(e.currentTarget.open)}>
        <summary>참고 자료 {selected.length}개 <span>파일 선택</span></summary>
        {recheck&&<small>현재 업무공간의 자료를 다시 불러왔습니다. 보낼 파일만 선택해 주세요.</small>}
        {others.filter(f=>f.allowed).length>1&&<button type="button" className="collection-more"
          onClick={()=>{
            reset();
            exclude(selected.length?new Set(others.map(f=>f.id)):new Set());
          }}>{selected.length?"선택 해제":"모두 선택"}</button>}
        {others.map(f=><label key={f.id}>
          <input type="checkbox" checked={f.allowed&&!skipped.has(f.id)} disabled={!f.allowed}
            onChange={e=>{
              reset();
              const next=new Set(skipped);
              if(e.target.checked)next.delete(f.id);else next.add(f.id);
              exclude(next);
            }}/>
          <span>{f.name}<small>{f.historical&&"이전 계획 · "}{f.allowed?"v"+f.version+" · "+stamp(f.time):f.reason||"AI 사용 제외"}</small></span>
        </label>)}
      </details>}
    </>)}
    {scheduled?<WeeklySchedule client={client} busy={busy} lock={lock} space={space} model={inputs.model}
      previous={previous} sources={sources} editing={editing} edit={on=>changeMode(on?"reserve":space.schedule?"manage":"manual")} notice={notice} saved={saved}/>:
      !!files.length&&<>
      {!inputs.model?<p>현재 AI를 사용할 수 없습니다. 저장한 계획은 열어볼 수 있습니다.</p>:
        !sources.length?<p>지난주 계획이나 참고 자료에서 AI 사용이 허용된 파일을 선택하세요.</p>:
        <section className="plan-consent">
          <b>{inputs.model}에 자료 {sources.length}개 전송</b>
          <small>자료의 본문·표 전문과 오늘 날짜, 계획 기간을 보냅니다. 개인정보가 있는지 확인하세요.</small>
          <div className="weekly-line">
            <label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>전문 전송 동의</label>
            <button type="button" className="primary" disabled={!consent||busy} onClick={()=>void write()}>
              <Icon name="memoEdit" size={17}/>초안 작성
            </button>
          </div>
        </section>}
      {error&&<div role="alert">{error}</div>}
      {busy&&inflight.current?<p role="status">다음 주 일정을 찾아 한글 초안을 작성하고 있습니다…</p>:
        <small className="plan-private"><Icon name="lock" size={14}/>{space.shared?"개인 문서함에":"이 업무공간에"} 저장합니다. 검토 후 ‘과에 제출’을 눌러 직접 보낼 수 있습니다.</small>}
    </>}
  </>;
}

export function WaitingForChanges({names}:{names?:string[]}){
  if(!names?.length)return null;
  return <div className="weekly-downstream" role="status">
    <b>하위 부서 변경 검토 중 · {names.join(", ")}</b>
    <small>현재 제출본을 유지합니다. 수정본이 도착하면 바뀐 내용을 확인하세요.</small>
  </div>;
}

function SavedText({client,source}:{client:TeamClient;source:string}){
  const [lines,show]=useState<string[]>();
  useEffect(()=>{
    let active=true;
    request(client,path+"/"+source+"/text").then(data=>{if(active)show(data.paragraphs);})
      .catch(()=>{if(active)show([]);});
    return ()=>{active=false;};
  },[client,source]);
  return <div className="weekly-saved-text">
    <h4>내가 저장한 한글 문서</h4>
    {!lines?<small role="status">저장한 내용을 불러오고 있습니다…</small>:
      lines.length?lines.map((text,i)=><p key={i}>{text}</p>):
        <small>본문을 표시할 수 없습니다. 온편집에서 저장한 문서를 확인하세요.</small>}
  </div>;
}

export function PlanResult({plan,actions,department,reviewChanges,applied,...controls}:Controls&{
  reviewChanges?:()=>void;applied?:(item:Plan)=>void;
  plan:Plan;department?:{level:keyof typeof destinations;unit:string;names:string[];changed:string[];current:boolean;downstream?:string[]}
}){
  const [saving,save]=useState(false);
  const {busy}=controls;
  const [error,fail]=useState("");
  async function download(){
    fail("");save(true);
    try{await actions.download({id:plan.source,name:plan.name});}
    catch(e){fail(failure(e));}
    finally{save(false);}
  }
  const level=department&&destinations[department.level];
  const scan=!department&&plan.scan;
  const mergeLabel=department?.unit?"공동 업무":"중복 통합";
  const merged=plan.tasks.reduce((n,t)=>n+(t.mergedDetails?.length??0),0);
  const outline=<>
    <h4>{department?level+" 주간 업무":"다음 주 할 일"} {plan.tasks.reduce((n,t)=>n+t.details.length,0)}건{department&&" · "+mergeLabel+" "+merged+"건"}</h4>
    {plan.tasks.map((task,i)=><article key={i}>
      <b>{task.title}</b>
      {task.details.length>0&&<ul>{task.details.map((text,j)=><li key={j}>
        {task.mergedDetails?.includes(j)&&<span className="plan-merged">{mergeLabel}</span>}{text}
      </li>)}</ul>}
      <Quotes list={task.evidence}/>
    </article>)}
  </>;
  return <section className={"weekly-plan-result"+(department?" department-result":"")}>
    <div className="weekly-line plan-heading">
      <h3>{department?(plan.revised?level+" 주간계획 변경본":plan.edited?"수정한 "+level+" 주간계획":level+" 주간계획 초안"):
        plan.revised?"주간업무계획 변경본":plan.edited?"수정한 주간업무계획":"주간업무계획 초안"}</h3><span>{period(plan)}</span>
    </div>
    {scan&&<div className="plan-scan">
      <b>{plan.update&&"저장본 기준 · "}업무자료 {scan.files}개 검토</b>
      <span>신규 업무 {scan.newTasks}건 · 계속 업무 {scan.ongoing}건 · 확인 필요 {scan.check}건</span>
      {scan.excluded>0&&<small>검토에서 제외한 자료 {scan.excluded}개</small>}
    </div>}
    {scan&&plan.update&&applied&&<PersonalUpdate key={plan.update.key} {...controls} preview={plan.update}
      workspace={scan.workspace} base={plan.source} saved={applied}/>}
    <WaitingForChanges names={department?.downstream}/>
    {department&&!department.current&&<div className="collection-notice" role="status">
      <b>{department.changed.length?"자료 변경 · 이전 자료로 작성한 문서입니다.":"이전 주간계획입니다."}</b>
      {!!department.changed.length&&<small>{department.unit&&"변경된 "+department.unit+"별 자료 · "}{department.changed.join(", ")}</small>}
      {!reviewChanges&&<small>‘작성 자료와 이력’에서 최신 계획과 제출 자료를 확인하세요.</small>}
    </div>}
    {reviewChanges&&<button type="button" className="secondary" disabled={busy} onClick={reviewChanges}>변경 내용 확인</button>}
    <div className="plan-document">
      <div><Icon name="file"/><b>{plan.name}</b></div>
      <small>{stamp(plan.time)} · {department?"자료 "+department.names.length+"개":plan.template?"지난주 계획 서식":"기본 서식"} · 내 문서로 저장</small>
      <PlanHandoff plan={plan} level={department?.current===false?undefined:department?.level??"personal"} {...controls}>
        {actions.edit&&<button type="button" className="primary" disabled={busy} onClick={()=>void actions.edit?.(plan)}>
          <Icon name="editor" size={17}/>온편집에서 열기</button>}
        <button type="button" className="secondary" disabled={busy||saving} onClick={()=>void download()}>
          <Icon name="download" size={17}/>HWPX 다운로드</button>
      </PlanHandoff>
    </div>
    {error&&<div role="alert">{error}</div>}
    {department&&<details>
      <summary>작성에 쓴 {department.unit&&department.unit+"별 "}자료 {department.names.length}개</summary>
      <small>{department.names.join(", ")}</small>
    </details>}
    {plan.edited&&<SavedText key={plan.source} client={controls.client} source={plan.source}/>}
    <PlanQuestions questions={plan.update?.questions??plan.questions}/>
    {plan.edited?<details><summary>{plan.revised?"AI 변경안과 작성 근거 보기":"처음 작성한 초안과 근거 보기"}</summary>{outline}</details>:outline}
  </section>;
}

export function PlanQuestions({questions}:{questions:Plan["questions"]}){
  return questions.length?<section className="plan-review">
    <b>확인할 사항 {questions.length}건</b>
    {questions.map((q,i)=><div key={i}><p>{q.text}</p><Quotes list={q.evidence}/></div>)}
  </section>:null;
}

export function Quotes({list}:{list:Evidence[]}){
  return list.length?<details>
    <summary>작성 근거</summary>
    {list.map((item,i)=><blockquote key={i}><small>{item.name} · {item.location}</small>{item.text}</blockquote>)}
  </details>:null;
}
