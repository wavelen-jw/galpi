import {useEffect,useRef,useState} from "react";
import {request,type TeamClient} from "./Teams";
import {Icon} from "./ui";
import {failure,stamp} from "./CollectionMail";
import {WeeklyHandoff,destinations} from "./WeeklyHandoff";
import {WeeklySchedule,type Schedule} from "./WeeklySchedule";
import {PersonalUpdate,type Preview} from "./WeeklyUpdate";
import "./weeklyPlan.css";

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
  library:(space?:string)=>void;
};
export type Controls={client:TeamClient;actions:PlanActions;busy:boolean;lock:(b:boolean)=>void;refresh:()=>void};

const path="/weekly/plan";
export const period=({start,end}:Pick<Plan,"start"|"end">)=>start+" (월) ~ "+end+" (일)";

export function WeeklyPlan({home,initialSpace,initialPlan,...props}:Controls&{home:()=>void;initialSpace?:string;initialPlan?:string}){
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
      choose(last=>data.spaces.some(s=>s.id===last)?last:
        data.spaces.length===1?data.spaces[0].id:continuing.length===1?continuing[0].id:undefined);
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
  return <div className="panel-body weekly-reports weekly-plan" ref={body}>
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
    {plan?<PlanResult key={plan.source} plan={plan} {...props} next="department" applied={applied}/>:inputs&&<>
      <div className="weekly-line plan-heading"><h3>다음 주 계획 작성</h3><span>{period(inputs)}</span></div>
      <fieldset disabled={busy}>
        {inputs.spaces.length>0&&<label className="plan-select">내 업무공간
          <select aria-label="내 업무공간" value={choice??""} onChange={e=>{say("");choose(e.target.value);}}>
            <option value="" disabled>자료를 모아 둔 업무공간 선택</option>
            {inputs.spaces.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}
          </select>
        </label>}
        {space?<Sources key={space.id} {...props} inputs={inputs} space={space} result={result}
          notice={notice} saved={message=>{say(message);reload();}}/>:
          <p>{inputs.spaces.length?"지난주 계획과 최근 회의자료, 공문 등이 있는 업무공간을 선택하세요.":
            "먼저 업무공간을 만들고 지난주 계획, 회의자료, 공문 등을 넣어 주세요."}</p>}
        <button type="button" className="collection-more" onClick={()=>actions.library(space?.id)}>
          <Icon name="folder" size={16}/>업무공간에서 자료 관리
        </button>
      </fieldset>
    </>}
  </div>;
}

