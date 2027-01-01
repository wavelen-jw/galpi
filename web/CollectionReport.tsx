import {reportDelay,type ReportNotice} from "./collectionReportState";
import {useState} from "react";
import {Icon,Modal} from "./ui";
import {channels,edition,failure,stamp,submitted,type Preview} from "./CollectionMail";
import type {Board} from "./Collections";
import {compareConfirmed,isCurrentReport,type ReportFile} from "./collectionReportState";
import "./CollectionReport.css";

export {isCurrentReport};
type Line={auto?:string;grid?:string[][];detail?:string;id:string;section:string;text:string;edited:boolean;proposal:string|null};
type Recovery={
  state:"scheduled"|"running"|"stopped"|"recovered";nextAt:number|null;completedAt:number|null;
  events:{time:number;code:string;category:string;reason:string}[];
};
type Audit={target:string;applied:string;name:string;pending:boolean;cells:string[];truncated:boolean;problems:string[];metrics:string[]};
export function NumericAudit({board,view,busy}:{board:Board;view:(p:Preview)=>void;busy:boolean}){
  const rows=board.report?.audit;
  if(!rows?.length)return null;
  const targets=new Map(board.targets.map(t=>[t.id,t]));
  const pending=rows.filter(r=>r.pending).length;
  const keys=new Set(rows.flatMap(r=>r.metrics));
  const complete=keys.size?rows.filter(r=>!r.pending&&!r.problems.length&&r.metrics.length===keys.size).length:0;
  const incomplete=rows.length-pending-complete;
  return <details className="collection-audit">
    <summary>자동 수치 집계 · {keys.size?complete+"/"+rows.length+"곳 집계":"공통 수치 미확인"}
      {pending>0&&" · "+pending+"곳의 최신 제출본과 집계 근거가 아직 연결되지 않았습니다. 제출 상태와 별도로 확인하세요."}
      {incomplete>0&&" · ⚠ "+incomplete+"곳 확인 필요"} · 근거 보기</summary>
    {pending>0&&<p>{board.report?.notice?"보고서 갱신 후 집계 근거가 표시됩니다.":board.report?.status==="pending"?"보고서를 작성하고 있습니다. 완료 후 집계 근거가 표시됩니다.":"최신 제출본의 집계 기록이 없거나 이전 집계 방식으로 작성됐습니다. 보고서 갱신 상태와 작성 방식을 확인하세요."} 기관에 다시 제출을 요청할 필요는 없습니다.</p>}
    {!keys.size&&pending<rows.length&&<p>공통으로 집계할 수치가 확인되지 않았습니다. 기관별 제출본의 항목명과 단위, 빈칸을 확인하세요. 0은 실적 없음으로 집계합니다.</p>}
    {incomplete>0&&keys.size>0&&<p role="alert">항목이나 단위가 다르거나 합계 확인이 필요한 곳이 있습니다. 전체 합계로 사용하기 전에 제출본을 확인하세요.</p>}
    {rows.map(r=>{
      const target=targets.get(r.target);
      const source=target?.history.find(h=>h.id===r.applied&&target.applied===r.applied);
      return <details key={r.applied}>
      <summary>{r.name} · {r.pending?"갱신 필요":r.problems.length?"합계 확인 필요":r.metrics.join(", ")||"집계 수치 없음"}</summary>
      {target&&source&&<button type="button" className="secondary" disabled={busy}
        onClick={()=>view(submitted(target,source))}>집계 원본 열기 · {edition(source)}</button>}
      {r.problems.map((v,j)=><div key={j} role="alert">{v}</div>)}
      {r.cells.map((v,j)=><div key={j}>{v}</div>)}
      {r.truncated&&<small>첫 100개만 표시합니다. 나머지는 제출본을 열어 확인하세요.</small>}
    </details>;})}
  </details>;
}
export type Report={
  headline?:string|null;
  audit?:Audit[];
  evidence?:{head:string[];values:Record<string,string[]>;sums:string[]}|null;
  notice?:ReportNotice;
  oncePending?:boolean;
  repairNotes?:string[];
  partial?:Pick<Line,"id"|"text"|"grid"|"detail">|null;
  recovery?:Recovery|null;
  status:"waiting"|"pending"|"ready"|"failed"|"review";version:number;requested:number;waiting:number;error:string;
  instruction:string;current:ReportFile|null;confirmed:ReportFile[];lines:Line[];
  ai:boolean;aiRequested:boolean;aiModel:string;aiEditor?:string;aiBinding:string;aiUsed:boolean;aiSources?:number|null;aiFullText?:boolean;
};
type Actions={
  question?:string;
  board:Board;busy:boolean;
  act:(suffix:string,body:object)=>Promise<Board>;
  view:(file:Preview)=>void;
  save:(file:Preview)=>Promise<void>;
  editCopy?:(file:ReportFile)=>Promise<void>;
  bundle:(source:string)=>Promise<void>;
};
export type ReportMode="start"|"review"|"instruction";
function scope(file:ReportFile,total:number,report?:Report|null){
  const details=[];
  if(report?.current?.source===file.source){
    details.push(!report.aiUsed?"자동 집계":report.aiSources==null?"자동 집계 · AI 결론":"AI 작성");
    if(report.aiUsed&&report.aiSources!=null){
      const range=report.aiFullText?"본문·표 전체 분석":"발췌문 분석";
      details.push(report.aiSources===0?"집계 수치만 사용":report.aiSources+"/"+file.inputs.length+"곳 "+range);
    }
  }
  return [...details,file.inputs.length+"/"+total+"곳 반영",file.pages+"쪽",stamp(file.time)+" 기준"].join(" · ");
}

