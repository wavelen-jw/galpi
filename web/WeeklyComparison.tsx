import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {request,type TeamClient} from "./Teams";
import {applied,failure,stamp,type Preview} from "./CollectionMail";
import type {Board} from "./Collections";
import "./weeklyComparison.css";

type Document={job:string;target:string;source:string;name:string;applied:string;time:number;lines:string[];allowed:boolean};
type Row={target:string;name:string;previousTarget:string|null;prior:Document|null;current:Document|null;needsLink:boolean};
type Baseline={job:string;week:string;source:string;confirmed:number};
type Finding={
  kind:"progress"|"schedule";state:string;summary:string;question:string;
  evidence:{side:"prior"|"current";target:string;location:string;text:string}[];
};
type Snapshot={
  version:string;week:string;previousWeek:string|null;checkedOn:string|null;model:string;enabled:boolean;
  status:"off"|"waiting"|"queued"|"running"|"ready"|"failed";problem:string;
  baseline:Baseline|null;latest:Baseline|null;previousChanged:boolean;
  previousTargets:{target:string;name:string}[];rows:Row[];findings:Finding[];
};
type Props={board:Board;client:TeamClient;view:(file:Preview)=>void;busy:boolean;stale:boolean};
type Command={action:"stop"|"baseline"}|{action:"link";target:string;previousTarget:string}|
  {action:"analyze";model:string;fullText:true};
type Action=(command:Command)=>Promise<boolean>;
type Open=(doc:Document)=>void;
const title="지난주 계획과 대조";

export function WeeklyComparison(props:Props){
  const [open,show]=useState(false);
  return <>
    <button type="button" className="weekly-compare" aria-label={title} aria-haspopup="dialog"
      disabled={props.busy} onClick={()=>show(true)}>
      <Icon name="book"/><b>{title}</b><span>부서 간 일정 확인</span><Icon name="right" size={16}/>
    </button>
    {open&&<Comparison {...props} close={()=>show(false)}/>}
  </>;
}

function Comparison({board,client,view,stale,busy,close}:Props&{close:()=>void}){
  const path="/collections/"+board.id+"/comparison";
  const [result,setResult]=useState<Snapshot>();
  const [error,fail]=useState("");
  const [syncError,warn]=useState("");
  const [saving,lock]=useState(false);
  const [retry,refresh]=useState(0);
  const serial=useRef(0);
  const posting=useRef(false);
  // Check immutable editions, even when the number of submitting departments has not changed.
  const editions=JSON.stringify(board.targets.map(t=>[t.id,t.applied,applied(t)?.source]));
  const current=result&&JSON.stringify(result.rows.map(r=>[r.target,r.current?.applied,r.current?.source]))===editions;
  const data=current&&!stale?result:undefined;
  const working=data?.status==="queued"||data?.status==="running";
  useEffect(()=>{
    let timer:number;
    async function poll(){
      window.clearTimeout(timer);
      if(document.hidden||posting.current)return;
      const id=++serial.current;
      let delay=12000;
      try{
        const next:Snapshot=await request(client,path);
        if(id===serial.current){
          setResult(next);warn("");
          if(next.status==="queued"||next.status==="running")delay=2000;
        }
      }catch(e){
        if(id===serial.current){setResult(undefined);warn(failure(e));}
      }
      if(id===serial.current)timer=window.setTimeout(poll,delay);
    }
    void poll();
    document.addEventListener("visibilitychange",poll);
    return ()=>{++serial.current;window.clearTimeout(timer);document.removeEventListener("visibilitychange",poll);};
  },[client,path,editions,retry]);

  async function act(command:Command){
    if(!data||busy||posting.current)return false;
    posting.current=true;
    const id=++serial.current;
    lock(true);fail("");
    try{
      const next=await request(client,path,"POST",{...command,version:data.version});
      if(id===serial.current)setResult(next);
      return true;
    }catch(e){fail(failure(e));return false;}
    finally{posting.current=false;lock(false);refresh(n=>n+1);}
  }
  function open(doc:Document){
    const onBoard=doc.job===board.id;
    const week=onBoard?data?.week:data?.baseline?.week;
    view({job:doc.job,source:doc.source,time:doc.time,
      title:doc.name+" · "+week+" 주 "+(onBoard?"제출본":"확정 기준 원문"),
      filename:doc.name+"_"+week+"_"+doc.applied+".hwpx",
      receipt:onBoard?{target:doc.target,id:doc.applied}:undefined});
  }
  return <Modal title={title} variant="weekly-comparison" close={close} closeLabel="대조 닫기">
    <div className="panel-body" data-status={data?.status}>
      {(error||syncError)&&<div role="alert">{error||syncError} <button className="secondary" disabled={saving}
        onClick={()=>{fail("");refresh(n=>n+1);}}>새로고침</button></div>}
      {!data&&!error&&!syncError&&<div role="status">{stale?"최신 반영본을 확인할 수 없습니다. 자동으로 다시 확인합니다.":"반영된 판본을 확인하고 있습니다…"}</div>}
      {data&&<Content data={data} act={act} open={open} pending={busy||saving} working={working}/>}
    </div>
  </Modal>;
}

