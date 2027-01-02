import {SkillLink} from "./SkillLink";
import {ConfirmDialog, type Confirmation} from "./ConfirmAction";
import {SkillFormHelp} from "./SkillFormHelp";
import {useEffect, useEffectEvent, useRef, useState} from "react";
import type {Chat} from "./chatTypes";
import {composerDrafts} from "./composerDraft";
import type {ConnectorPick} from "./ConnectorSources";
import {MarketEditor, validMarket, normalizedMarket, type MarketFields} from "./MarketFields";
import {explain, hostApi, type HostAccess} from "./onedit";
import {audiences, blockedFiles, MAX_MATERIALS, roles, saveSkill, SkillMaterials, validFields,
  type Attachment, type PersonalSummary, type Skill} from "./PersonalSkills";
import {initial, parseDraft, sections, validReport, ruleText, type Draft} from "./skillDraft";
import {selectedPart, SkillIdentity, SkillReview, type TurnPin} from "./SkillReview";
import {SkillSources, type SelectedTurn} from "./SkillSources";
import {SkillTrial, blankTrial, type Trial, type TrialAnswer} from "./SkillTrial";
import {chatModelLabel,type ModelInfo} from "./site";
import {StudioHistory} from "./StudioHistory";
import {studioRun, getStudioData} from "./studioRun";
import {Icon, Modal} from "./ui";
import type {WritingFiles} from "./WritingSkills";
import type {LayoutMap} from "./layoutProposal";
import {TemplateShelf} from "./TemplateShelf";
import "./skillStudio.css";

export type StudioOptions={model:string; models:ModelInfo[];account:string};
type Props={auth:HostAccess;files:WritingFiles;options:StudioOptions;catalog:PersonalSummary[];
  copyFrom?:PersonalSummary;original?:Skill;close:()=>void;back:()=>void;saved:(s:Skill)=>void;openTrial:(a:TrialAnswer)=>void};
type SkillPin=Pick<PersonalSummary,"key"|"sha256"|"title">;
const pin=({key,sha256,title}:SkillPin)=>({key,sha256,title});
const turnPin=({chat,id,role}:SelectedTurn)=>({chat,id,role});
type AnswerLink={chat:string;id:string};
type SavedResult=Omit<NonNullable<Trial["result"]>,"answer"|"control"> & {answer?:AnswerLink;control?:AnswerLink};
const link=(a?:TrialAnswer)=>a && {chat:a.chat,id:a.turn.id};
type Material=Attachment & {linked?:boolean};
const steps=["기본 정보","작성 지침","시험 실행","최종 확인"];
type Snapshot={step?:number;layoutMap?:LayoutMap;base?:string;model:string;trialModel:string;request:string;materials:Material[];skills:SkillPin[];market?:MarketFields;
  turns:TurnPin[];draft:Draft;trial:Omit<Trial,"result"|"previous">;result?:SavedResult;previous?:SavedResult};
type Book={revision:string;snapshot?:Snapshot;saved?:Snapshot};
const reference=(r:Trial["result"]):SavedResult|undefined=>r && {...r,answer:link(r.answer),control:link(r.control)};
const body=(d:Draft)=>d.rules.map(ruleText).join("\n").trim();
const metadata=(s?:Skill):MarketFields=>({documentStyle:s?.documentStyle,tags:s?.tags,outputType:s?.outputType,connection:s?.connection});
type Task="create"|"trial"|"saving"|"loading";