export function reportPreview(board:Board,item:ReportFile,label="한 쪽 보고서"):Preview{
  return {
    source:item.source,filename:board.title+"_"+label+".hwpx",title:board.title+" · "+label,
    report:scope(item,board.total,board.report)+(item.confirmed?" · 확정":" · 초안")
  };
}

export function ReportComparison({board,view}:Pick<Actions,"board"|"view">){
  const result=board.report&&compareConfirmed(board.report);
  if(!result)return null;
  const {previous}=result;
  const changes=result.unavailable?[]:[["추가",result.added],["반영본 변경",result.changed],["제외",result.removed]] as const;
  return <details className="report-comparison">
    <summary>직전 확정본과 비교 <span>{result.unavailable?"근거 확인 불가":
      changes.map(([group,names])=>group+" "+names.length+"곳").join(" · ")}</span></summary>
    <div>
      <div className="report-previous">
        <span>{stamp(previous.confirmed!)} 확정{!result.unavailable&&" · "+previous.inputs.length+"곳"}</span>
        <button className="secondary" onClick={()=>view(reportPreview(board,previous,"직전 확정본"))}>직전 확정본 열기</button>
      </div>
      {result.unavailable?"확정 당시 반영 자료를 확인할 수 없습니다.":changes.some(([,names])=>names.length)?<dl>
        {changes.map(([group,names])=>names.length>0&&<div key={group}>
          <dt>{group} {names.length}곳</dt><dd>{names.join(", ")}</dd>
        </div>)}
      </dl>:<span>반영 기관과 제출 버전이 같습니다.</span>}
    </div>
  </details>;
}

function ReportDownload({board,item,label,save}:Pick<Actions,"board"|"save">&{
  item:ReportFile;label:string;
}){
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const file=reportPreview(board,item,label);
  async function download(){
    wait(true);fail("");
    try{await save(file);}
    catch(e){fail(failure(e));}
    finally{wait(false);}
  }
  return <>
    <button className="secondary" disabled={busy} aria-label={label+" 다운로드"} onClick={()=>void download()}>
      <Icon name="download" size={16}/>{busy?"받는 중…":label+" 다운로드"}
    </button>
    {error&&<div role="alert">{error}</div>}
  </>;
}

function RecoveryNotice({progress}:{progress:Recovery}){
  const {state,events,nextAt,completedAt}=progress;
  const count=events.length,pending=state==="scheduled"||state==="running";
  const label=state==="recovered"?"자동 복구 완료 · "+stamp(completedAt!):
    state==="stopped"?(count>1?"자동 복구 "+(count-1)+"회 후 중단":"실패 내역"):
      state==="scheduled"?"자동 복구 예정"+(nextAt?" · "+stamp(nextAt)+" 이후":""):"자동 복구 중 · "+count+"차";
  return <div className="report-recovery" data-state={state}>
    {pending&&<div role="status">{events[count-1].reason} {label}</div>}
    {(!pending||count>1)&&<details>
      <summary>{pending?"복구 경과":label}</summary>
      <ol>{events.map((event,i)=><li key={i}>
        {stamp(event.time)} · {i?"자동 복구 "+i+"차":"최초 작성"} · {event.reason}
      </li>)}</ol>
    </details>}
  </div>;
}

