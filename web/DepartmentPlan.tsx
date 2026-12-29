import {useEffect,useRef,useState} from "react";
import {request} from "./Teams";
import {Icon} from "./ui";
import {failure,stamp} from "./CollectionMail";
import {ManagerSchedule,preparing,type Automation} from "./ManagerSchedule";
import {WeeklyUpdate,type Revision} from "./WeeklyUpdate";
import {period,PlanResult,PlanQuestions,WaitingForChanges,type Controls,type Plan} from "./WeeklyPlan";

const levels={
  department:{label:"과",unit:"",icon:"people",hint:"담당자별 업무를 하나로 정리"},
  bureau:{label:"국",unit:"과",icon:"report",hint:"과별 계획을 국장 보고용으로 정리"},
  office:{label:"실",unit:"국",icon:"report",hint:"국별 계획을 실장 보고용으로 정리"},
  agency:{label:"기관",unit:"국·실",icon:"book",hint:"국·실별 계획을 기관장 보고용으로 정리"}
} as const;
export type PlanLevel=keyof typeof levels;
type Options={start:string;spaces:{id:string;title:string}[];rounds:{id:string;title:string;week:string;level?:PlanLevel}[]};
type Material={id:string;target:string;name:string;unit?:string;allowed:boolean;reason:string;time:number;applied:string};
export type Draft=Plan&{revision?:Revision;title:string;units?:Record<string,string>;current:boolean;names:string[];changed:string[]};
type Scope={downstream?:string[];level:PlanLevel;model:string;start:string;end:string;title:string;version:string;files:Material[];plans:Draft[];automation?:Automation};
type Props=Controls&{
  level:PlanLevel;home:()=>void;job?:string;editions?:string;
  initialSpace?:string;initialPlan?:string;fromHome?:boolean;reviewChanges?:boolean;setup?:boolean;
};
const path="/weekly/department";

export function DepartmentStart({open,busy,preferred}:{open:(level:PlanLevel)=>void;busy:boolean;preferred?:PlanLevel}){
  function button(level:PlanLevel){
    const {label,icon,hint}=levels[level];
    const title=label+" 주간계획 작성";
    return <button key={level} type="button" className="weekly-plan-start" aria-label={title} disabled={busy} onClick={()=>open(level)}>
      <Icon name={icon} size={21}/>
      <span>{title}<small>{hint}</small></span>
      <Icon name="right" size={17}/>
    </button>;
  }
  const others=(Object.keys(levels) as PlanLevel[]).filter(level=>level!==preferred);
  const options=<div className="weekly-plan-levels">{others.map(button)}</div>;
  return preferred?<div className="weekly-plan-preferred">
    {button(preferred)}
    <details><summary>다른 단위로 작성</summary>{options}</details>
  </div>:options;
}