export function SkillStudio({auth,files,options,catalog,original,copyFrom,close,back,saved,openTrial}:Props) {
  const {models,account}=options;
  const [model,choose]=useState(models.find(m=>m.id===options.model)?.id??models[0]?.id??"");
  const [trialModel,chooseTrial]=useState(()=>models.find(m=>m.id==="luna")?.id??model);
  const starters=catalog.filter(s=>(s.added||s.owned)&&s.documentStyle&&!s.attached&&!s.connection);
  const emptyStages=()=>sections("## 1차 집필\n\n## 2차 편집\n\n## 출력 서식\n");
  const [request,describe]=useState("");
  const [turns,select]=useState<SelectedTurn[]>([]);
  const [skills,include]=useState<SkillPin[]>(original?[pin(original)]:[]);
  const [materials,attach]=useState<Material[]>([]);
  const [draft,edit]=useState(()=>initial(original));
  const savedLayout=useRef<LayoutMap|undefined>(undefined);
  const [layoutUnavailable,warnLayout]=useState(false);
  const [layoutMap,mapLayout]=useState<LayoutMap>();
  const [editing,reviewFile]=useState<string>();
  const [market,setMarket]=useState(()=>metadata(original));
  // A lookup is a temporary grant. Keep it out of draft checkpoints and published skills.
  const [selection,setSelection]=useState<{scope:string; pick:ConnectorPick}>();
  const scope=JSON.stringify([account,trialModel,files.workspace,market.connection?.id]);
  const selected=selection?.scope===scope?selection.pick:undefined;
  const [trial,test]=useState<Trial>(blankTrial);
  const [decision,ask]=useState<Confirmation>();
  const [task,working]=useState<Task>();
  const [error,issue]=useState("");
  const [notice,notify]=useState("");
  const [baseline,setBaseline]=useState<Draft>();
  const [ready,setReady]=useState(false);
  const [dirty,touched]=useState(0);
  const edits=useRef(0);
  const revision=useRef("");
  const queue=useRef(Promise.resolve());
  const recorded=useRef(-1);
  const published=useRef(false);
  // Step zero is the full editor. Only the author's private notebook stores this preference.
  const [step,setStep]=useState(original?0:1);
  const wizard=step>0;
  const selectCopyTitle=useRef(!!copyFrom);
  const returnStep=useRef(1);
  const panel=useRef<HTMLDivElement>(null);
  const [expand,setExpand]=useState(!original);
  const setup=useRef<HTMLElement>(null);
  const review=useRef<HTMLHeadingElement>(null);
  const trialPanel=useRef<HTMLDivElement>(null);
  function jump(target:HTMLElement|null){
    target?.focus({preventScroll:true});
    target?.scrollIntoView({block:"start"});
  }
  useEffect(()=>{
    if(!ready||original)return;
    const node=panel.current;
    if(node)node.scrollTop=0;
    const selector=step===1?"input[required]":step===3?"textarea[aria-label='시험 질문']":"h3";
    const target=wizard?node?.querySelector<HTMLElement>(selector):setup.current;
    target?.focus({preventScroll:true});
    if(step===1 && selectCopyTitle.current && target instanceof HTMLInputElement){
      target.select();
      selectCopyTitle.current=false;
    }
  },[step,ready,original,wizard]);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  const storage=composerDrafts(account);
  const key=original?.key??"new",slot="skill:"+key;
  const locked=!ready || !!task || files.pending;
  const allowed={...files,library:files.library.filter(d=>!d.workspace || d.workspace===files.workspace.trim().toLowerCase())};
  const initialPrompt=original?.prompt??"";
  const fields={...market,title:draft.title,description:draft.description,
    prompt:draft.rules.map(ruleText).join("\n").trim()};
  const staged=market.documentStyle==="public-report";
  const invalidReport=staged&&!validReport(fields.prompt);
  const retained=original?.attachments??[];
  const additions=materials.filter(m=>!retained.some(a=>a.original===m.source));
  const linked=[...retained,...additions.filter(m=>m.linked)];
  const blocked=linked.length>MAX_MATERIALS || blockedFiles(allowed,linked) || linked.some(a=>a.available===false);
  const canGenerate=!!(request.trim() || materials.length || turns.length || skills.length)
    && !!model && !blockedFiles(allowed,materials);
  const changed=()=>{touched(++edits.current);notify("");issue("");};
  function leave(done=back){
    if(task || files.pending)return;
    if(!dirty){done();return;}
    void perform("loading",async()=>{
      try{await checkpoint();}
      catch(e){
        ask({title:"저장하지 않고 나갈까요?",description:explain(e)+" 임시저장하지 못한 변경 내용은 사라집니다.",
          action:"버리고 나가기",danger:true,run:done});
        throw e;
      }
      done();
    });
  }
  async function perform(kind:Task,work:()=>Promise<void>) {
    if(locked)return;
    working(kind);issue("");notify("");
    try{await work();}catch(e){issue(explain(e));}finally{working(undefined);}
  }
  async function run(text:string,ids:string[],spec:{studio:string},connector?:string) {
    const controller=new AbortController();
    active.current=controller;
    working(spec.studio==="create"?"create":"trial");
    try{return await studioRun(auth,spec.studio==="create"?model:trialModel,files.workspace,text,ids,spec,controller.signal,connector);}
    finally{active.current=null;working(undefined);}
  }
  const sources:Draft["sources"]={};
  if(request.trim())sources.P1={type:"direct",text:request.trim()};
  turns.forEach((t,i)=>{sources["T"+(i+1)]={type:"turn",...turnPin(t)};});
  materials.forEach((d,i)=>{sources["D"+(i+1)]={type:"file",id:d.source!,name:d.name};});
  skills.forEach((s,i)=>{sources["S"+(i+1)]={type:"skill",...pin(s)};});
  function generate(){
    if(fields.prompt!==initialPrompt || (!wizard && (fields.title!==(original?.title??"") || fields.description!==(original?.description??"")))){
      ask({title:"AI로 초안을 다시 작성할까요?",description:"새 초안이 완성되면 현재 편집 내용이 바뀝니다. 저장한 스킬은 유지됩니다.",
        action:"다시 작성",run:createDraft});
    }else createDraft();
  }
  function createDraft(){
    void perform("create",async()=>{
      const spec={studio:"create",turns:turns.map(turnPin),skills:skills.map(({key,sha256})=>({key,sha256})),
        roles:materials.map(d=>d.role)};
      const result=await run(request.trim()||"선택한 자료로 스킬 초안을 작성해 주세요.",materials.map(d=>d.source!),spec);
      const next=parseDraft(result.turn.answer,sources,original);
      if(staged){
        const start=draft.rules.findIndex(r=>r.text.startsWith("## 2차 편집\n"));
        const rest=start>=0?draft.rules.slice(start):emptyStages().slice(1);
        next.rules=[{text:"## 1차 집필",refs:[]},...next.rules,...rest];
      }
      edit(wizard?{...next,title:draft.title,description:draft.description}:next);
      changed();setExpand(false);
      requestAnimationFrame(()=>jump(review.current));
    });
  }

  // Serialize writes per mounted editor. The server rejects a stale revision
  // from any other tab, including one that was opened before publication.
  function checkpoint(){
    const {result,previous,...input}=trial;
    const snapshot:Snapshot={step,base:original?.sha256,model,trialModel,request,materials,skills,turns:turns.map(turnPin),
      draft,market,layoutMap,trial:input,result:reference(result),previous:reference(previous)};
    const seq=edits.current;
    const write=queue.current.then(async()=>{
      if(published.current)return;
      if(recorded.current>=seq){
        if(edits.current===seq)notify("임시저장했습니다.");
        return;
      }
      const res=await hostApi<Book>(auth,"studio-checkpoint",{key,revision:revision.current,snapshot});
      revision.current=res.revision;
      recorded.current=seq;
      storage.write(slot,"");
      if(edits.current===seq){touched(0);notify("임시저장했습니다.");}
    });
    queue.current=write.catch(()=>{});
    return write;
  }
  const persist=useEffectEvent(()=>{void checkpoint().catch(e=>issue(explain(e)));});
  useEffect(()=>{
    if(!dirty || !ready || task==="saving")return;
    const timer=window.setTimeout(persist,450);
    const flush=()=>{if(document.hidden)persist();};
    document.addEventListener("visibilitychange",flush);
    window.addEventListener("pagehide",persist);
    return ()=>{
      clearTimeout(timer);
      document.removeEventListener("visibilitychange",flush);
      window.removeEventListener("pagehide",persist);
    };
  },[dirty,ready,task]);

  async function restore(){
    const book=await hostApi<Book>(auth,"studio-load",{key});
    revision.current=book.revision;
    if(copyFrom&&!original){
      const {key,sha256}=copyFrom;
      const seed=await hostApi<MarketFields & Pick<Skill,"title"|"description"|"prompt"> & {
        layoutMap?:LayoutMap;layoutUnavailable?:boolean}>(auth,"studio-load",{key,sha256});
      edit(initial(seed));
      setMarket({tags:seed.tags,outputType:seed.outputType,documentStyle:seed.documentStyle});
      mapLayout(seed.layoutMap);
      warnLayout(!!seed.layoutUnavailable);
      changed();
      return;
    }
    const legacy=!book.snapshot && storage.read(slot);
    const pending=book.snapshot ?? (legacy?JSON.parse(legacy) as Snapshot:undefined);
    savedLayout.current=book.saved?.layoutMap;
    const savedDraft=book.saved?.draft;
    let base=initial(original);
    if(original && savedDraft){
      // An edit in the simple sharing form can rotate the pin or edit a
      // line. Preserve proof only for unchanged instructions in that case.
      base=body(savedDraft)===original.prompt?{...savedDraft,title:original.title,description:original.description}:
        {...base,sources:savedDraft.sources,rules:base.rules.map(r=>savedDraft.rules.find(b=>ruleText(b)===ruleText(r))??r)};
      setBaseline(base);
    }
    const s=pending??book.saved;
    if(!s)return;
    const stale=pending && pending.base!==original?.sha256;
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
    let missing=parts.length!==s.turns.length;
    async function readResult(r?:SavedResult){
      if(!r)return;
      const [answer,control]=await Promise.all([readAnswer(r.answer),readAnswer(r.control)]);
      if((r.answer && !answer) || (r.control && !control))missing=true;
      if(answer || control)return {...r,answer,control};
    }
    const [result,previous]=await Promise.all([readResult(s.result),readResult(s.previous)]);
    mapLayout(s.layoutMap);
    if(!original && pending){
      const restored=pending.step;
      setStep(typeof restored==="number"&&Number.isInteger(restored)&&restored>=0&&restored<=steps.length?restored:0);
    }
    if(pending?.market)setMarket(pending.market);
    test({...s.trial,result,previous});
    if(models.some(m=>m.id===s.model))choose(s.model);
    if(models.some(m=>m.id===s.trialModel))chooseTrial(s.trialModel);
    select(parts);
    include(original?[pin(original),...s.skills.filter(v=>v.key!==original.key)]:s.skills);
    attach(pending?s.materials:s.materials.map(m=>({...m,linked:false})));describe(s.request);edit(pending?s.draft:base);
    setExpand(!body(s.draft) && (!pending?.step || !!s.request));
    if(legacy && !stale)changed();
    notify(missing?"열 수 없는 원본 대화나 시험 결과는 제외했습니다.":pending?"임시저장본을 불러왔습니다.":"저장한 지침의 근거와 제작 기록을 불러왔습니다.");
    if(stale)issue("임시저장한 뒤 원본이 바뀌었습니다. 저장하기 전에 변경 사항을 비교하세요.");
  }
  const load=useEffectEvent(()=>{void restore().then(()=>setReady(true)).catch(e=>issue(explain(e)));});
  useEffect(()=>{load();},[]);
  async function save(){
    await checkpoint();
    const existing=original?.sharingPaused?{...original,audience:"private" as const}:original;
    const skill=await saveSkill(auth,fields,linked,existing,original?.emails,revision.current);
    published.current=true;
    saved(skill);
  }
  function change(patch:Partial<Draft>){edit({...draft,...patch});changed();}
  const nameError=!draft.title.trim()?"스킬 이름을 입력하세요.":draft.title.length>80||draft.description.length>240?"이름은 80자, 사용 시점은 240자 이내로 줄여 주세요.":"";
  const ruleError=!fields.prompt?"작성 지침을 한 가지 이상 입력하세요.":fields.prompt.length>4000?"작성 지침은 4,000자 이내로 줄여 주세요.":
    invalidReport?"보고서 집필·편집·출력 서식을 모두 입력하세요.":!validMarket(market)?"상세 편집에서 업무 태그와 자료원 연결 목적을 확인하세요.":
    blocked?"연결 자료의 전송 권한을 확인하거나 연결을 해제하세요.":"";
  const problem=nameError||(step>1?ruleError:"");
  function move(next:number){
    if(locked||editing)return;
    if(next===0)returnStep.current=step;
    setStep(next);
    setExpand(next===0 || (next===2 && !!request && !fields.prompt));
    if(edits.current || revision.current)changed();
  }
  function changeStyle(style:string){
    const two=style==="public-report";
    let text=fields.prompt;
    if(staged){
      text=text.replace(/^## 1차 집필\n?/,"").split("\n## 2차 편집")[0].trim();
    }
    if(two||staged) edit({...draft,rules:two?[{text:"## 1차 집필\n"+text,refs:[]},...emptyStages().slice(1)]:sections(text)});
    setMarket({...market,documentStyle:style==="press"||style==="spoken"||two?style:undefined});changed();
  }
  function reset(){
    describe("");select([]);include(original?[pin(original)]:[]);attach([]);edit(baseline??initial(original));
    mapLayout(savedLayout.current);reviewFile(undefined);
    setMarket(metadata(original));setSelection(undefined);test(blankTrial);setExpand(true);returnStep.current=1;changed();
  }
  const cancel=()=>active.current?.abort();
  const identity=<>
    {layoutUnavailable&&!layoutMap&&<p role="alert">원본의 개인 서식을 확인할 수 없어 제외했습니다. 상세 편집에서 다시 선택하세요.</p>}
    <SkillIdentity draft={draft} change={change}/>
  </>;
  const materialPicker=(
    <div className="studio-materials">
      <SkillMaterials draft files={allowed} attachments={materials}
        update={v=>{changed();attach(v);}} run={fn=>void perform("loading",fn)}/>
    </div>
  );
  const draftSetup=<>
    <details open={expand} onToggle={e=>setExpand(e.currentTarget.open)} className="studio-setup">
      <summary ref={setup}>{wizard?"AI로 지침 초안 만들기":"초안 자료"}{turns.length+skills.length+materials.length>0 && " · "+(turns.length+skills.length+materials.length)+"개 항목"}</summary>
      <fieldset disabled={locked} className="skill-form">
        <label>만들 스킬 설명<textarea data-initial-focus rows={3} value={request}
          placeholder="반복할 업무와 꼭 지킬 원칙을 적거나 아래에서 자료를 선택하세요."
          onChange={e=>{describe(e.target.value);changed();}}/></label>
        {wizard&&draft.description&&!request&&<button className="secondary" onClick={()=>{describe(draft.description);changed();}}>사용 시점 가져오기</button>}
        <SkillSources auth={auth} selected={turns} disabled={locked} change={v=>{changed();select(v);}}/>
        {!wizard&&materialPicker}
        <select aria-label="기존 스킬 추가" value="" onChange={e=>{
          const item=catalog.find(s=>s.key===e.target.value);
          if(item){include([...skills,pin(item)]);changed();}
        }}>
          <option value="">기존 스킬 추가 · 지침만 참고</option>
          {catalog.filter(s=>!skills.some(t=>s.key===t.key)).map(s=><option key={s.key} value={s.key}>
            {s.owned?"내 스킬":"공유 스킬"} · {s.title}
          </option>)}
        </select>
        {skills.map(s=><div className="studio-line" key={s.key}>
          <span>{s.title}</span><button aria-label={s.title+" 제외"} className="icon-btn"
            onClick={()=>{include(skills.filter(i=>i.key!==s.key));changed();}}><Icon name="cross" size={16}/></button>
        </div>)}
        <div className="studio-line">
          <select aria-label="초안 모델" value={model} disabled={!models.length} onChange={e=>{choose(e.target.value);changed();}}>
            {!models.length && <option value="">AI 연결 대기</option>}
            {models.map(m=><option key={m.id} value={m.id}>{chatModelLabel(m)}</option>)}
          </select>
          <button className="primary" disabled={!canGenerate} onClick={generate}>AI 초안 작성</button>
        </div>
        <small>{models.length ? "선택한 모델에 초안 자료와 설명을 보냅니다. 초안과 시험 답변은 제작 기록에만 남습니다." :
          "AI 연결 전에도 지침을 직접 작성하고 저장할 수 있습니다. AI 초안 작성과 시험 실행은 연결 후 이용하세요."}</small>
      </fieldset>
    </details>
    {task==="create" && <div className="studio-line"><span role="status">초안을 작성하고 있습니다…</span>
      <button className="secondary" onClick={cancel}>중지</button></div>}
  </>;
  const instructions=<>
    <SkillReview draft={draft} available={sources} baseline={baseline} fields={fields} original={original} auth={auth}
      change={change}/>
    {invalidReport&&<small role="alert">보고서의 1차 집필, 2차 편집, 출력 서식을 모두 입력하세요.</small>}
  </>;
  const connections=<>
    {!!retained.length&&<div className="studio-links"><b>연결한 참고 자료</b>
      {retained.map(a=><div key={a.id}><SkillLink edition={a.edition} name={a.name} available={a.available} spaces={files.spaces}/></div>)}
      <small>기존 자료를 교체하려면 스킬 상세의 수정에서 다시 연결하세요.</small>
    </div>}
    {additions.length>0 && <div className="studio-links">
      <b>저장 후에도 참고할 자료</b>
      <small>선택한 파일은 초안 시험과 저장 후 사용에 함께 적용됩니다.</small>
      {original && <small>기존 자료는 유지합니다. 추가하는 자료는 나만 사용하며 공유 여부는 저장 후 수정에서 정합니다.</small>}
      {additions.map(d=><label key={d.source}>
        <input type="checkbox" checked={!!d.linked} disabled={!d.linked && linked.length>=MAX_MATERIALS} aria-label={d.name+" 연결"} onChange={e=>{
          attach(materials.map(m=>m===d?{...m,linked:e.target.checked}:m));changed();
        }}/>{d.name} · {roles[d.role]}</label>)}
      {linked.length>=MAX_MATERIALS && <small>기존 자료를 포함해 최대 {MAX_MATERIALS}개까지 연결할 수 있습니다.</small>}
      {blocked && <small role="alert">연결할 자료의 모델 전송을 허용하거나 선택을 해제하세요.</small>}
    </div>}
  </>;
  const trialView=(
    <SkillTrial model={trialModel} models={models} setModel={v=>{setSelection(undefined);chooseTrial(v);changed();}} turns={turns}
      account={account} auth={auth} workspace={files.workspace} connection={normalizedMarket(market).connection}
      selectedSource={selected} selectSource={pick=>setSelection(pick?{scope,pick}:undefined)}
      fields={fields} linked={linked} original={original} materialsBlocked={blocked||invalidReport} files={allowed} trial={trial} update={v=>{test(v);changed();}}
      run={run} open={answer=>void perform("loading",async()=>{await checkpoint();openTrial(answer);})} locked={!ready || (!!task && task!=="trial")} cancel={cancel} busy={task==="trial"}/>
  );
  const title=original?"스킬 만들기 · 내 스킬 편집":"스킬 만들기";
  const detailStep=Math.min(returnStep.current,nameError?1:ruleError?2:steps.length);
  const [help,showHelp]=useState(false);
  return <><Modal title={title} variant={"skill-studio"+(wizard?" skill-wizard":"")} close={()=>leave(original||copyFrom?close:back)}
    navigation={original?undefined:<div className="studio-mode"><strong>{title}</strong>
      <button className="secondary" disabled={locked||!!editing} onClick={()=>move(wizard?0:detailStep)}>
        {wizard?"상세 편집":"간편 모드"}
      </button></div>}>
    {wizard?<>
      <ol className="wizard-progress" aria-label="스킬 만들기 진행 단계">
        {steps.map((name,i)=><li key={name} aria-current={step===i+1?"step":undefined} className={step>i+1?"complete":""}>
          <span>{i+1}</span>{name}
        </li>)}
      </ol>
      <div className="wizard-body" ref={panel} key={step}>
        {step===1&&<>
          <h3>어떤 업무에 쓸 스킬인가요?</h3>
          <p>이름은 필수입니다. 사용할 상황을 적으면 자동 선택에 도움이 됩니다.</p>
          <fieldset className="skill-form" disabled={locked}>{identity}</fieldset>
          <p className="wizard-tip">취소해도 작성 중인 내용은 임시저장됩니다. 스킬 만들기를 다시 열면 이어서 작성할 수 있습니다.</p>
        </>}
        {step===2&&<>
          <h3 ref={review} tabIndex={-1}>어떻게 작성할까요?</h3>
          <p>지침을 한 가지 이상 적거나 AI 초안을 수정하세요. 필요하면 아래에서 파일을 추가하세요.</p>
          {draftSetup}
          <fieldset className="skill-form" disabled={locked}>
            {instructions}
            {materialPicker}
            {connections}
          </fieldset>
          <p>서식과 자료원 연결은 상세 편집에서 설정할 수 있습니다.</p>
        </>}
        {step===3&&<>
          <h3 tabIndex={-1}>예시 질문으로 시험해 보세요</h3>
          <p>시험은 선택 사항입니다. 질문과 결과는 비공개 제작 기록에만 남습니다.</p>
          {trialView}
        </>}
        {step===4&&<>
          <h3 tabIndex={-1}>{draft.title}</h3>
          <p>나만 사용으로 저장합니다. 공유와 마켓 게시는 저장한 뒤 직접 선택하세요.</p>
          <dl className="wizard-summary">
            <dt>사용 시점</dt><dd>{draft.description.trim()||"지정하지 않음"}</dd>
            <dt>작성 지침</dt><dd>{fields.prompt}</dd>
            <dt>연결 자료</dt><dd>{linked.length?linked.map(d=><div key={d.source}>{d.name} · {roles[d.role]}</div>):"없음"}</dd>
            {market.connection&&<><dt>자료원</dt><dd>{market.connection.purpose} · {market.connection.required?"필수":"선택"}</dd></>}
            <dt>최근 시험 질문</dt><dd>{trial.result?.answer?trial.result.question:"시험하지 않음"}</dd>
          </dl>
        </>}
      </div>
      <footer className="wizard-footer">
        <div className="wizard-status">
          {error?<span role="alert">{error}</span>:!ready?<span role="status">불러오는 중…</span>:problem?<span role="status">{problem}</span>:
            <span role="status">{task==="saving"?"저장 중…":dirty?"임시저장 중…":notice||"나만 사용"}</span>}
        </div>
        <div className="studio-line">
          <button className="secondary" disabled={!!task||files.pending} onClick={()=>leave()}>취소</button>
          <div className="studio-buttons">
            {step>1&&<button className="secondary" disabled={locked} onClick={()=>move(step-1)}>이전</button>}
            {step<4?<button key="next" className="primary" disabled={locked||!!problem} onClick={()=>move(step+1)}>
              {step===3&&!trial.result?.answer?"시험 건너뛰기":"다음"}
            </button>:<button key="save" className="primary" disabled={locked||!!editing||!!problem||!validFields(fields)}
              onClick={()=>void perform("saving",save)}>내 스킬로 저장</button>}
          </div>
        </div>
      </footer>
    </>:<>
    <nav className="studio-jumps" aria-label="스킬 만들기 바로가기">
      <button aria-label="초안 자료로 이동" onClick={()=>{setExpand(true);jump(setup.current);}}>초안 자료</button>
      <button aria-label="지침 검토로 이동" onClick={()=>jump(review.current)}>지침 검토</button>
      <button aria-label="시험 실행으로 이동" onClick={()=>jump(trialPanel.current)}>시험 실행</button>
    </nav>
    <div className="studio-columns">
      <div className="studio-edit">
        <StudioHistory auth={auth}/>
        {draftSetup}
        <h3 ref={review} tabIndex={-1}>지침 검토와 편집</h3><small>* 필수 · 스킬 이름과 작성 지침을 입력하세요.</small>
        <p>근거를 확인하고 일회성 조건, 실명, 수치와 철회한 요청은 지워 주세요.</p>
        <fieldset className="skill-form" disabled={locked}>
          {!original && !fields.prompt && !draft.title && !draft.description && <div className="studio-presets">
            {starters.map(s=><button className="secondary" type="button" key={s.key} onClick={()=>void perform("loading",async()=>{
              const skill=await hostApi<Skill>(auth,"personal-get",{key:s.key});
              if(skill.sha256!==s.sha256){issue("버전이 변경됐습니다. 스킬 목록을 다시 열어 주세요.");return;}
              edit({...initial(skill),title:"나의 "+s.title});
              setExpand(false);
              setMarket(metadata(skill));changed();
            })}><b>{s.title} 지침으로 시작</b>
              <small>{s.documentStyle==="public-report"?"초안 작성 후 자동 편집 · 초안의 구성과 서식을 정돈합니다":"선택 모델로 한 번에 집필"}</small>
            </button>)}
          </div>}
          <label>한/글 서식
            <select aria-label="한/글 서식" value={market.documentStyle??""} onChange={e=>{
              const style=e.target.value;
              if(staged)ask({title:"한/글 서식을 변경할까요?",description:"1차 집필 지침만 남기고 2차 편집과 출력 서식 지침을 제거합니다.",
                action:"서식 변경",danger:true,run:()=>changeStyle(style)});
              else changeStyle(style);
            }}>
              <option value="">일반 문서</option><option value="press">보도자료</option>
              <option value="public-report">보고서</option><option value="spoken">말씀자료</option>
            </select>
          </label>
          {market.documentStyle && <div className="studio-flow">
            <b>{staged?"선택 모델로 초안 작성 → 자동 편집":"선택 모델로 한 번에 집필"}</b>
            {market.documentStyle==="spoken"&&<small>발언 시간에 맞춰 분량을 안내하고 완성된 원고의 예상 낭독 시간을 표시합니다. 온편집 본문은 18pt입니다.</small>}
            {market.documentStyle==="public-report"&&<small>부분 수정은 지정한 범위만 고칩니다.</small>}
          </div>}
          {identity}
          {instructions}
          <MarketEditor auth={auth} value={market} model={trialModel} workspace={files.workspace} onChange={value=>{
            if(value.connection?.id!==market.connection?.id)setSelection(undefined);
            setMarket(value);changed();
          }}/>
          {connections}
        </fieldset>
      </div>
      <div className="studio-test" ref={trialPanel} tabIndex={-1}>
        <button type="button" className="studio-help-open" aria-haspopup="dialog" onClick={()=>showHelp(true)}>한글 서식 사용법</button>
        {original?.sharedForm&&<p>기존 공유용 사본은 유지됩니다. 새 위치와 문구를 공유하려면 저장 후 수정에서 공유용 서식을 다시 검토하세요.</p>}
        <TemplateShelf press={market.documentStyle==="press"} key={JSON.stringify([account,files.workspace])} auth={auth} files={files} locked={locked}
          model={trialModel} previous={original?.layoutStatus} mapping={layoutMap} editing={editing} review={reviewFile}
          choose={map=>{mapLayout(map);changed();}}
          open={trial.result?.answer?template=>void perform("loading",async()=>{
            await checkpoint();openTrial({...trial.result!.answer!,template});
          }):undefined}/>
        {trialView}
      </div>
    </div>
    <footer className="studio-actions">
      <div className="studio-line">
        <small>{original?.sharingPaused?"직접 공유 대상 확인 필요":audiences[original?.audience??"private"]} · 참고 파일 {linked.length}개
          {market.connection && (market.connection.required?" · 자료원 필수":" · 자료원 선택")}
          {!original?" · 저장 후 수정에서 공유 대상을 선택하세요.":
            original.sharingPaused?" · 저장하면 기존 직접 공유를 해제합니다.":
            original.audience!=="private"?" · 저장하면 공유 대상에게 변경 내용이 보입니다.":""}</small>
        {error?<span role="alert">{error}</span>:notice?<span role="status">{notice}</span>:null}
      </div>
      <div className="studio-line">
        <button className="writing-back" disabled={!!task} onClick={()=>leave()}><Icon name="arrow" size={14}/>스킬 목록</button>
        <div className="studio-buttons">
          {(request || turns.length>0 || materials.length>0 || fields.prompt || trial.question || market.connection
            || market.tags?.length || market.outputType) && <button className="secondary" disabled={locked} aria-haspopup="dialog"
              onClick={()=>ask({title:original?"편집 내용을 초기화할까요?":"새 초안으로 시작할까요?",
                description:(original?"현재 편집 내용을 저장된 스킬로 되돌립니다.":"현재 작성 중인 임시저장본을 비웁니다.")+" 이전 실행 기록과 저장한 스킬은 유지됩니다.",
                action:original?"편집 초기화":"새 초안 시작",danger:true,run:reset})}>{original?"편집 초기화":"새 초안"}</button>}
          <button className="secondary" disabled={locked} onClick={()=>void perform("loading",checkpoint)}>임시저장</button>
          {(!validFields(fields)||invalidReport||editing||blocked||locked)&&<small role="status">{locked?"처리 중입니다.":editing?"편집 중인 항목을 확정하세요.":invalidReport?"보고서 서식을 확인하세요.":blocked?"현재 작업을 마친 후 저장하세요.":"필수 항목과 글자 수를 확인하세요."}</small>}
          <button className="primary" disabled={locked || !!editing || blocked || invalidReport || !validFields(fields)} onClick={()=>void perform("saving",save)}>
            {original?.sharingPaused?"나만 사용으로 저장":original?"변경 사항 저장":"내 스킬로 저장"}</button>
        </div>
      </div>
    </footer>
  </>}
  </Modal>
  {decision&&<ConfirmDialog {...decision} disabled={locked} close={()=>ask(undefined)}/>}
  {help&&<SkillFormHelp initial={editing?1:layoutMap?3:0} close={()=>showHelp(false)}/>}
  </>;
}