export function CollectionReport(props:Actions & {dialog?:ReportMode;show:(mode?:ReportMode)=>void}){
  const {board,busy,act,dialog,show}=props;
  const report=board.report;
  const [combining,wait]=useState(false);
  const [error,fail]=useState("");
  if(!report)return null;
  const {current,status,waiting}=report;
  const latest=isCurrentReport(board);
  const mismatch=status==="ready"&&!latest;
  const pending=status==="pending"||mismatch,outdated=pending||status==="failed";
  const reading=latest?"한 쪽 보고서":status==="review"?"검토 전 초안":"이전 보고서";
  const delay=status==="pending"?reportDelay(report.notice):"";
  const label=delay?delay:status==="waiting"?"제출 대기":pending?"갱신 중":status==="failed"?"갱신 실패":
    status==="review"?"검토 필요":current?.confirmed?"확정":"초안";
  async function combine(source:string){
    wait(true);fail("");
    try{await props.bundle(source);}
    catch{fail("버전이 바뀌었거나 제출 서식에 보고서를 한 쪽으로 합칠 수 없습니다. 최신 버전을 확인하고 보고서와 전체취합본을 따로 받을 수 있습니다.");}
    finally{wait(false);}
  }
  async function retry(version:number, rebuild=false){
    fail("");
    try{await act("/report",{version,action:rebuild?"save":"retry"});}
    catch(e){fail(failure(e));}
  }
  const settings=!board.closed&&<button className="collection-more report-settings" aria-label="보고 지침"
    aria-description={report.aiModel?"AI 작성 설정 및 전송 범위 확인":undefined}
    disabled={busy||pending&&!(report.aiRequested&&report.recovery)} onClick={()=>show("instruction")}>
    <Icon name="personalize" size={15}/>{(report.aiModel||report.aiRequested)&&"AI 작성 설정 · "}보고 지침</button>;
  const needsConsent=report.aiRequested&&!report.ai;
  return <section className="collection-report" aria-label="한 쪽 보고서" data-status={mismatch?"pending":status}
    data-version={report.version} data-source={current?.source}>
    <div className="collection-tools">
      <div>
        <strong><Icon name="report" size={17}/>한 쪽 종합보고서 <span>{label}</span></strong>
        {latest&&report.headline&&<b className="collection-key-total">{report.headline}</b>}
        {current&&<small>{outdated&&"이전 보고서 · "}{scope(current,board.total,report)}</small>}
      </div>
      <div className="collection-mail-actions">
        {current&&<button className={latest?"primary":"secondary"}
          onClick={()=>props.view(reportPreview(board,current,reading))}>{reading} 열기</button>}
        {!board.closed&&(current||report.lines.length>0)&&<button className={status==="review"?"primary":"secondary"}
          disabled={busy||pending} onClick={()=>show("review")}>보고서 검토</button>}
        {!board.closed&&latest&&status==="ready"&&!current?.confirmed&&!report.aiRequested&&!report.aiUsed&&!report.oncePending&&
          report.audit?.some(r=>r.pending||!r.metrics.length||r.problems.length>0)&&
          <button className="secondary" disabled={busy} onClick={()=>void retry(report.version,true)}>
            <Icon name="refresh" size={15}/>보고서 다시 집계</button>}
        {status==="failed"&&<button className="secondary" disabled={busy} onClick={()=>void retry(report.version)}>
          <Icon name="refresh" size={15}/>다시 작성</button>}
      </div>
    </div>
    {outdated&&<div className="report-update" role="status">
      {stamp(report.requested)} 기준 · {status==="failed"?
        <>{waiting>0&&waiting+"곳 변경 미반영 · "}{current?"이전 보고서 유지":"보고서 생성 안 됨"}</>:
        waiting?waiting+"곳 반영 대기":"보고서 갱신 대기"}
      {delay&&<div>제출 자료와 작성 요청은 저장되어 있습니다. 다시 제출할 필요가 없습니다.
        {report.notice==="unavailable"?" 서버가 복구되면 처리가 재개됩니다. 관리자에게 알려 주세요.":" 지연이 계속되면 관리자에게 알려 주세요."}
        {" "}최신 보고서가 완성되어야 취합을 마감할 수 있습니다.</div>}
      {pending&&!delay&&!report.recovery&&<div>{mismatch?"현재 반영본과 보고서가 달라 최신 버전을 확인하고 있습니다.":"작성이 끝나면 이 화면에서 바로 열 수 있습니다."}</div>}
    </div>}
    {needsConsent?<small>보고 지침에서 AI 모델과 전송 범위를 다시 확인하세요.</small>:
      status==="waiting"&&<small>{report.ai?"첫 제출이 반영되면 AI가 보고서를 작성합니다.":"첫 제출이 반영되면 자동 집계로 보고서를 만듭니다."}</small>}
    {status==="review"&&<div className="report-warning" role="status">직접 쓴 문장과 새 자료가 달라졌습니다. 보고서 검토에서 변경안을 확인하세요.</div>}
    {status==="failed"&&<div role="alert">{report.error}</div>}
    {report.status==="failed"&&report.partial&&<details open>
      <summary>제출본 집계로 만든 부분 초안 · 미확정</summary>
      <p>새 보고서로 저장되지 않았습니다. 기관별 원문과 단위를 확인하세요.</p>
      <p>{report.partial.text}</p><ComparisonTable line={report.partial}/>
    </details>}
    {report.oncePending&&<p role="status">{delay?"현재 반영본의 AI 작성 요청이 대기 중입니다.":"현재 반영본만 AI로 작성 중입니다."} 다음 제출부터는 자동 집계합니다.
      {report.recovery&&<button disabled={busy} onClick={()=>void act("/report",
        {version:report.version,action:"save",ai:false}).catch(e=>fail(failure(e)))}>복구 중단 후 자동 집계</button>}
    </p>}
    {report.repairNotes?.map((note,i)=><p role="status" key={i}>{note}</p>)}
    {!delay&&report.recovery&&<RecoveryNotice progress={report.recovery}/>}
    {(!current||needsConsent)&&settings}
    {current&&<details className="report-extras">
      <summary>{board.closed||needsConsent?"다운로드":report.aiModel?"AI 설정 · 보고 지침 · 다운로드":"보고 지침 · 다운로드"}</summary>
      <div className="report-options">
        {!needsConsent&&settings}
        <ReportDownload {...props} item={current} label={reading}/>
        {latest&&board.compilation?.status==="ready"&&
          <button className="secondary" disabled={busy||combining} onClick={()=>void combine(current.source)}>
            <Icon name="download" size={15}/>{combining?"함께 만드는 중…":"보고서 포함 전체취합본 받기"}
          </button>}
      </div>
    </details>}
    {latest&&<ReportComparison board={board} view={props.view}/>}
    {error&&<div role="alert">{error}</div>}
    {dialog&&<ReportDialog {...props} report={report} mode={dialog} close={()=>show()}/>}
  </section>;
}