export function DepartmentPlan({home,job,editions,level:initialLevel,initialSpace,initialPlan,fromHome,reviewChanges,setup,...controls}:Props){
  const [level,setLevel]=useState(initialLevel);
  const [scheduling,edit]=useState(!!setup);
  const openingSchedule=useRef(!!setup);
  const [message,status]=useState("");
  const {label,unit}=levels[level];
  const {client,busy,actions}=controls;
  const [options,list]=useState<Options>();
  const [choice,choose]=useState(job?"job="+job:initialSpace?"workspace="+initialSpace:"");
  const [scope,setScope]=useState<Scope>();
  const [source,open]=useState(initialPlan??"");
  const [reviewing,review]=useState(!!reviewChanges);
  const [notice,say]=useState("");
  const [error,fail]=useState("");
  const [refreshId,reload]=useState(0);
  const body=useRef<HTMLDivElement>(null);
  const workspace=choice.startsWith("workspace=")?choice.slice(10):"";
  const round=choice.startsWith("job=")?choice.slice(4):"";
  const params=new URLSearchParams();
  if(level!=="department")params.set("level",level);
  const optionsPath=params.size?path+"?"+params:path;
  if(choice)params.set(workspace?"workspace":"job",workspace||round);
  const query=choice?"?"+params:"";
  useEffect(()=>{
    if(job)return;
    let active=true;
    request(client,optionsPath).then((data:Options)=>{
      if(!active)return;
      list(data);
      // A single matching current round is a suggestion only. Keep explicit
      // choices, including a workspace, through refreshes and level changes.
      const current=data.rounds.filter(r=>Date.parse(data.start)-Date.parse(r.week)===7*86400000);
      const matches=current.filter(r=>r.level===level);
      const suggested=matches.length===1?matches[0]:
        current.length===1&&!current[0].level&&!data.spaces.length?current[0]:undefined;
      choose(last=>last||(suggested?"job="+suggested.id:
        !data.rounds.length&&data.spaces.length===1?"workspace="+data.spaces[0].id:""));
    }).catch(e=>{if(active)fail(failure(e));});
    return ()=>{active=false;};
  },[client,job,optionsPath,refreshId,level]);
  useEffect(()=>{
    if(!query||busy)return;
    let active=true,pending=false;
    async function load(){
      if(pending||document.hidden)return;
      pending=true;
      try{
        const next:Scope=await request(client,path+query);
        if(!active)return;
        if(openingSchedule.current){
          openingSchedule.current=false;
          // The collection may not yet have a receipt indicating its unit.
          if(next.automation?.enabled&&next.automation.level!==next.level){
            setLevel(next.automation.level);return;
          }
        }
        setScope(next);fail("");
      }catch(e){if(active)fail(failure(e));}
      finally{pending=false;}
    }
    void load();
    // Access to a cited edition can be revoked without changing the applied ID.
    const timer=window.setInterval(load,15000);
    document.addEventListener("visibilitychange",load);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",load);};
  },[client,query,job,editions,refreshId,busy]);

  const switching=!!scope&&scope.level!==level;
  const plan=scope?.plans.find(p=>p.source===source);
  const latest=scope?.plans[0];
  const automation=scope?.automation;
  const pending=automation?.level===level&&preparing(automation);
  const revision=round&&!pending&&latest?.revision;
  const updating=!!revision&&reviewing;
  function compare(){
    review(true);say("");
    body.current?.scrollTo(0,0);
  }
  function view(item?:Draft){
    review(false);say("");
    open(item?.source??"");
    body.current?.scrollTo(0,0);
  }
  function select(value:string){
    setScope(undefined);choose(value);fail("");view();edit(false);status("");
  }
  function created(item:Draft){
    if(!scope)return;
    setScope({...scope,plans:[item,...scope.plans.filter(p=>p.source!==item.source)]});
    view(item);controls.refresh();
  }
  const schedule=scope&&round&&automation&&<ManagerSchedule key={round+automation.expected} {...controls}
    item={automation} job={round} model={scope.model} title={scope.title} version={scope.version} files={scope.files}
    level={level} setLevel={setLevel} editing={scheduling}
    edit={on=>{status("");edit(on);}} unavailable={!!error||switching} notice={message}
    saved={msg=>{setScope(undefined);edit(false);status(msg);reload(n=>n+1);}}/>;
  const available=options&&options.rounds.length+options.spaces.length;
  return <div className="panel-body weekly-reports weekly-plan department-plan" ref={body}>
    <div className="weekly-line">
      <button type="button" className="collection-back" disabled={busy} onClick={updating?()=>view(plan):plan?()=>view():home}>
        <Icon name="right" size={16}/>{updating&&plan?"저장본 보기":plan||updating?"작성 자료와 이력":job&&!fromHome?"제출 현황":"주간업무보고"}
      </button>
      {!plan&&!updating&&!scheduling&&<button className="collection-more" disabled={busy} onClick={()=>{select(choice);reload(n=>n+1);}}>
        <Icon name="refresh" size={15}/>새로고침</button>}
    </div>
    {error&&<div role="alert">{error}</div>}
    {notice&&<div className="collection-notice" role="status">{notice}</div>}
    {scope&&latest&&revision&&updating?<WeeklyUpdate key={latest.source+scope.version+scope.model+(revision.prepared?.key??"")}
      {...controls} unavailable={!!error} draft={latest} revision={revision}
      job={round} level={level} label={label} model={scope.model} version={scope.version}
      saved={item=>{
        created(item);
        say(item.source===latest.source?"문서를 그대로 두고 최신 제출 자료를 확인한 것으로 표시했습니다.":
          "변경안을 새 한글 파일로 저장했습니다. 기존 저장본과 제출본은 유지됩니다.");
      }}/>:
      plan?<PlanResult key={plan.source} plan={plan} {...controls} department={{...plan,level,unit,downstream:scope?.downstream}}
        reviewChanges={revision&&plan===latest?compare:undefined}/>:<>
      <div className="weekly-line plan-heading"><h3>{label} 주간계획 {scheduling?"자동 작성 예약":"작성"}</h3>
        {!scheduling&&scope&&<span>{period(scope)}</span>}</div>
      <WaitingForChanges names={scope?.downstream}/>
      <fieldset disabled={busy}>
        {options&&!scheduling&&!!available&&<label className="plan-select">자료 선택
          <select aria-label="자료 선택" value={choice} onChange={e=>select(e.target.value)}>
            <option disabled value="">주간보고 회차 또는 업무공간 선택</option>
            {!!options.rounds.length&&<optgroup label="주간보고 반영본">
              {options.rounds.map(r=><option value={"job="+r.id} key={r.id}>{r.title} · {r.week} 주{r.level&&" · "+levels[r.level].label+" 취합"}</option>)}
            </optgroup>}
            {!!options.spaces.length&&<optgroup label="업무공간의 한글 파일">
              {options.spaces.map(s=><option value={"workspace="+s.id} key={s.id}>{s.title}</option>)}
            </optgroup>}
          </select>
        </label>}
        {!choice&&options?<p>{available?
          "취합한 주간보고나 "+(unit||"담당자")+"별 계획이 있는 업무공간을 선택하세요.":
          "먼저 업무공간에 "+(unit||"담당자")+"별 계획을 한글 파일(HWPX)로 모아 주세요. 주간업무보고에서 새 취합을 시작할 수도 있습니다."}</p>:
          (!scope||switching)&&!error&&<p role="status">작성 자료를 확인하고 있습니다…</p>}
        {(scheduling||pending||!!message)&&schedule}
        {!scheduling&&!switching&&!pending&&(latest&&revision?<div className="weekly-line weekly-time">
          <div><b>자료 변경 · {latest.changed.join(", ")}</b><small>저장본에서 바뀐 부분만 검토할 수 있습니다.</small></div>
          <button type="button" className="primary" disabled={!!error} onClick={compare}>변경 내용 확인</button>
        </div>:round&&!!latest?.changed.length&&<small>변경된 제출 자료를 확인하고 전체 계획을 다시 작성하세요.</small>)}
        {scope&&!scheduling&&!switching&&!!scope.plans.length&&<section className="weekly-plan-history">
          <h4>저장한 {label} 계획</h4>
          {scope.plans.map((item,i)=><button type="button" key={item.source} className="collection-job" onClick={()=>view(item)}>
            <Icon name="file" size={17}/><span>{!i&&<b>최근 저장 · </b>}{item.name}
              <small>{item.revised?"변경본":item.edited?"수정한 저장본":"초안"} · {stamp(item.time)} · 자료 {item.names.length}개</small>
              {!item.current&&<small>{item.changed.length?"자료 변경 · "+item.changed.join(", "):"이전 주간계획"}</small>}
            </span><Icon name="right" size={16}/>
          </button>)}
        </section>}
        {scope&&!scheduling&&!switching&&!pending&&<Composer {...controls} key={level+choice+scope.version+scope.model} scope={scope} level={level}
          job={round} workspace={workspace} unavailable={!!error} created={created}/>}
        {!scheduling&&!pending&&!message&&schedule}
        {!job&&(!choice||workspace)&&<button type="button" className="collection-more" onClick={()=>actions.library(workspace||undefined,level)}>
          <Icon name="folder" size={16}/>업무공간에서 자료 관리
        </button>}
      </fieldset>
    </>}
  </div>;
}

