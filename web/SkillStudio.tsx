import {useEffect, useRef, useState} from "react";
import type {Chat} from "./chatTypes";
import {composerDrafts} from "./composerDraft";
import {explain, type HostAccess} from "./onedit";
import {audiences, blockedFiles, roles, saveSkill, SkillMaterials, validFields,
  type Attachment, type PersonalSummary, type Skill} from "./PersonalSkills";
import {initial, parseDraft, ruleText, type Draft} from "./skillDraft";
import {selectedPart, SkillReview, type TurnPin} from "./SkillReview";
import {SkillSources, type SelectedTurn} from "./SkillSources";
import {SkillTrial, blankTrial, type Trial, type TrialAnswer} from "./SkillTrial";
import type {ModelInfo} from "./site";
import {studioRun, getStudioData} from "./studioRun";
import {Icon, Modal} from "./ui";
import type {WritingFiles} from "./WritingSkills";
import "./skillStudio.css";

export type StudioOptions={model:string; models:ModelInfo[];account:string};
type Props={auth:HostAccess;files:WritingFiles;options:StudioOptions;catalog:(SkillPin & {owned?:boolean})[];
  original?:Skill;back:()=>void;saved:(s:Skill)=>void;openTrial:(a:TrialAnswer)=>void};
type SkillPin=Pick<PersonalSummary,"key"|"sha256"|"title">;
const pin=({key,sha256,title}:SkillPin)=>({key,sha256,title});
const turnPin=({chat,id,role}:SelectedTurn)=>({chat,id,role});
type AnswerLink={chat:string;id:string};
type SavedResult=Omit<NonNullable<Trial["result"]>,"answer"|"control"> & {answer?:AnswerLink;control?:AnswerLink};
const link=(a?:TrialAnswer)=>a && {chat:a.chat,id:a.turn.id};
type Material=Attachment & {linked?:boolean};
type Snapshot={base?:string;model:string;trialModel:string;request:string;materials:Material[];skills:SkillPin[];
  turns:TurnPin[];draft:Draft;trial:Omit<Trial,"result">;result?:SavedResult};
type Task="create"|"trial"|"saving"|"loading";

