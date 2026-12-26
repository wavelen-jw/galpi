import {useEffect, useRef, useState} from "react";
import type {Doc, Turn} from "./chatTypes";
import {answerView} from "./citations";
import {explain} from "./editorErrors";
import {Body} from "./messages";
import type {Fields, MaterialFiles} from "./PersonalSkills";
import type {SelectedTurn} from "./SkillSources";
import type {ModelInfo} from "./site";
import {Icon} from "./ui";
import {workspaceTitle} from "./workspace";
import "./skillTrial.css";

export type TrialAnswer = {chat:string; turn:Turn};
type TrialInput = {question:string; attachments:{id:string;name:string}[]; compare:boolean};
type Result = TrialInput & {model:string; prompt:string; control?:TrialAnswer; answer?:TrialAnswer};
export type Trial = TrialInput & {result?:Result};
export const blankTrial:Trial = {question:"", attachments:[], compare:false};

type Props = {
  model:string; models:ModelInfo[]; setModel:(model:string)=>void;
  fields:Fields; turns:SelectedTurn[]; files:MaterialFiles; trial:Trial; update:(value:Trial)=>void;
  run:(text:string, files:string[], spec:{studio:"control"}|{studio:"test";prompt:string})=>Promise<TrialAnswer>;
  open:(answer:TrialAnswer)=>void; locked:boolean; cancel:()=>void; busy:boolean;
};

function TrialOutput({answer, title, open, disabled}:{
  answer:TrialAnswer; title:string; open:Props["open"]; disabled:boolean;
}) {
  const {turn}=answer;
  const {body, broken}=answerView(turn.answer,turn.refs.length);
  return <article className="trial-answer" aria-label={title}>
    <div className="trial-row">
      <b>{title}</b>
      <button type="button" className="secondary" disabled={disabled} onClick={()=>open(answer)}>
        <Icon name="editor" size={15}/>온편집에서 열기
      </button>
    </div>
    <Body text={body}/>
    {broken && <small>확인할 수 없는 인용 표시가 있습니다.</small>}
    {!!turn.refs.length && <details>
      <summary>참조 구간 {turn.refs.length}개</summary>
      {turn.refs.map((ref,i)=><p key={i}>[S{i+1}] {ref.title} · {ref.location}<br/>{ref.excerpt}</p>)}
    </details>}
  </article>;
}

export function SkillTrial({model,models,setModel,fields,turns,files,trial,update,run,open,locked,cancel,busy}:Props) {
  const {question,attachments,compare,result}=trial;
  const [error,setError]=useState("");
  const [phase,setPhase]=useState("");
  const stopped=useRef(false);
  const results=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(result?.answer)results.current?.scrollIntoView({block:"start"});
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
  const changed=result && (result.model!==model || result.prompt!==prompt || result.question!==question.trim()
    || result.compare!==compare || result.attachments.length!==attachments.length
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
    // Freeze one input. Never pass the source turns, authoring files or a previous answer to either call.
    const snapshot={question:question.trim(),attachments,compare,model,prompt};
    const ids=attachments.map(a=>a.id);
    setError("");
    stopped.current=false;
    try {
      let control:TrialAnswer|undefined;
      if(compare) {
        setPhase("1/2 · 스킬 없이 답변 작성 중");
        control=await run(snapshot.question,[...ids],{studio:"control"});
        if(stopped.current)return;
        change({result:{...snapshot,control}});
      }
      setPhase((compare?"2/2 · ":"")+"초안으로 답변 작성 중");
      const answer=await run(snapshot.question,[...ids],{studio:"test",prompt});
      if(!stopped.current)change({result:{...snapshot,control,answer}});
    } catch(e) {
      if(!stopped.current)setError(explain(e));
    } finally { setPhase(""); }
  }

  return <section className="skill-trial" aria-label="시험 실행">
    <fieldset className="skill-form" disabled={disabled}>
      <div className="trial-row">
        <h3>시험 실행</h3>
        <select aria-label="시험 모델" value={current?.id??""} onChange={e=>setModel(e.target.value)}>
          {!current && <option disabled value="">모델 선택</option>}
          {models.map(m=><option key={m.id} value={m.id}>{m.name} · {m.service}</option>)}
        </select>
      </div>
      <div className="trial-row">
        <b>시험 질문</b>
        {(question || attachments.length>0) && <button type="button" className="trial-reset"
          onClick={()=>{change({question:"",attachments:[]});input.current?.focus();}}>새 소재로 시작</button>}
      </div>
      {!!requests.length && <select value="" aria-label="기존 업무 재현" onChange={e=>{
        const request=requests.find(t=>t.id===e.target.value);
        if(request){change({question:request.question});input.current?.focus();}
      }}>
        <option value="">기존 업무 재현 · 질문만 가져오기</option>
        {requests.map(t=><option value={t.id} key={t.id}>{t.label} · {t.question.slice(0,80)}</option>)}
      </select>}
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
        <input type="file" hidden ref={picker} onChange={e=>{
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
      <small>선택한 모델에 시험 질문과 시험 자료를 전송하고, 적용할 때만 초안 지침을 더합니다.
        원래 대화와 정답은 자동으로 넣지 않습니다. 결과는 별도 대화로, 올린 파일은 업무공간에 남습니다.</small>
      <div className="trial-row">
        <label><input type="checkbox" checked={compare} onChange={e=>change({compare:e.target.checked})}/>
          적용 전후 비교 · 같은 입력으로 두 번 실행</label>
        <button type="button" className="primary" onClick={()=>void execute()}
          disabled={!current || !question.trim() || !prompt || prompt.length>4000 || blocked}>
          {result?"다시 시험":"시험 실행"}
        </button>
      </div>
      {question.trim() && !prompt && <small>시험할 지침을 먼저 작성하세요.</small>}
      {blocked && <small role="alert">시험 자료의 전송을 허용하거나 사용할 수 없는 파일을 제외하세요.</small>}
    </fieldset>
    {phase && <div className="trial-row">
      <span role="status">{phase}</span>
      {busy && <button type="button" className="secondary" onClick={()=>{
        stopped.current=true;cancel();setError("시험을 중지했습니다.");
      }}>중지</button>}
    </div>}
    {error && <span role="alert">{error}</span>}
    {result && <>
      <div className="trial-row" ref={results}>
        <b>시험 결과 · {models.find(m=>m.id===result.model)?.name??result.model}</b>
        {!phase && !result.answer && <small>스킬 미적용 답변만 생성되었습니다.</small>}
        {changed && <small className="trial-stale" role="status">지침 또는 시험 조건이 바뀌었습니다. 다시 시험하세요.</small>}
      </div>
      <details>
        <summary>실행 당시 입력 보기</summary>
        <p>{result.question}</p>
        {result.attachments.map(a=><p key={a.id}>{a.name}</p>)}
        {result.answer && <p><b>적용 지침</b><br/>{result.prompt}</p>}
      </details>
      <small>온편집에서 열면 현재 초안과 시험 입력을 이 탭에 임시저장합니다.</small>
      <div className="trial-results">
        {result.control && <TrialOutput title="스킬 미적용" answer={result.control} disabled={disabled} open={open}/>}
        {result.answer && <TrialOutput title="초안 적용" answer={result.answer} disabled={disabled} open={open}/>}
      </div>
    </>}
  </section>;
}