function Composer({client,busy,lock,scope,job,workspace,created,unavailable,level}:Controls&{
  level:PlanLevel;scope:Scope;job:string;workspace:string;created:(p:Draft)=>void;unavailable:boolean;
}){
  const previous=scope.plans.find(p=>p.start===scope.start);
  const [title,name]=useState(previous?.title??scope.title);
  const [labels,setLabels]=useState<Record<string,string>>(previous?.units??{});
  const {unit}=levels[level];
  const contributors=(unit||"담당자")+"별";
  const [review,showReview]=useState<Plan["questions"]>([]);
  const [checked,pick]=useState(new Set<string>());
  const [consent,agree]=useState(false);
  const [error,fail]=useState("");
  const requestId=useRef("");
  const inflight=useRef(false);
  const {model,files,plans}=scope;
  const selected=files.filter(f=>f.allowed&&(job||checked.has(f.id)));
  const allowed=files.filter(f=>f.allowed);
  const previousUsed=selected.filter(f=>f.reason);
  const skipped=files.length-allowed.length;
  const units=Object.fromEntries(selected.flatMap(f=>{
    const value=labels[f.id]?.trim();
    return value&&value!==f.unit?[[f.id,value]]:[];
  }));
  function reset(){
    requestId.current="";
    agree(false);fail("");showReview([]);
  }
  async function write(){
    if(!title.trim()||!selected.length||!model||!consent||busy||inflight.current||unavailable)return;
    inflight.current=true;lock(true);fail("");
    try{
      const result:Draft|{reviewOnly:true;questions:Plan["questions"]}=await request(client,path,"POST",{
        ...(level!=="department"?{level,units:Object.keys(units).length?units:undefined}:{}),
        job,workspace,version:scope.version,title:title.trim(),model,sources:selected.map(f=>f.id),
        requestId:requestId.current||=crypto.randomUUID(),fullText:true
      });
      if("reviewOnly" in result){
        reset();showReview(result.questions);
      }else created(result);
    }catch(e){fail(failure(e));agree(false);}
    finally{lock(false);inflight.current=false;}
  }
  return <>
    {previous?.revision&&<h4>전체 계획 다시 작성</h4>}
    {job?<section className="plan-files">
      <details>
        <summary>{contributors} 계획 {selected.length}/{files.length}건 사용{skipped>0&&" · "+skipped+"건 제외"}</summary>
        {files.map(f=><small key={f.target}>{f.name} · {f.reason||"반영본 사용"}</small>)}
      </details>
      {!!previousUsed.length&&<small>보완 중인 {previousUsed.length}건은 이전 제출본으로 작성합니다.</small>}
      {!selected.length&&<p>사용할 수 있는 {contributors} 계획이 들어오면 초안을 작성할 수 있습니다.</p>}
    </section>:<section className="plan-files">
      <div className="weekly-line">
        <b>{contributors} 한글 파일 {selected.length}개 선택</b>
        {allowed.length>1&&<button type="button" className="collection-more" onClick={()=>{
          reset();pick(new Set(selected.length===allowed.length?[]:allowed.map(f=>f.id)));
        }}>{selected.length===allowed.length?"전체 해제":"사용 가능한 파일 전체 선택"}</button>}
      </div>
      {!files.length&&<p>{contributors} 계획을 HWPX로 추가해 주세요.</p>}
      {files.map(f=><label key={f.target}>
        <input type="checkbox" disabled={!f.allowed} checked={checked.has(f.id)} onChange={e=>{
          const next=new Set(checked);
          if(e.target.checked)next.add(f.id);else next.delete(f.id);
          reset();pick(next);
        }}/>
        <span>{f.name}<small>{f.allowed?stamp(f.time):f.reason||"AI 사용 제외"}</small></span>
      </label>)}
    </section>}
    {!!selected.length&&<label className="plan-select">문서 제목
      <input aria-label="문서 제목" value={title} onChange={e=>{reset();name(e.target.value);}}/>
    </label>}
    {unit&&!!selected.length&&<details className="plan-units">
      <summary>{unit} 이름 확인</summary>
      <small>문서에 표시할 {unit} 이름을 고칠 수 있습니다. 비워 두면 제안한 이름을 쓰고, 제안이 없으면 생략합니다. 고친 이름은 AI에 따로 보내지 않습니다.</small>
      {selected.map(f=><label key={f.id}>
        <span>{f.name}</span>
        <input aria-label={f.name+" "+unit+" 이름"} placeholder={f.unit||unit+" 이름 입력 (선택)"} value={labels[f.id]??f.unit??""}
          onChange={e=>{reset();setLabels({...labels,[f.id]:e.target.value});}}/>
      </label>)}
    </details>}
    {!model?<p>현재 AI를 사용할 수 없습니다. 저장한 계획은 열어볼 수 있습니다.</p>:
      !!selected.length&&<section className="plan-consent">
        <b>{model}에 자료 {selected.length}개 전송</b>
        <small>작성 기간과 본문·표 텍스트 전체를 보냅니다. 문서에 적힌 이름 등 개인정보가 포함될 수 있습니다.</small>
        <div className="weekly-line">
          <label><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>제출 자료 전문 전송에 동의합니다.</label>
          <button type="button" className={previous?.revision?"secondary":"primary"} disabled={!consent||!title.trim()||busy||unavailable} onClick={()=>void write()}>
            <Icon name="memoEdit" size={17}/>{plans.length?"다시 작성":"초안 작성"}
          </button>
        </div>
      </section>}
    {!!review.length&&!busy&&<section className="weekly-plan-result" role="status">
      <p>모든 업무에 확인이 필요해 한글 초안을 만들지 않았습니다. 원문을 확인하고 자료를 보완해 주세요.</p>
      <PlanQuestions questions={review}/>
    </section>}
    {error&&<div role="alert">{error}</div>}
    {!!selected.length&&(busy&&inflight.current?<p role="status">{unit?contributors+" 계획에서 공동 업무와 주요 일정을 정리하고 있습니다…":"중복된 업무와 서로 다른 일정을 확인하고 한글 초안을 작성하고 있습니다…"}</p>:
      <small className="plan-private"><Icon name="lock" size={14}/>
        {plans.length?"이전 파일도 보관합니다. ":""}초안은 내 문서에 저장됩니다.{level!=="agency"&&" 검토 후 "+(level==="department"?"국":level==="bureau"?"실 또는 기관":"기관")+"에 직접 제출하세요."}
      </small>)}
  </>;
}