export function SkillStudio({auth,files,options,catalog,original,back,saved,openTrial}:Props) {
  const {models,account}=options;
  const [model,choose]=useState(models.find(m=>m.id===options.model)?.id??models[0]?.id??"");
  const [trialModel,chooseTrial]=useState(model);
  const [request,describe]=useState("");
  const [turns,select]=useState<SelectedTurn[]>([]);
  const [skills,include]=useState<SkillPin[]>(original?[pin(original)]:[]);
  const [materials,attach]=useState<Material[]>([]);
  const [draft,edit]=useState(()=>initial(original));
  const [trial,test]=useState<Trial>(blankTrial);
  const [task,working]=useState<Task>();
  const [error,issue]=useState("");
  const [notice,notify]=useState("");
  const [dirty,touched]=useState(false);
  const [expand,setExpand]=useState(!original);
  const review=useRef<HTMLHeadingElement>(null);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  const storage=composerDrafts(account);
  const slot="skill:"+(original?.key??"new");
  const [pending,setPending]=useState(()=>!!storage.read(slot));
  const checkpointOpen=useRef(false);
  const locked=!!task || files.pending;
  const allowed={...files,library:files.library.filter(d=>!d.workspace || d.workspace===files.workspace.trim().toLowerCase())};
  const initialPrompt=original?.prompt??"";
  const fields={title:draft.title,description:draft.description,
    prompt:draft.rules.map(ruleText).join("\n").trim()};
  const linked=original?.attachments??materials.filter(m=>m.linked);
  const blocked=blockedFiles(allowed,linked);
  const canGenerate=!!(request.trim() || materials.length || turns.length || skills.length)
    && !!model && !blockedFiles(allowed,materials);
  const changed=()=>{touched(true);notify("");issue("");};
  const leave=()=>{if(!locked && (!dirty || confirm("임시저장하지 않은 변경 사항을 버리고 나갈까요?")))back();};
  async function perform(kind:Task,work:()=>Promise<void>) {
    if(locked)return;
    working(kind);issue("");notify("");
    try{await work();}catch(e){issue(explain(e));}finally{working(undefined);}
  }
  async function run(text:string,ids:string[],spec:{studio:string}) {
    const controller=new AbortController();
    active.current=controller;
    working(spec.studio==="create"?"create":"trial");
    try{return await studioRun(auth,spec.studio==="create"?model:trialModel,files.workspace,text,ids,spec,controller.signal);}
    finally{active.current=null;working(undefined);}
  }
  function generate(){
    if((fields.prompt!==initialPrompt || fields.title!==(original?.title??"") || fields.description!==(original?.description??""))
      && !confirm("현재 편집 내용을 새 초안으로 바꿀까요? 임시저장한 내용은 유지됩니다."))return;
    void perform("create",async()=>{
      const sources:Draft["sources"]={};
      if(request.trim())sources.P1={type:"direct",text:request.trim()};
      turns.forEach((t,i)=>{sources["T"+(i+1)]={type:"turn",...turnPin(t)};});
      materials.forEach((d,i)=>{sources["D"+(i+1)]={type:"file",id:d.source!,name:d.name};});
      skills.forEach((s,i)=>{sources["S"+(i+1)]={type:"skill",...pin(s)};});
      const spec={studio:"create",turns:turns.map(turnPin),skills:skills.map(({key,sha256})=>({key,sha256})),
        roles:materials.map(d=>d.role)};
      const result=await run(request.trim()||"선택한 자료로 스킬 초안을 작성해 주세요.",materials.map(d=>d.source!),spec);
      edit(parseDraft(result.turn.answer,sources,original));
      changed();setExpand(false);
      requestAnimationFrame(()=>review.current?.focus());
    });
  }

  // Account-scoped, tab-only checkpoints use the same logout cleanup as the
  // composer. Re-read source messages under current grants, never cache a chat.
  function checkpoint(){
    if(pending && !checkpointOpen.current && !confirm("이 탭에 남아 있는 다른 임시저장본을 덮어쓸까요?"))return false;
    const {question,attachments,compare,result}=trial;
    const snapshot:Snapshot={base:original?.sha256,model,trialModel,request,materials,skills,turns:turns.map(turnPin),
      draft,trial:{question,attachments,compare},
      result:result && {...result,answer:link(result.answer),control:link(result.control)}};
    const json=JSON.stringify(snapshot);
    storage.write(slot,json);
    if(storage.read(slot)!==json){issue("이 탭에 임시저장하지 못했습니다. 브라우저 저장 공간을 확인하세요.");return false;}
    checkpointOpen.current=true;
    setPending(true);touched(false);issue("");notify("이 탭에 임시저장했습니다.");
    return true;
  }
  async function restore(){
    if(dirty && !confirm("지금 편집한 내용을 임시저장본으로 바꿀까요?"))return;
    const s:Snapshot=JSON.parse(storage.read(slot));
    if(s.base!==original?.sha256)throw Error("임시저장한 뒤 원본이 바뀌었습니다. 최신 스킬을 확인하세요.");
    const chats=new Map<string,Chat>();
    const parts:SelectedTurn[]=[];
    for(const t of s.turns){
      try{
        if(!chats.has(t.chat))chats.set(t.chat,await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(t.chat)));
        parts.push(selectedPart(chats.get(t.chat)!,t));
      }catch{ /* Keep the reviewed text if a source was withdrawn. */ }
    }
    async function readAnswer(ref?:AnswerLink){
      if(!ref)return;
      try{
        const chat=await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(ref.chat));
        const turn=chat.turns.find(t=>t.id===ref.id && t.status==="completed");
        if(turn)return {chat:chat.id,turn};
      }catch{ /* A removed result must not prevent recovery of the editable text. */ }
    }
    const answer=await readAnswer(s.result?.answer),control=await readAnswer(s.result?.control);
    test({...s.trial,result:s.result && (answer || control)?{...s.result,answer,control}:undefined});
    checkpointOpen.current=true;
    if(models.some(m=>m.id===s.model))choose(s.model);
    if(models.some(m=>m.id===s.trialModel))chooseTrial(s.trialModel);
    select(parts);include(s.skills);attach(s.materials);describe(s.request);edit(s.draft);
    touched(false);setExpand(false);
    const missing=parts.length!==s.turns.length || (s.result?.answer && !answer) || (s.result?.control && !control);
    notify(missing?"열 수 없는 원본 대화나 시험 결과는 제외했습니다.":"임시저장본을 불러왔습니다.");
  }
  async function save(){
    const skill=await saveSkill(auth,fields,linked,original,original?.emails);
    if(checkpointOpen.current)storage.write(slot,"");
    saved(skill);
  }
  const cancel=()=>active.current?.abort();
  return <Modal title={original?"스킬 만들기 · 내 스킬 편집":"스킬 만들기"} variant="skill-studio" close={leave}>
    <div className="studio-columns">
      <div className="studio-edit">
        <details open={expand} onToggle={e=>setExpand(e.currentTarget.open)} className="studio-setup">
          <summary>초안 자료{turns.length+skills.length+materials.length>0 && " · "+(turns.length+skills.length+materials.length)+"개 항목"}</summary>
          <fieldset disabled={locked} className="skill-form">
            <label>만들 스킬 설명<textarea data-initial-focus rows={3} value={request}
              placeholder="반복할 업무와 꼭 지킬 원칙을 적거나 아래에서 자료를 선택하세요."
              onChange={e=>{describe(e.target.value);changed();}}/></label>
            <SkillSources auth={auth} selected={turns} disabled={locked} change={v=>{changed();select(v);}}/>
            <div className="studio-materials">
              <SkillMaterials draft files={allowed} attachments={materials}
                update={v=>{changed();attach(v);}} run={fn=>void perform("loading",fn)}/>
            </div>
            <select aria-label="기존 스킬 추가" value="" onChange={e=>{
              const item=catalog.find(s=>s.key===e.target.value);
              if(item){include([...skills,pin(item)]);changed();}
            }}>
              <option value="">기존 스킬 추가 · 지침만 참고</option>
              {catalog.filter(s=>!skills.some(t=>s.key===t.key)).map(s=><option key={s.key} value={s.key}>
                {s.owned===undefined?"내장 스킬":s.owned?"내 스킬":"공유 스킬"} · {s.title}
              </option>)}
            </select>
            {skills.map(s=><div className="studio-line" key={s.key}>
              <span>{s.title}</span><button aria-label={s.title+" 제외"} className="icon-btn"
                onClick={()=>{include(skills.filter(i=>i.key!==s.key));changed();}}><Icon name="cross" size={16}/></button>
            </div>)}
            <div className="studio-line">
              <select aria-label="초안 모델" value={model} onChange={e=>{choose(e.target.value);changed();}}>
                {models.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
              </select>
              <button className="primary" disabled={!canGenerate} onClick={generate}>AI 초안 작성</button>
            </div>
            <small>선택한 모델에 위 자료와 설명을 보냅니다. 초안과 시험 답변은 각각 별도 대화로 남습니다.</small>
          </fieldset>
        </details>
        {task==="create" && <div className="studio-line"><span role="status">초안을 작성하고 있습니다…</span>
          <button className="secondary" onClick={cancel}>중지</button></div>}
        <h3 ref={review} tabIndex={-1}>지침 검토와 편집</h3>
        <p>근거를 확인하고 일회성 조건, 실명, 수치와 철회한 요청은 지워 주세요.</p>
        <fieldset className="skill-form" disabled={locked}>
          <SkillReview draft={draft} fields={fields} original={original} auth={auth}
            change={patch=>{edit({...draft,...patch});changed();}}/>
          {!original && materials.length>0 && <div className="studio-links">
            <b>저장 후에도 참고할 자료</b>
            <small>체크한 파일만 내 스킬에 연결합니다. 시험 자료는 따로 고르세요.</small>
            {materials.map((d,i)=><label key={d.source}>
              <input type="checkbox" checked={!!d.linked} aria-label={d.name+" 연결"} onChange={e=>{
                attach(materials.map((m,n)=>n===i?{...m,linked:e.target.checked}:m));changed();
              }}/>{d.name} · {roles[d.role]}</label>)}
            {blocked && <small role="alert">연결할 자료의 모델 전송을 허용하거나 선택을 해제하세요.</small>}
          </div>}
        </fieldset>
      </div>
      <div className="studio-test">
        <SkillTrial model={trialModel} models={models} setModel={v=>{chooseTrial(v);changed();}} turns={turns}
          fields={fields} files={allowed} trial={trial} update={v=>{test(v);changed();}}
          run={run} open={answer=>{if(checkpoint())openTrial(answer);}} locked={!!task && task!=="trial"} cancel={cancel} busy={task==="trial"}/>
      </div>
    </div>
    <footer className="studio-actions">
      <div className="studio-line">
        <small>{original?audiences[original.audience]+" · 참고 자료 "+original.attachments.length+"개 유지"+
          (original.audience!=="private"?" · 저장하면 공유 대상에게 변경 내용이 보입니다.":""):
          "나만 사용 · 참고 자료 "+linked.length+"개 연결 · 저장 후 수정에서 공유 대상을 선택하세요."}</small>
        {error?<span role="alert">{error}</span>:notice?<span role="status">{notice}</span>:null}
      </div>
      <div className="studio-line">
        <button className="writing-back" disabled={locked} onClick={leave}><Icon name="arrow" size={14}/>스킬 목록</button>
        <div className="studio-buttons">
          {pending && <button className="secondary" disabled={locked} onClick={()=>void perform("loading",restore)}>임시저장 불러오기</button>}
          <button className="secondary" disabled={locked} onClick={checkpoint}>임시저장</button>
          <button className="primary" disabled={locked || blocked || !validFields(fields)} onClick={()=>void perform("saving",save)}>
            {original?"변경 사항 저장":"내 스킬로 저장"}</button>
        </div>
      </div>
    </footer>
  </Modal>;
}