function Evidence({file,board,view,archive}:Pick<Actions,"board"|"view">&{file:ReportFile;archive?:boolean}){
  const [open,show]=useState(false);
  const targets=new Map(board.targets.map(t=>[t.id,t]));
  const evidence=!archive&&board.report?.current?.source===file.source&&board.report.evidence;
  const summary=evidence&&file.inputs.every(i=>evidence.values[i.applied])?evidence:null;
  return <details className="report-history" onToggle={e=>show(e.currentTarget.open)}>
    <summary>{archive?"확정 당시 근거":"반영 근거"} {file.inputs.length}곳</summary>
    {open&&summary&&<div className="report-grid"><table aria-label="반영본 수치 대조">
      <thead><tr><th scope="col">기관</th>{summary.head.map(k=><th key={k} scope="col">{k}</th>)}<th scope="col">버전</th></tr></thead>
      <tbody>{file.inputs.map(i=>{
        const version=targets.get(i.target)?.history.find(s=>s.id===i.applied&&s.source===i.source);
        return <tr key={i.target}><th scope="row">{i.name}</th>
          {summary.values[i.applied].map((v,j)=><td key={j}>{v}</td>)}<td>{version?edition(version):"—"}</td></tr>;
      })}
      <tr><th scope="row">합계</th>{summary.sums.map((v,j)=><td key={j}>{v}</td>)}<td/></tr></tbody>
    </table></div>}
    {open&&<ol className="report-evidence">
      {file.inputs.map(input=>{
        const target=targets.get(input.target);
        const version=target?.history.find(s=>s.id===input.applied&&s.source===input.source);
        return <li key={input.target}>
          <span>{input.name}{version&&<small>{channels(version)} · {edition(version)} · {stamp(version.time)}</small>}</span>
          {target&&version&&<button className="secondary" onClick={()=>view(submitted(target,version))}>원문 열기</button>}
        </li>;
      })}
    </ol>}
  </details>;
}