function Content({data,act,open,pending,working}:{data:Snapshot;act:Action;open:Open;pending:boolean;working:boolean}){
  const {baseline,latest,previousWeek,week,rows,status}=data;
  const previous=previousWeek&&Date.parse(week)-Date.parse(previousWeek)!==7*86400000?"이전 회차":"지난주";
  const prior=previousWeek?previous+" "+previousWeek:"이전 회차 없음";
  const newer=latest&&baseline?.source!==latest.source;
  const used=new Set(rows.map(r=>r.previousTarget));
  const findings=status==="ready"?data.findings:[];
  const schedules=findings.filter(f=>f.kind==="schedule");
  const progress=findings.filter(f=>f.kind==="progress");
  const reviewed=rows.filter(r=>r.current?.allowed).length;
  const waiting=rows.filter(r=>!r.current).length;
  const excluded=rows.length-reviewed-waiting;
  const scope=[data.checkedOn&&data.checkedOn+" 기준","이번 주 "+reviewed+"곳 대조",
    waiting&&"자료 대기 "+waiting+"곳",excluded&&"전송 제외 "+excluded+"곳"].filter(Boolean).join(" · ");
  const docs=new Map(rows.flatMap(r=>[r.current,r.prior]).flatMap(doc=>doc?[[doc.target,doc] as const]:[]));
  return <>
    <div className="weekly-pairing">
      <div><b>{prior}</b>
        {baseline?<small>{stamp(baseline.confirmed)} 확정 기준</small>:<small>{latest?"이번 주 자료만 대조 중":"확정본이 없어 이번 주 자료만 확인합니다."}</small>}
      </div>
      <div><b>이번 주 {week}</b><small>현재 {rows.filter(r=>r.current).length}/{rows.length}곳 반영</small></div>
    </div>
    {(data.previousChanged||newer)&&<div className="weekly-baseline">
      {data.previousChanged&&<p>이전 회차의 반영본이 바뀌었습니다. 대조에는 기존 확정본을 유지합니다.</p>}
      {newer&&<>
        <p>{stamp(latest.confirmed)} 확정본으로 바꾸면 AI 대조에 다시 동의해야 합니다.</p>
        <button type="button" className="secondary" disabled={pending} onClick={()=>void act({action:"baseline"})}>새 확정본으로 변경</button>
      </>}
    </div>}
    <Transfer key={data.version} data={data} act={act} pending={pending} working={working}/>
    {status==="ready"&&<div className="weekly-scope">
      {!schedules.length&&<b>{reviewed>=2?"확인된 일정 불일치 없음":"부서 간 일정 대조 대기"}</b>}
      <small>{scope}</small>
    </div>}
    {!!schedules.length&&<section>
      <h3>부서 간 일정 확인 {schedules.length}건</h3>
      {schedules.map((f,i)=><article className="weekly-conflict" key={i}>
        <FindingText item={f}/>
        <div className="weekly-pairing">
          {[...new Set(f.evidence.map(e=>e.target))].map(target=>{
            const doc=docs.get(target);
            const refs=f.evidence.filter(e=>e.target===target);
            return doc&&<div key={target}>
              <button className="collection-more" onClick={()=>open(doc)}>{doc.name} · {refs[0].side==="prior"?previous:"이번 주"} 원문<Icon name="external" size={14}/></button>
              <Quotes refs={refs}/>
            </div>;
          })}
        </div>
      </article>)}
    </section>}
    <h3>부서별 계획과 실적</h3>
    {rows.map(r=><article className="weekly-dept" key={r.target}>
      <div className="weekly-bar">
        <b>{r.name}</b>
        {r.needsLink&&<small>이관 여부 확인 필요</small>}
        {!!data.previousTargets.length&&<LinkDepartment key={data.version} row={r} previous={previous}
          targets={data.previousTargets} used={used} act={act} disabled={pending} enabled={data.enabled}/>}
      </div>
      {progress.filter(f=>f.evidence.some(e=>e.target===r.target||e.target===r.previousTarget))
        .map((item,i)=><div className="weekly-progress" key={i}><FindingText item={item}/></div>)}
      <div className="weekly-pairing">
        <DocumentSide label={previous} doc={r.prior} open={open} empty={r.needsLink?"이전 부서를 연결해 주세요.":baseline?"해당 부서의 확정 자료가 없습니다.":"확정본 없음"} findings={progress}/>
        <DocumentSide label="이번 주" doc={r.current} open={open} empty="자료 대기" findings={progress}/>
      </div>
    </article>)}
  </>;
}

