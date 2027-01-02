import {SpeechTime} from "./SpeechTime";
import {useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import type {Doc, Turn} from "./chatTypes";
import {sourceLocation} from "./citationDisplay";
import {answerView} from "./citations";
import {ConnectorSources, type ConnectorPick} from "./ConnectorSources";
import {explain} from "./editorErrors";
import type {MarketFields} from "./MarketFields";
import {Body} from "./messages";
import type {HostAccess} from "./onedit";
import {roles, type Attachment, type Fields, type MaterialFiles, type Skill} from "./PersonalSkills";
import type {SelectedTurn} from "./SkillSources";
import {chatModelLabel,type ModelInfo} from "./site";
import {StudioCitation} from "./StudioHistory";
import {Icon} from "./ui";
import {workspaceTitle} from "./workspace";
import "./skillTrial.css";

export type TrialAnswer = {chat:string; turn:Turn; template?:import("./onedit").TemplateFile};
type TrialInput = {question:string; attachments:{id:string;name:string}[]; compare:boolean};
type Result = TrialInput & Pick<MarketFields,"documentStyle"> & {model:string; prompt:string; links?:string; control?:TrialAnswer; answer?:TrialAnswer;
  connection?:MarketFields["connection"]};
export type Trial = TrialInput & {result?:Result;previous?:Result;replay?:{chat:string;id:string}};
export const blankTrial:Trial = {question:"", attachments:[], compare:false};

type Props = {
  model:string; models:ModelInfo[]; setModel:(model:string)=>void;
  auth:HostAccess; account:string; workspace:string; connection?:MarketFields["connection"];
  selectedSource?:ConnectorPick; selectSource:(pick?:ConnectorPick)=>void;
  fields:Fields & Pick<MarketFields,"documentStyle">; turns:SelectedTurn[]; files:MaterialFiles; trial:Trial; update:(value:Trial)=>void;
  linked:Attachment[]; original?:Skill; materialsBlocked:boolean;
  run:(text:string, files:string[], spec:{studio:"control"}|{studio:"test";prompt:string;documentStyle?:MarketFields["documentStyle"];connection?:MarketFields["connection"];
    existing?:{key:string;sha256:string};attachments?:{source:string;role:Attachment["role"]}[]}, connector?:string)=>Promise<TrialAnswer>;
  open:(answer:TrialAnswer)=>void; locked:boolean; cancel:()=>void; busy:boolean;
};

function TrialOutput({auth,answer, title, open, disabled, result}:{
  auth:HostAccess; answer:TrialAnswer; title:string; open:Props["open"]; disabled:boolean; result:Result;
}) {
  const {turn}=answer;
  const {body, broken}=answerView(turn.answer,turn.refs.length);
  const materials=turn.receipts?.find(r=>r.writingSkill?.materials)?.writingSkill?.materials;
  const localRefs=turn.refs.flatMap((ref,i)=>ref.source.startsWith("C.")?[]:[{ref,number:i+1}]);
  return <article className="trial-answer" aria-label={title}>
    <div className="trial-row">
      <b>{title}</b>
      <button type="button" className="secondary" disabled={disabled} onClick={()=>open(answer)}>
        <Icon name="editor" size={15}/>온편집에서 열기
      </button>
    </div>
    {result.connection && <StudioCitation key={turn.id} auth={auth} turn={turn}/>}
    <SpeechTime turn={turn}/>
    <Body text={body}/>
    {materials && (materials.length?<details className="trial-materials">
      <summary>스킬 자료 · {materials.length}개 구간</summary>
      {materials.map((m,i)=><p key={i}><b>{m.name}</b> · {roles[m.role]} · {sourceLocation(m.location)}<br/>{m.excerpt}</p>)}
    </details>:<small>전달된 스킬 자료 구간이 없습니다.</small>)}
    {broken && <small>확인할 수 없는 인용 표시가 있습니다.</small>}
    {!!localRefs.length && <details>
      <summary>참조 구간 {localRefs.length}개</summary>
      {localRefs.map(({ref,number})=><p key={number}>[S{number}] {ref.title} · {ref.location}<br/>{ref.excerpt}</p>)}
    </details>}
  </article>;
}

export function SkillTrial({model,models,setModel,fields,turns,files,trial,linked,original,materialsBlocked,update,run,open,locked,cancel,busy,
    auth,account,workspace,connection,selectedSource,selectSource}:Props) {
  const {question,attachments,compare,result,previous,replay}=trial;
  const [search,showSearch]=useState(false);
  const source=connection && selectedSource?.id===connection.id?selectedSource:undefined;
  const priorRef=(result?.answer??result?.control)?.turn.refs.find(ref=>ref.source.startsWith("C."));
  const [compareLast,showLast]=useState(false);
  const [wide,widen]=useState(false);
  const accepted=replay && (turns.find(t=>t.chat===replay.chat && t.role==="final")
    ?? turns.find(t=>t.chat===replay.chat && t.id===replay.id && t.role==="both"));
  const links=JSON.stringify(linked.map(a=>[a.source??a.original??a.id,a.role,a.available!==false]));
  const [error,setError]=useState("");
  const [phase,setPhase]=useState("");
  const stopped=useRef(false);
  const results=useRef<HTMLDivElement>(null);
  const revealAnswer=useRef(false);
  useEffect(()=>{
    if(revealAnswer.current && result?.answer){
      revealAnswer.current=false;
      results.current?.scrollIntoView({block:"start"});
    }
  },[result?.answer]);
  const picker=useRef<HTMLInputElement>(null);
  const input=useRef<HTMLTextAreaElement>(null);
  useEffect(()=>()=>{stopped.current=true;},[]);

  const current=models.find(m=>m.id===model);
  const requests=turns.filter(t=>t.role!=="final" && t.question.trim());
  const options=files.library.filter(d=>(d.approved||d.pending) && !attachments.some(a=>a.id===d.id));
  const edition=(d:Doc)=>d.name+" · "+workspaceTitle(files.spaces,d.workspace)+" · v"+d.version+(d.status==="partial"?" · 일부 추출":"");
  const selected=attachments.map(a=>files.library.find(d=>d.id===a.id));
  const blocked=selected.some(d=>!d?.approved);
  const disabled=locked || busy || files.pending || !!phase;
  const prompt=fields.prompt.trim();
  const changed=result && (result.documentStyle!==fields.documentStyle || result.model!==model || result.prompt!==prompt || result.question!==question.trim()
    || result.connection?.id!==connection?.id || result.connection?.purpose!==connection?.purpose
    || result.connection?.required!==connection?.required || priorRef?.version!==source?.version
    || source && (!priorRef?.source.startsWith("C."+source.id+"."+source.revision+".") || priorRef.title!==source.name+" · "+source.title)
    || (result.links??"[]")!==links || result.compare!==compare || result.attachments.length!==attachments.length
    || result.attachments.some((a,i)=>a.id!==attachments[i].id));

  function change(patch:Partial<Trial>) {
    setError("");
    update({...trial,...patch});
  }

  async function upload(file:File) {
    setPhase("시험 자료를 올리는 중");
    setError("");
    try {
      const id=await files.keep(file);
      if(attachments.some(a=>a.id===id))throw Error("이미 선택한 시험 자료입니다.");
      change({attachments:[...attachments,{id,name:file.name}]});
    } catch(e) { setError(explain(e)); }
    finally { setPhase(""); }
  }

  async function execute() {
    // Freeze one input. Only explicitly linked materials travel with the skill, never replay answers or source chats.
    const snapshot={question:question.trim(),attachments,compare,model,prompt,links,connection,documentStyle:fields.documentStyle};
    const last=result?.answer?result:previous;
    const binding={
      existing:original && {key:original.key,sha256:original.sha256},
      attachments:linked.flatMap(a=>a.source?[{source:a.source,role:a.role}]:[]),
    };
    const ids=attachments.map(a=>a.id);
    setError("");
    stopped.current=false;
    try {
      let control:TrialAnswer|undefined;
      if(compare) {
        setPhase("1/2 · 스킬 없이 답변 작성 중");
        control=await run(snapshot.question,[...ids],{studio:"control"},source?.token);
        if(stopped.current)return;
        change({previous:last,result:{...snapshot,control}});
      }
      setPhase((compare?"2/2 · ":"")+"초안으로 답변 작성 중");
      const answer=await run(snapshot.question,[...ids],{studio:"test",prompt,documentStyle:fields.documentStyle,connection,...binding},source?.token);
      if(!stopped.current){
        revealAnswer.current=true;
        change({previous:last,result:{...snapshot,control,answer}});
      }
    } catch(e) {
      if(!stopped.current)setError(explain(e));
    } finally { setPhase(""); }
  }

  return <section className={wide && result?"skill-trial wide":"skill-trial"} aria-label="시험 실행">
    <fieldset className="skill-form" disabled={disabled}>
      <div className="trial-row">
        <h3>시험 실행</h3>
        <details className="skill-options">
          <summary>시험 설정 · {chatModelLabel(current)||"모델 선택"}</summary>
        <select aria-label="시험 모델" disabled={!models.length} value={current?.id??""} onChange={e=>setModel(e.target.value)}>
          {!current && <option disabled value="">{models.length?"모델 선택":"AI 연결 대기"}</option>}
          {models.map(m=><option key={m.id} value={m.id}>{chatModelLabel(m)}</option>)}
        </select>
        <label><input type="checkbox" checked={compare} onChange={e=>change({compare:e.target.checked})}/>
          적용 전후 비교 · 같은 입력으로 두 번 실행</label>
        </details>
      </div>
      <div className="trial-row">
        <b>시험 질문</b>
        {(question || attachments.length>0 || source) && <button type="button" className="trial-reset"
          onClick={()=>{selectSource();change({question:"",attachments:[],replay:undefined});input.current?.focus();}}>새 소재로 시작</button>}
      </div>
      {!!requests.length && <select value="" aria-label="기존 업무 재현" onChange={e=>{
        const request=requests.find(t=>t.id===e.target.value);
        if(request){change({question:request.question,replay:{chat:request.chat,id:request.id}});input.current?.focus();}
      }}>
        <option value="">기존 업무 재현 · 질문만 가져오기</option>
        {requests.map(t=><option value={t.id} key={t.id}>{t.label} · {t.question.slice(0,80)}</option>)}
      </select>}
      {accepted?.answer && <details>
        <summary>{accepted.role==="final"?"채택 답변":"원래 답변"} 대조 · 모델 전송 제외</summary>
        <Body text={accepted.answer}/>
      </details>}
      <textarea aria-label="시험 질문" ref={input} value={question}
        placeholder="새 소재로 시험할 질문을 입력하세요." onChange={e=>change({question:e.target.value})}/>
      <div className="trial-files">
        <select aria-label="시험 자료 선택" value="" onChange={e=>{
          const doc=options.find(d=>d.id===e.target.value);
          if(doc)change({attachments:[...attachments,{id:doc.id,name:doc.name}]});
        }}>
          <option value="">업무공간에서 시험 자료 선택</option>
          {options.map(d=><option key={d.id} value={d.id}>{edition(d)}</option>)}
        </select>
        <input type="file" aria-label="시험 자료 첨부" hidden ref={picker} onChange={e=>{
          const file=e.target.files?.[0];e.target.value="";if(file)void upload(file);
        }}/>
        <button type="button" className="secondary" onClick={()=>picker.current?.click()}>
          <Icon name="clip" size={16}/>파일 올리기
        </button>
      </div>
      {attachments.map(({id,name},i)=>{
        const doc=selected[i];
        return <div key={id} className="trial-file">
          <span>{doc?edition(doc):name+" · 사용 불가"}</span>
          <button type="button" className="icon-btn" aria-label={name+" 시험에서 제외"}
            onClick={()=>change({attachments:attachments.filter(a=>a.id!==id)})}><Icon name="cross" size={16}/></button>
          {doc?.pending && <button type="button" className="secondary"
            onClick={()=>void files.permit(id,true).catch(e=>setError(explain(e)))}>이 파일 모델 전송 허용</button>}
        </div>;
      })}
      {!!linked.length && <div className="trial-links">
        <b>적용할 때 검색하는 스킬 자료</b>
        {linked.map((a,i)=><span key={i}>{a.name} · {roles[a.role]}{a.available===false?" · 사용 불가":""}</span>)}
      </div>}
      {connection && <div className="trial-links">
        <div className="trial-row">
          <b>외부 자료원 · {connection.required?"필수":"선택"}</b>
          <button type="button" className="secondary" disabled={!current} onClick={()=>showSearch(true)}>
            <Icon name="search" size={15}/>{source?"다시 검색":"자료원 검색"}
          </button>
        </div>
        <span>{connection.purpose || "조회 목적을 입력하세요."}</span>
        {source?<div className="trial-file">
          <span>{source.name} · {source.title}<br/>버전 {source.version}</span>
          <button type="button" className="icon-btn" aria-label="조회 자료 제외" onClick={()=>selectSource()}>
            <Icon name="cross" size={16}/>
          </button>
        </div>:<small>{connection.required
          ? (priorRef?"다시 시험하려면 검색 결과를 새로 선택하세요.":"시험하려면 검색 결과 하나를 선택하세요.")
          : "선택하지 않으면 외부 조회 자료 없이 시험합니다."}</small>}
        {source && <small>시험할 때 선택한 자료를 모델에 보냅니다. 비교할 때는 두 실행에 같은 버전을 사용합니다.</small>}
      </div>}
      <small><b>시험 범위</b> · 두 실행에 같은 질문과 시험 파일을 보냅니다. 적용할 때 지침과 연결 자료의 관련 구간을 더합니다.
        원대화·채택 답변·개인 기억은 자동으로 보내지 않습니다. 올린 파일은 업무공간에 남습니다.</small>
      <small>일반 대화에서는 허용한 검색과 개인화가 적용되어 결과가 달라질 수 있습니다.</small>
      <div className="trial-row">
        {compare && <small>적용 전후 비교 · 두 번 실행</small>}
        <button type="button" className="primary" onClick={()=>void execute()}
          disabled={!current || !question.trim() || !prompt || prompt.length>4000 || blocked || materialsBlocked
            || !!connection && (!connection.purpose || (connection.required && !source))}>
          {result?"다시 시험":"시험 실행"}
        </button>
      </div>
      {question.trim() && !prompt && <small>시험할 지침을 먼저 작성하세요.</small>}
      {materialsBlocked && <small role="alert">연결한 자료의 사용 권한을 확인하세요.</small>}
      {blocked && <small role="alert">시험 자료의 전송을 허용하거나 사용할 수 없는 파일을 제외하세요.</small>}
    </fieldset>
    {search && connection && createPortal(<ConnectorSources account={account} model={model} workspace={workspace}
      onlyId={connection.id} close={()=>showSearch(false)} pick={pick=>{setError("");selectSource(pick);}}/>,document.body)}
    {phase && <div className="trial-row">
      <span role="status">{phase}</span>
      {busy && <button type="button" className="secondary" onClick={()=>{
        stopped.current=true;cancel();setError("시험을 중지했습니다.");
      }}>중지</button>}
    </div>}
    {error && <span role="alert">{error}</span>}
    {result && <>
      <div className="trial-row" ref={results}>
        <b>시험 결과 · {chatModelLabel(models.find(m=>m.id===result.model))||"이전 모델"}</b>
        <button type="button" className="secondary trial-wide" aria-pressed={wide} onClick={()=>{
          widen(!wide);
          requestAnimationFrame(()=>results.current?.scrollIntoView({block:"start"}));
        }}>{wide?"편집 함께 보기":"결과 넓게 보기"}</button>
        {!phase && !result.answer && <small>스킬 미적용 답변만 생성되었습니다.</small>}
        {changed && <small className="trial-stale" role="status">지침 또는 시험 조건이 바뀌었습니다. 다시 시험하세요.</small>}
      </div>
      <details>
        <summary>실행 당시 입력 보기</summary>
        <p>{result.question}</p>
        {result.attachments.map(a=><p key={a.id}>{a.name}</p>)}
        {priorRef && <p>{priorRef.title} · 버전 {priorRef.version}</p>}
        {result.answer && <p><b>적용 지침</b><br/>{result.prompt}</p>}
      </details>
      {previous?.answer && result.answer && <div className="trial-row">
        <button type="button" className="secondary" onClick={()=>showLast(!compareLast)}>
          {compareLast?result.control?"적용 전후 비교":"최근 결과만 보기":"직전 결과와 비교"}
        </button>
        {compareLast && <details>
          <summary>직전 조건과 지침 보기</summary>
          <p>{previous.model} · {previous.question}</p>
          {previous.attachments.map(a=><p key={a.id}>{a.name}</p>)}
          <p>{previous.prompt}</p>
        </details>}
      </div>}
      <div className="trial-results">
        {compareLast && previous?.answer && result.answer?
          <TrialOutput auth={auth} result={previous} title="직전 적용" answer={previous.answer} disabled={disabled} open={open}/>:
          result.control && <TrialOutput auth={auth} result={result} title="스킬 미적용" answer={result.control} disabled={disabled} open={open}/>}
        {result.answer && <TrialOutput auth={auth} result={result} title="초안 적용" answer={result.answer} disabled={disabled} open={open}/>}
      </div>
    </>}
  </section>;
}