export function periodNotice(title:string,cutoff:number){
  const period=title.trim().match(/^(\d{4})년\s*(1[0-2]|0?[1-9])월(?:\s|$)/);
  if(!period)return null;
  const month=Date.UTC(Number(period[1]),Number(period[2])-1);
  if(month<=(cutoff+9*3600)*1000)return null;
  return `취합명의 ${period[0].trim()}은 집계 기준일보다 뒤입니다. 계획과 실적 중 어느 수치인지 확인하세요.`;
}

function ComparisonTable({line}:{line:Pick<Line,"id"|"grid"|"detail">}){
  if(!line.grid)return null;
  const [head,...rows]=line.grid;
  return <div className="report-grid">
    <table aria-label={line.id==="breakdown"?"기관별 집계":"직전 확정본 대비 증감"}>
      <thead><tr>{head.map(cell=><th scope="col" key={cell}>{cell}</th>)}</tr></thead>
      <tbody>{rows.map(([group,...values])=><tr key={group}>
        <th scope="row">{group}</th>{values.map((value,i)=><td key={head[i+1]}>{value}</td>)}
      </tr>)}</tbody>
    </table>
    {line.detail&&<p>{line.detail}</p>}
  </div>;
}

// Keep counts, rates, dates and amounts in reading order. Avoid floating-point rounding.
function quantities(text:string){
  return [...text.matchAll(/[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[ \t]*(?:%|퍼센트|개소|가구|시간|명|건|개|곳|회|차|분|대|년|월|일|(?:조|억|천만|백만|만|천)?\s*원))?/gu)]
    .map(m=>m[0].replace(/[,\s]/g,"").replace(/(\.\d*?)0+(?=\D|$)/,"$1").replace(/\.(?=\D|$)/,""));
}