function DocumentSide({label,doc,open,empty,findings}:{label:string;doc:Document|null;open:Open;empty:string;findings:Finding[]}){
  if(!doc)return <div><small>{label}</small>{empty}</div>;
  const citations=findings.flatMap(f=>f.evidence.filter(e=>e.target===doc.target));
  const lines=<DocumentLines lines={doc.lines}/>;
  return <div>
    <button className="collection-more" onClick={()=>open(doc)}>{label} 원문 열기<Icon name="external" size={14}/></button>
    <small>{doc.name} · {stamp(doc.time)} 제출{!doc.allowed&&" · AI 전송 제외"}</small>
    {citations.length?<><Quotes refs={citations}/>
      <details><summary>본문·표 보기</summary>{lines}</details></>:lines}
  </div>;
}

// The extraction includes table boundaries and cell coordinates. Keep the
// order and empty cells, combining only cells on the same physical row.
type Line={location:string;text:string};
function groupLines(lines:Line[]){
  const rows:{address:string;cells:{column:string;text:string}[]}[]=[];
  for(const {location,text} of lines){
    const m=/^(표 \d+ 행 \d+) 열 (\d+)$/.exec(location);
    if(!m){rows.push({address:location,cells:[{column:"",text}]});continue;}
    if(rows.at(-1)?.address!==m[1])rows.push({address:m[1],cells:[]});
    const row=rows.at(-1)!;
    const prev=row.cells.at(-1);
    if(prev?.column===m[2])prev.text+="\n"+text;
    else row.cells.push({column:m[2],text:text||"(공란)"});
  }
  return rows;
}

function DocumentLines({lines}:{lines:string[]}){
  const rows=groupLines(lines.flatMap(line=>{
    if(/^\[표 \d+ (시작|끝)\]$/.test(line))return [];
    const match=/^\[(표 \d+ 행 \d+ 열 \d+)\]\s*([\s\S]*)$/.exec(line);
    return [{location:match?.[1]||"",text:match?match[2]:line}];
  }));
  return <div className="weekly-lines" tabIndex={0}>
    {!rows.length&&"확인할 텍스트가 없습니다."}
    {rows.map(({address,cells},i)=><div className="weekly-line-row" key={i}>
      {cells.map(({column,text},j)=><span key={j} title={column?address+" 열 "+column:undefined}>{text}</span>)}
    </div>)}
  </div>;
}

function Quotes({refs}:{refs:Line[]}){
  return <>{groupLines(refs).map(({address,cells},i)=><blockquote key={i}>
    <small>{address}{cells[0].column&&" 열 "+cells.map(c=>c.column).join("·")}</small>
    <div className="weekly-line-row">{cells.map((cell,j)=><span key={j}>{cell.text}</span>)}</div>
  </blockquote>)}</>;
}