function Sources({client,space,inputs,busy,lock,refresh,result,notice,saved}:Controls&{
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
  const [editing,edit]=useState(false);
  const manual=useRef({previous,skipped});
  function changeMode(on:boolean){
    reset();edit(on);
    if(on){
      manual.current={previous,skipped};
      const item=space.schedule;
      if(item){
        pick(plans.find(f=>f.id===item.previous)?.id??"");
        exclude(new Set(files.filter(f=>!item.sources.includes(f.id)).map(f=>f.id)));
      }
    }else{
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
  const scheduler=<WeeklySchedule client={client} busy={busy} lock={lock} space={space} model={inputs.model}
    previous={previous} sources={sources} editing={editing} edit={changeMode} notice={notice} saved={saved}/>;
  return <>
    {!editing&&scheduler}
    {!editing&&!!space.plans.length&&<section className="weekly-plan-history">
      <h4>저장한 계획</h4>
      {space.plans.map(item=><button type="button" key={item.source} className="collection-job" onClick={()=>result(item)}>
        <Icon name="file" size={17}/><span>{item.name}
          <small>{item.edited?"수정한 저장본":"초안"} · {stamp(item.time)}</small>
        </span><Icon name="right" size={16}/>
      </button>)}
    </section>}
    {files.length===0&&!editing?<p>업무공간에 참고할 파일을 추가하세요.</p>:<>
      <label className="plan-select">지난주 계획
        <select aria-label="지난주 계획" value={previous} onChange={e=>{
          reset();pick(e.target.value);
          // Switching the template must not silently retain the previous selection.
          if(previous)exclude(new Set(skipped).add(previous));
        }}>
          <option value="">지난주 계획 없이 작성</option>
          {plans.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}
        </select>
      </label>
      {previous&&<small>이어지는 업무와 한글 서식을 참고합니다. 지난주 원본은 그대로 둡니다.</small>}
      {others.length>0&&<details className="plan-files">
        <summary>참고 자료 {selected.length}개 <span>파일 선택</span></summary>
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
      {editing?scheduler:!inputs.model?<p>현재 AI를 사용할 수 없습니다. 저장한 계획은 열어볼 수 있습니다.</p>:
        !sources.length?<p>AI 사용을 허용한 파일을 선택해 주세요.</p>:
        <section className="plan-consent">
          <b>{inputs.model}에 자료 {sources.length}개 전송</b>
          <small>선택한 자료의 본문·표 텍스트 전체와 오늘 날짜, 작성 대상 기간을 보냅니다. 문서에 개인정보가 남아 있을 수 있습니다.</small>
          <div className="weekly-line">
            <label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>전문 전송 동의</label>
            <button type="button" className="primary" disabled={!consent||busy} onClick={()=>void write()}>
              <Icon name="memoEdit" size={17}/>초안 작성
            </button>
          </div>
        </section>}
      {error&&<div role="alert">{error}</div>}
      {busy&&inflight.current?<p role="status">다음 주 일정을 찾아 한글 초안을 작성하고 있습니다…</p>:
        <small className="plan-private"><Icon name="lock" size={14}/>{space.shared?"개인 문서함에":"이 업무공간에"} 새 파일로 저장합니다. 자동으로 공유하거나 제출하지 않습니다.</small>}
    </>}
  </>;
}

export function PlanResult({plan,actions,department,next,reviewChanges,applied,...controls}:Controls&{
  reviewChanges?:()=>void;applied?:(item:Plan)=>void;
  plan:Plan;next?:keyof typeof destinations;department?:{label:string;unit:string;names:string[];changed:string[];current:boolean}
}){
  const [saving,save]=useState(false);
  const [handoff,expand]=useState(false);
  const {busy}=controls;
  const destination=next&&department?.current!==false?next:undefined;
  const [error,fail]=useState("");
  async function download(){
    fail("");save(true);
    try{await actions.download({id:plan.source,name:plan.name});}
    catch(e){fail(failure(e));}
    finally{save(false);}
  }
  const level=department?.label;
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
    {department&&!department.current&&<div className="collection-notice" role="status">
      <b>{department.changed.length?"자료 변경 · 이전 자료로 작성한 문서입니다.":"이전 주간계획입니다."}</b>
      {!!department.changed.length&&<small>{department.unit&&"변경된 "+department.unit+"별 자료 · "}{department.changed.join(", ")}</small>}
      {!reviewChanges&&<small>‘작성 자료와 이력’에서 최신 계획과 제출 자료를 확인하세요.</small>}
    </div>}
    {reviewChanges&&<button type="button" className="secondary" disabled={busy} onClick={reviewChanges}>변경 내용 확인</button>}
    <div className="plan-document">
      <div><Icon name="file"/><b>{plan.name}</b></div>
      <small>{stamp(plan.time)} · {department?"자료 "+department.names.length+"개":plan.template?"지난주 계획 서식":"기본 서식"} · 내 문서로 저장</small>
      <div className="weekly-line">
        {actions.edit&&<button type="button" className="primary" disabled={busy} onClick={()=>void actions.edit?.(plan)}>
          <Icon name="editor" size={17}/>온편집에서 열기</button>}
        {destination&&<button type="button" className="secondary" aria-expanded={handoff} disabled={busy}
          onClick={()=>expand(!handoff)}><Icon name="send" size={17}/>{destinations[destination]}에 제출</button>}
        <button type="button" className="secondary" disabled={busy||saving} onClick={()=>void download()}>
          <Icon name="download" size={17}/>HWPX 다운로드</button>
      </div>
      {destination&&handoff&&<WeeklyHandoff plan={plan} next={destination} {...controls}/>}
    </div>
    {error&&<div role="alert">{error}</div>}
    {department&&<details>
      <summary>작성에 쓴 {department.unit&&department.unit+"별 "}자료 {department.names.length}개</summary>
      <small>{department.names.join(", ")}</small>
    </details>}
    {plan.edited&&<p>{!plan.revised&&"아래 내용은 AI가 처음 작성한 초안입니다. "}직접 수정한 내용은 저장한 한글 파일에서 확인하세요.</p>}
    <PlanQuestions questions={plan.update?.questions??plan.questions}/>
    {plan.revised&&plan.edited?<details><summary>AI 변경안과 작성 근거 보기</summary>{outline}</details>:outline}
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