function ReportDialog(props:Actions & {report:Report;mode:ReportMode;close:()=>void}){
  const {report,mode,close,busy,act,board}=props;
  // Hold the reviewed text and immutable supporting files steady during dashboard polling.
  const [draft,load]=useState(report);
  const [history,expand]=useState(false);
  const [reloaded,mark]=useState(false);
  const [edits,write]=useState<Record<string,string>>({});
  const fromChat=mode==="instruction"&&!!props.question&&!!draft.aiModel&&!draft.aiRequested&&board.applied>0;
  const [instruction,guide]=useState(fromChat?props.question!:draft.instruction);
  const [ai,analyze]=useState(fromChat||draft.ai);
  const [once,chooseOnce]=useState(fromChat);
  const [error,fail]=useState("");
  const editing=mode==="review";
  // Choosing AI in the creation form is intent, not authorization. Only the
  // explicit consent button below can enable a new model in this dialog.
  const starting=mode==="start"&&!draft.aiRequested;
  const staleModel=!editing&&draft.aiRequested&&!draft.ai;
  const providerChanged=draft.aiBinding!==report.aiBinding||draft.aiModel!==report.aiModel||draft.aiEditor!==report.aiEditor;
  const changed=draft.version!==report.version||draft.current?.source!==report.current?.source||providerChanged;
  const withdrawing=!editing&&report.aiRequested&&report.recovery&&!ai;
  const blocked=busy||changed||report.status==="pending"&&!withdrawing;
  const dirty=Object.keys(edits).length>0||instruction!==draft.instruction||ai!==draft.ai;
  const invalid=Object.entries(edits).some(([id,text])=>(id!=="overview"&&!text.trim())||/[\r\n]/.test(text));
  const [accepted,acknowledge]=useState<Record<string,string>>({});
  const [copying,copy]=useState(false);
  const warnings=new Map<string,string>();
  for(const line of draft.lines){
    const text=edits[line.id];
    if(text===undefined||accepted[line.id]===text||!text.trim())continue;
    const old=quantities(line.auto??line.text), next=quantities(text);
    if(old.join("|")!==next.join("|")&&(old.length||next.length)){
      warnings.set(line.id,(old.join(" · ")||"수치 없음")+" → "+(next.join(" · ")||"수치 없음"));
    }
  }
  const canRebase=Object.keys(edits).every(id=>report.lines.some(line=>line.id===id));
  function reload(){
    if(!canRebase&&!discard())return;
    // Merge only locally typed text. Never carry consent to another model.
    const next=Object.fromEntries(report.lines.filter(line=>line.id in edits&&line.text!==edits[line.id])
      .map(line=>[line.id,edits[line.id]]));
    write(next);acknowledge({});
    if(instruction===draft.instruction)guide(report.instruction);
    if(ai===draft.ai||providerChanged)analyze(report.ai);
    if(once)analyze(report.ai);
    chooseOnce(false);load(report);fail("");mark(true);
  }
  function amend(line:Line,text:string){
    const values={...edits};
    if(line.id in accepted)acknowledge(prev=>Object.fromEntries(Object.entries(prev).filter(([id])=>id!==line.id)));
    if(text===line.text)delete values[line.id];else values[line.id]=text;
    write(values);
  }
  function discard(){
    return !dirty||confirm("저장하지 않은 변경을 버릴까요?");
  }
  async function action(name:string,line?:string,enableAI=ai){
    if(blocked||copying||warnings.size)return;
    fail("");
    // Editing text or instructions must never grant model access.
    const consent=enableAI!==draft.ai||staleModel?
      {ai:enableAI,...(enableAI&&once?{once:true}:{}),aiModel:draft.aiModel,aiEditor:draft.aiEditor,aiBinding:draft.aiBinding,aiFullText:enableAI}:{};
    const fields=name==="save"?(editing?{edits}:{instruction,...consent}):line?{line}:{};
    try{
      await act("/report",{version:draft.version,action:name,...fields});
      close();
    }catch(e){fail(failure(e));}
  }
  const item=draft.current;
  const dateWarning=item&&periodNotice(board.title,item.time);
  const activating=!editing&&ai&&!draft.ai;
  return <Modal title={editing?"보고서 검토":starting?"AI로 보낼 자료 확인":"보고 지침"}
    variant={"collection "+(editing?"collection-report-review":"collection-report-instruction")}
    closeLabel={editing?"검토 닫기":"지침 닫기"} close={()=>{if(!busy&&!copying&&discard())close();}}>
    <div className="panel-body">
      {editing?<div>
        <h3>{board.title}</h3>
        {item&&<small>{draft.status==="failed"&&"이전 보고서 · "}{scope(item,board.total,draft)}</small>}
        <p>수정할 문장을 선택하세요. 직접 고친 문장은 유지하고 새 자료와 충돌할 때만 변경안을 표시합니다.</p>
        {draft.status==="failed"&&<div role="alert">{draft.error}</div>}
        {dateWarning&&<p className="report-update">{dateWarning}</p>}
        {draft.lines.map((line,i)=><div key={line.id} className="report-line" data-line={line.id}>
          {draft.lines[i-1]?.section!==line.section&&<h3>{line.section}</h3>}
          {line.edited&&<div className="report-edited">
            <b>직접 수정</b>
            {(!line.proposal||draft.status==="failed")&&<button className="collection-more" disabled={blocked||dirty||copying}
              onClick={()=>void action("reset",line.id)}>자동 문장 복원</button>}
          </div>}
          {reloaded&&line.id in edits&&<div className="report-update">새 버전의 문장 · {line.text}</div>}
          {line.grid?<><ComparisonTable line={line}/>
            <details><summary>표 대신 직접 쓴 문장 사용</summary>
              <textarea aria-label={line.id==="breakdown"?"기관별 집계 문장":"비교 문장"} rows={2} disabled={busy||copying}
                value={edits[line.id]??line.text} onChange={e=>amend(line,e.target.value)}/>
            </details></>:<textarea aria-label={line.section+" 문장 "+(i+1)} rows={2} disabled={busy||copying}
              placeholder={line.id==="overview"?"조사 목적이나 배경을 덧붙일 수 있습니다 (선택)":undefined}
              value={edits[line.id]??line.text} onChange={e=>amend(line,e.target.value)}/>}
          {warnings.has(line.id)&&<div className="report-warning" role="alert">
            <b>자동 작성 문장과 수치 또는 단위가 다릅니다.</b>
            <p>{warnings.get(line.id)}</p>
            <p>기준 문장 · {line.auto??line.text}</p>
            <div className="collection-mail-actions">
              <button className="secondary" onClick={()=>amend(line,line.auto??line.text)}>기준 문장으로 복원</button>
              <button className="secondary" onClick={()=>acknowledge({...accepted,[line.id]:edits[line.id]})}>수정값 유지</button>
            </div>
          </div>}
          {line.proposal&&draft.status==="review"&&<div className="report-proposal">
            <b>변경안</b>
            <p>{line.proposal}</p>
            <div className="collection-mail-actions">
              <button className="secondary" disabled={blocked||dirty||copying} onClick={()=>void action("keep",line.id)}>내 문장 유지</button>
              <button className="primary" disabled={blocked||dirty||copying} onClick={()=>void action("accept",line.id)}>변경안 채택</button>
            </div>
          </div>}
        </div>)}
        {item&&props.editCopy&&<div className="report-update">
          제목·문단 순서와 서식은 미분류에 별도 사본을 만들어 편집합니다. 취합 보고서는 그대로 유지됩니다.
          <button className="secondary" disabled={blocked||copying||dirty} onClick={async()=>{
            if(!props.editCopy)return;
            copy(true);fail("");
            try{await props.editCopy(item);}catch(e){fail(failure(e));}finally{copy(false);}
          }}>{copying?"사본 준비 중…":"온편집에서 사본 편집"}</button>
        </div>}
        {item&&<Evidence {...props} file={item}/>}
        {draft.confirmed.length>0&&<details className="report-history" onToggle={e=>expand(e.currentTarget.open)}>
          <summary>확정 이력 {draft.confirmed.length}건</summary>
          {history&&<ol className="report-confirmed">
            {draft.confirmed.map(file=><li key={file.source}>
              <div className="collection-tools">
                <div><b>{stamp(file.confirmed!)} 확정</b><small>{scope(file,board.total)}</small></div>
                <div className="collection-mail-actions">
                  <button className="secondary" onClick={()=>props.view(reportPreview(board,file,"확정본"))}>확정본 열기</button>
                  <ReportDownload {...props} item={file} label="확정본"/>
                </div>
              </div>
              <Evidence {...props} file={file} archive/>
            </li>)}
          </ol>}
        </details>}
      </div>:<>
        {reloaded&&instruction!==draft.instruction&&<div className="report-update">새 버전의 지침 · {draft.instruction||"없음"}</div>}
        {starting?<h3>{board.title}</h3>:<>
          <h3>한 쪽 보고서 작성 방식</h3>
          {report.status==="pending"&&report.recovery&&<p>자동 복구 중에는 AI 작성을 해제해 자동 집계로 전환할 수 있습니다.</p>}
          <p>자동 집계는 원문을 AI에 보내지 않고 제출 현황과 수치로 보고서를 만듭니다.</p>
        </>}
        {staleModel&&<p role="alert">{draft.aiModel?"모델이나 전송 범위가 변경됐습니다. 아래 내용을 확인하고 AI 작성을 다시 선택하거나 자동 집계로 전환하세요.":"기존 AI 연결을 사용할 수 없습니다. 자동 집계로 전환할 수 있습니다."}</p>}
        {draft.aiModel?<div className="report-ai">
          {starting?<strong>한 쪽 보고서 자동 작성</strong>:
            <label><input type="checkbox" data-initial-focus aria-describedby={["report-transfer","report-privacy",!once&&"report-history-transfer",draft.aiEditor&&"report-editor"].filter(Boolean).join(" ")}
              checked={ai} disabled={busy||providerChanged} onChange={e=>{analyze(e.target.checked);chooseOnce(false);}}/>AI 분석으로 보고서 전체 작성</label>}
          {(starting||ai)&&!draft.aiRequested&&board.applied>0&&<label>
            <input type="checkbox" checked={once} disabled={busy||changed} onChange={e=>chooseOnce(e.target.checked)}/>
            현재 반영본만 한 번 분석
          </label>}
          {once?<p id="report-transfer">동의하면 <strong>{draft.aiModel}</strong> 모델에 현재 반영본의 본문·표 텍스트, 취합명, 기한, 기준 시각, 이번 보고 지침과 집계 수치를 보냅니다. 이전 원고는 보내지 않습니다. 실패 시 같은 반영본으로 자동 복구를 시도합니다. 다음 제출부터는 자동 집계가 유지됩니다.</p>:<>
          <p>기관 자료가 반영될 때마다 AI가 주요 결과와 차이, 후속 조치를 정리합니다.</p>
          <p id="report-transfer">동의하면 <strong>{draft.aiModel}</strong> 모델에 <strong>현재와 이후 반영본의 본문·표 텍스트 전체</strong>와 취합명, 기한, 기준 시각, 보고 지침, 집계 수치를 보냅니다.</p>
          <p id="report-history-transfer">갱신할 때는 이전 AI 원고와 변경 전 수치·사업명도 보냅니다. 직접 고친 문장은 보내지 않고 유지합니다.</p></>}
          {draft.aiEditor&&<p id="report-editor">2차 편집에는 <strong>{draft.aiEditor}</strong>를 사용합니다. 보고 지침과 작성된 초안을 보내며 초안에 제출 내용이 포함될 수 있습니다. 제출 원문과 이전 대화는 따로 보내지 않습니다.</p>}
          <p id="report-privacy">전송이 차단되거나 허용을 철회한 파일, 인식한 연락처 등은 제외합니다. 글에 개인정보가 남아 있을 수 있습니다. 이미지 속 글자는 읽지 않습니다.</p>
        </div>:!staleModel&&<p>현재 사용할 수 있는 AI 모델이 없습니다. 자동 집계는 그대로 이용할 수 있습니다.</p>}
        <details open={!starting||!!draft.instruction} className="report-optional">
          <summary>보고서에서 강조할 내용 (선택)</summary>
          <textarea aria-label="보고 지침" value={instruction} rows={2} disabled={busy||copying}
            placeholder="시간 절감 효과를 중심으로 작성해 주세요." onChange={e=>guide(e.target.value)}/>
        </details>
        <small>{once?"이번 보고 지침은 저장된 지침을 바꾸지 않습니다.":starting?"창을 닫으면 AI로 보내지 않고 자동 집계만 사용합니다. 보고 지침에서 나중에 변경할 수 있습니다.":
          "입력한 지침은 이 취합의 보고서를 갱신할 때마다 적용됩니다."}</small>
      </>}
    </div>
    <div className="report-footer">
      {changed&&<div role="alert">{providerChanged?"AI 연결이 변경되었습니다. ":"새 버전이 도착했습니다. "}{canRebase?"입력한 문장을 유지하며 새 버전을 확인할 수 있습니다.":"새 버전에서 빠진 문장이 있습니다. 필요한 입력을 복사한 뒤 다시 불러오세요."}
        <button className="secondary" disabled={busy||report.status==="pending"} onClick={reload}>새 버전 불러오기</button>
      </div>}
      {invalid&&<div role="alert">각 문장은 한 줄로 입력하세요. 조사 개요만 비워 둘 수 있습니다.</div>}
      {error&&<div role="alert">{error}</div>}
      <div className="collection-tools">
        {editing&&item&&<button className="secondary" onClick={()=>props.view({
          source:item.source,filename:board.title+"_보고서.hwpx",title:board.title+" · 보고서",report:scope(item,board.total,draft)
        })}>저장본 열기</button>}
        {editing&&item&&!item.confirmed&&draft.status==="ready"&&isCurrentReport(board)&&
          <button className="secondary" disabled={blocked||dirty||copying} onClick={()=>void action("confirm")}>현재 버전 확정</button>}
        {starting?<>
          <button className="secondary" disabled={dirty?blocked:busy}
            onClick={()=>dirty?void action("save",undefined,false):close()}>자동 집계만 사용</button>
          {draft.aiModel&&<button className="primary" disabled={blocked}
            aria-describedby="report-transfer report-history-transfer report-privacy"
            onClick={()=>void action("save",undefined,true)}>{busy?"저장 중…":once?"동의하고 한 번 작성":"동의하고 AI 작성"}</button>}
        </>:<button className="primary" disabled={(!dirty&&!staleModel)||blocked||invalid||copying||warnings.size>0} onClick={()=>void action("save")}>
          {busy?"저장 중…":editing?"수정 저장":activating?(once?"동의하고 한 번 작성":"동의하고 AI 작성"):(!editing&&draft.aiRequested&&!ai)?"자동 집계로 전환":"지침 저장"}
        </button>}
      </div>
    </div>
  </Modal>;
}