function FindingText({item}:{item:Finding}){
  const [notice,show]=useState("");
  async function copy(){
    try{await navigator.clipboard.writeText(item.question);show("복사했습니다.");}
    catch{show("위 문구를 선택해 직접 복사해 주세요.");}
  }
  return <>
    <div><b>{item.state}</b> {item.summary}</div>
    {item.question&&<div className="weekly-question">{item.question}
      <button type="button" className="secondary" onClick={()=>void copy()}><Icon name="copy" size={14}/>확인 문구 복사</button>
      {notice&&<small role="status">{notice}</small>}
    </div>}
  </>;
}

function LinkDepartment({row,targets,used,act,disabled,enabled,previous}:{
  row:Row;targets:Snapshot["previousTargets"];used:Set<string|null>;act:Action;disabled:boolean;enabled:boolean;previous:string;
}){
  const [editing,edit]=useState(false);
  const original=row.previousTarget||"";
  const [match,pick]=useState(original);
  return <>
    <button type="button" className="collection-more" aria-expanded={editing}
      onClick={()=>{pick(original);edit(!editing);}}>{editing?"연결 취소":"부서 연결"}</button>
    {editing&&<div className="weekly-bar">
      {enabled&&<small>연결을 바꾸면 AI 대조가 중지됩니다.</small>}
      <select aria-label={previous+" 부서"} value={match} onChange={e=>pick(e.target.value)}>
        <option value="">연결 안 함</option>
        {targets.map(t=>{
          const taken=used.has(t.target)&&t.target!==original;
          return <option key={t.target} value={t.target} disabled={taken}>{t.name}{taken&&" · 다른 부서에 연결됨"}</option>;
        })}
      </select>
      <button className="secondary" disabled={disabled||match===original}
        onClick={()=>void act({action:"link",target:row.target,previousTarget:match}).then(saved=>{if(saved)edit(false);})}>연결 적용</button>
    </div>}
  </>;
}

function Transfer({data,act,pending,working}:{data:Snapshot;act:Action;pending:boolean;working:boolean}){
  const [checked,consent]=useState(false);
  const {status,enabled,model,baseline}=data;
  const eligible=data.rows.some(r=>r.current?.allowed);
  return <section className="weekly-transfer">
    {data.problem&&<p role="alert">{data.problem}</p>}
    {enabled&&<div className="weekly-bar">
      <b role="status">{working?"AI가 자료를 대조하고 있습니다…":status==="ready"?"AI 대조 완료 · 새 반영본이 생기면 갱신합니다.":
        status==="failed"?"AI 대조 실패":"이번 주 자료 대기 중"}</b>
      <button className="collection-more" disabled={pending} onClick={()=>void act({action:"stop"})}>AI 대조 중지</button>
    </div>}
    {(!enabled||status==="failed")&&(model?(eligible?<div>
      <b>AI로 실적 변화와 부서 간 일정 확인</b>
      <p>이번 회차에서 <strong>{model}</strong>에 {baseline?"위 확정본과 ":""}이번 주 반영본의 본문·표 텍스트 전체와 보고 주, 오늘 날짜를 보냅니다. 이후 추가·정정된 반영본도 자동으로 대조합니다.</p>
      <small>전송 제한 자료와 인식한 연락처는 제외합니다. 본문에 기관명과 개인정보가 남아 있을 수 있습니다.</small>
      <div className="weekly-bar">
        <label><input type="checkbox" checked={checked} onChange={e=>consent(e.target.checked)}/>전문 전송 동의</label>
        <button type="button" className="primary" disabled={!checked||pending}
          onClick={()=>void act({action:"analyze",fullText:true,model})}>{status==="failed"?"다시 대조하기":"AI로 대조하기"}</button>
      </div>
    </div>:<p>이번 주에 전송이 허용된 반영본이 들어오면 AI 대조를 시작할 수 있습니다.</p>):<p>현재 AI를 사용할 수 없습니다. 두 회차의 원문은 직접 확인할 수 있습니다.</p>)}
  </section>;
}
