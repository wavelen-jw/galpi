import {useEffect, useRef, useState} from "react";
import type {Doc} from "./chatTypes";
import {workspaceTitle} from "./workspace";
import {explain, hostApi, type HostAccess, type WritingSpec} from "./onedit";
import {Icon, Modal} from "./ui";
import type {WritingChoice, WritingFiles} from "./WritingSkills";

const audiences = {private:"나만 사용", people:"특정인", workspace:"업무공간", all:"전체 공유"};
const roles = {example:"모범 사례", knowledge:"지식 자료", template:"출력 서식"};
type Audience = keyof typeof audiences;
type Attachment = {id?:string; source?:string; original?:string; available?:boolean; name:string; role:keyof typeof roles; share:boolean};
type Fields = {title:string; description:string; prompt:string};
export type PersonalSummary = {
  key:string; sha256:string; available?:boolean; title:string; description:string; owned:boolean; added:boolean; audience:Audience;
};
export type PersonalCatalog = {
  items:PersonalSummary[]; teams:{id:string;title:string}[]; canShare:boolean;
};
type Skill = PersonalSummary & Fields & {attachments:Attachment[]; emails:string[]; team:string};
const blank:Skill = {title:"", description:"", prompt:"", key:"", sha256:"", owned:true, added:false,
  audience:"private", team:"", emails:[], attachments:[]};
const version = ({key,sha256}:PersonalSummary)=>({key,sha256});

export function skillChoice(item:PersonalSummary):WritingChoice {
  return {spec:version(item),title:(item.owned?"내 스킬 · ":"공유 스킬 · ")+item.title,files:[],
    hint:item.description || "이번 요청에 이 스킬을 사용합니다."};
}

export function savePrivate(auth:HostAccess, fields:Fields) {
  return hostApi<Skill>(auth,"personal-save",{...fields,attachments:[],audience:"private",emails:[],team:""});
}
export const validFields = (f:Fields)=>!!f.title.trim() && !!f.prompt.trim() && f.prompt.trim().length<=4000;

export function SkillFields({fields,change,review=false}:{fields:Fields;change:(f:Partial<Fields>)=>void;review?:boolean}) {
  return <>
    <label>스킬 이름
      <input data-initial-focus maxLength={80} value={fields.title} placeholder="예) 주간 민원 동향"
        onChange={e=>change({title:e.target.value})}/>
    </label>
    <label>사용 시점
      <input maxLength={240} value={fields.description} placeholder="자동 선택에 쓰일 업무나 요청을 간단히 적으세요"
        onChange={e=>change({description:e.target.value})}/>
    </label>
    <label>{review?"작성 스킬 본문":"지침"}
      <textarea maxLength={4000} value={fields.prompt} placeholder="어떤 자료로 무엇을 어떻게 작성할지 알려주세요."
        onChange={e=>change({prompt:e.target.value})}/>
    </label>
    <small className="skill-count">{fields.prompt.length>4000?"4,000자 이내로 줄여 주세요. ":""}{fields.prompt.length.toLocaleString()} / 4,000</small>
  </>;
}

function edition(d:Doc,files:WritingFiles) {
  return d.name+" · "+workspaceTitle(files.spaces,d.workspace)+" · v"+d.version+(d.status==="partial"?" · 일부 추출":"");
}
function FileChoices({options,files}:{options:Doc[];files:WritingFiles}) {
  return <>{options.map(d=><option key={d.id} value={d.id}>{edition(d,files)}</option>)}</>;
}

function SkillMaterials({skill,files,update,upload}:{
  skill:Skill; files:WritingFiles; update:(attachments:Attachment[])=>void; upload:(file:File)=>void;
}) {
  const picker=useRef<HTMLInputElement>(null);
  const attachments=skill.attachments;
  const choices=files.library.filter(d=>(d.approved || d.pending) && !attachments.some(a=>(a.source||a.original)===d.id));
  const change=(index:number,patch:Partial<Attachment>)=>update(attachments.map((a,i)=>i===index?{...a,...patch}:a));
  return <div className="skill-materials">
    <div className="skill-subheading"><b>참고 자료 · {attachments.length}/6</b>
      <input type="file" hidden ref={picker} onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";if(file)upload(file);
      }}/>
      <button className="secondary" disabled={attachments.length>=6} onClick={()=>picker.current?.click()}>
        <Icon name="clip" size={16}/>파일 올리기
      </button>
    </div>
    {attachments.length<6 && <select aria-label="자료 선택" value="" onChange={e=>{
      const file=choices.find(d=>d.id===e.target.value);
      if(file)update([...attachments,{source:file.id,name:file.name,role:"knowledge",share:false}]);
    }}><option value="">업무공간에서 자료 선택</option><FileChoices files={files} options={choices}/></select>}
    {attachments.map((a,i)=>{
      const source=files.library.find(d=>d.id===(a.source||a.original));
      return <div className="skill-material" key={a.id||a.source}>
      <span>{source?edition(source,files):a.name}{a.available===false && <small role="alert"> · 사용 불가</small>}</span>
      <select aria-label={a.name+" 용도"} value={a.role} onChange={e=>change(i,{role:e.target.value as Attachment["role"]})}>
        {Object.entries(roles).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
      <button className="icon-btn" aria-label={a.name+" 제외"} onClick={()=>update(attachments.filter((_,n)=>n!==i))}><Icon name="cross" size={16}/></button>
      {source && source.pending && <button type="button" className="secondary" disabled={files.pending}
        onClick={()=>void files.permit(source.id,true)}>이 파일 모델 전송 허용</button>}
      {skill.audience!=="private" && <label><input type="checkbox" aria-label={a.name+" 공유"} checked={a.share}
        onChange={e=>change(i,{share:e.target.checked})}/>이 자료도 공유</label>}
    </div>;})}
    <small>올린 파일은 업무공간에 남습니다. 선택한 자료는 다른 업무공간과 모델에서도 스킬 사용 시 필요한 부분만 참조합니다.</small>
  </div>;
}

export function PersonalSkill({auth,library,selected,files,back,close,pick}:{
  auth:HostAccess; library:PersonalCatalog; selected:"new"|PersonalSummary; files:WritingFiles;
  back:()=>void; close:()=>void; pick:(choice:WritingChoice)=>void;
}) {
  const [skill,set]=useState<Skill|undefined>(selected==="new"?blank:undefined);
  const [edit,editing]=useState(selected==="new");
  const [emails,addresses]=useState("");
  const [busy,working]=useState(false);
  const [error,issue]=useState("");
  const [notice,notify]=useState("");
  const [dirty,touched]=useState(false);
  const load=(next:Skill)=>{
    set(next);addresses(next.emails.join(", "));editing(false);touched(false);
  };
  useEffect(()=>{
    if(selected==="new")return;
    let active=true;
    hostApi<Skill>(auth,"personal-get",{key:selected.key}).then(next=>{if(active)load(next);})
      .catch(e=>{if(active)issue(explain(e));});
    return ()=>{active=false;};
  },[selected,auth]);
  const leave=(done:()=>void)=>{
    if(!busy && (!dirty || confirm("저장하지 않은 변경사항을 버릴까요?")))done();
  };
  const update=(patch:Partial<Skill>)=>{
    touched(true);issue("");notify("");set(prev=>prev && {...prev,...patch});
  };
  async function run(work:()=>Promise<void>){
    if(busy)return;
    working(true);issue("");notify("");
    try{await work();}catch(e){issue(explain(e));}finally{working(false);}
  }
  const recipients=emails.split(/[\s,;]+/).filter(Boolean);
  function save(item:Skill) {
    const {title,description,prompt,audience,attachments}=item;
    void run(async()=>{
      const next=await hostApi<Skill>(auth,"personal-save",{
        ...(item.key?version(item):{}),title,description,prompt,audience,
        team:audience==="workspace"?item.team:"", emails:audience==="people"?recipients:[],
        attachments:attachments.map(({id,source,role,share})=>({id,source,role,share:audience!=="private"&&share})),
      });
      load(next);notify("저장했습니다.");
    });
  }
  const sharing=skill && skill.audience!=="private";
  const unavailable=skill?.attachments.some(a=>a.available===false);
  const blocked=skill?.attachments.some(a=>a.source && !files.library.some(d=>d.id===a.source && d.approved));
  const ready=skill && !blocked && !unavailable && validFields(skill) && (skill.audience!=="people" || (recipients.length>0 && recipients.length<=20))
    && (skill.audience!=="workspace" || library.teams.some(t=>t.id===skill.team));
  return <Modal title={edit?skill?.key?"스킬 수정":"새 스킬":skill?.owned?"내 스킬":"공유 스킬"}
      variant="writing-panel" close={()=>leave(close)}>
    <div className="panel-body" key={String(edit)}>
      <button className="writing-back" disabled={busy} onClick={()=>leave(back)}><Icon name="arrow" size={15}/>스킬 목록</button>
      {!skill && !error && <p role="status">스킬을 불러오는 중…</p>}
      {skill && (edit ? <fieldset className="skill-form" disabled={busy}>
        <SkillFields fields={skill} change={update}/>
        {library.canShare && <>
          <label>공유 범위
            <select value={skill.audience} onChange={e=>update({audience:e.target.value as Audience,
              attachments:skill.attachments.map(a=>({...a,share:false}))})}>
              {Object.entries(audiences).map(([k,v])=><option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          {skill.audience==="people" && <label>공유할 이메일
            <input aria-label="공유할 이메일" value={emails} onChange={e=>{addresses(e.target.value);touched(true);issue("");}}
              placeholder="갈피에 가입한 이메일을 쉼표로 구분해 입력하세요"/>
            <small>최대 20명 · {recipients.length}명 입력</small>
          </label>}
          {skill.audience==="workspace" && <label>공유할 업무공간
            <select value={skill.team} onChange={e=>update({team:e.target.value})}>
              <option value="">{library.teams.length?"참여 중인 업무공간 선택":"공유 업무공간이 없습니다"}</option>
              {library.teams.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}
            </select>
          </label>}
          {sharing && <p className="writing-need">{skill.audience==="all"?"전체 회원에게 ":""}이름·사용 시점·지침과 공유 표시한 자료만 전달합니다.
            개인 대화와 메모리는 제외됩니다. 받은 사람이 복제한 사본은 회수할 수 없습니다.</p>}
        </>}
        <SkillMaterials files={files} skill={skill} update={attachments=>update({attachments})}
          upload={file=>void run(async()=>{
            const source=await files.keep(file);
            if(skill.attachments.some(a=>(a.source||a.original)===source))throw Error("이미 선택한 자료입니다.");
            update({attachments:[...skill.attachments,{name:file.name,source,role:"knowledge",share:false}]});
          })}/>
      </fieldset> : <div className="skill-details">
        <h3>{skill.title}</h3><p>{skill.description}</p>
        <small>{audiences[skill.audience]}{!skill.owned && (skill.added?" · 자동 선택에 추가됨":" · 직접 선택만 가능")}</small>
        <h4>지침</h4><p className="skill-text">{skill.prompt}</p>
        {!!skill.attachments.length && <><h4>참고 자료</h4>{skill.attachments.map(a=>
          <p key={a.id}>{a.name} · {roles[a.role]}{a.available===false && " · 사용 불가"}{skill.owned&&sharing && (a.share?" · 공유":" · 나만 사용")}</p>)}</>}
        {!skill.owned && <p className="writing-aside">자동 선택에 추가하면 이 버전을 관련 요청에 사용할 수 있습니다. 내용이 바뀌면 다시 확인하고 추가하세요.</p>}
      </div>)}
    </div>
    <div className="doc-foot skill-actions">
      {blocked && <div role="alert">본문 추출이 끝나고 모델 전송을 허용한 파일만 저장할 수 있습니다.</div>}
      {unavailable && <div role="alert">사용할 수 없는 자료를 제외하거나 다른 파일로 교체하세요.</div>}
      {error && <div role="alert">{error}</div>}
      {notice && <div role="status">{notice}</div>}
      {skill && (edit?<button className="primary" disabled={busy || !ready} onClick={()=>save(skill)}>스킬 저장</button>:<>
        {skill.owned ? <>
          <button className="icon-btn" aria-label="스킬 삭제" disabled={busy} onClick={()=>{
            if(confirm("스킬을 삭제하고 공유를 종료할까요? 이미 복제된 사본은 유지됩니다."))void run(async()=>{
              await hostApi(auth,"personal-delete",version(skill));back();
            });
          }}><Icon name="trash" size={17}/></button>
          <button className="secondary" disabled={busy} onClick={()=>{editing(true);notify("");issue("");}}>수정</button>
        </>:<>
          <button className="secondary" disabled={busy} onClick={()=>void run(async()=>{
            await hostApi(auth,"personal-add",{...version(skill),added:!skill.added});
            set({...skill,added:!skill.added});
          })}>{skill.added?"자동 선택에서 제외":"자동 선택에 추가"}</button>
          <button className="secondary" disabled={busy} onClick={()=>void run(async()=>{
            load(await hostApi<Skill>(auth,"personal-copy",version(skill)));
            notify("나만 사용하는 사본을 만들었습니다.");editing(true);
          })}>내 스킬로 복제</button>
        </>}
        <button className="primary" disabled={busy || unavailable} onClick={()=>pick(skillChoice(skill))}>이번 요청에 사용</button>
      </>)}
    </div>
  </Modal>;
}

const draftSources={conversation:"현재 대화", template:"출력 서식", example:"완성 문서", pair:"서식과 완성 문서"};
export function DraftSetup({files,pick}:{files:WritingFiles;pick:(choice:WritingChoice)=>void}) {
  const [kind,choose]=useState<keyof typeof draftSources>(files.hasConversation?"conversation":"example");
  const [source,first]=useState(files.files[0]?.id || "");
  const [example,second]=useState(files.files[1]?.id || "");
  const pair=kind==="pair", chat=kind==="conversation";
  const options=files.library.filter(d=>(d.approved || d.pending) && (!pair || /\.hwpx?$/i.test(d.name)) &&
    (!d.workspace || d.workspace===files.workspace.trim().toLowerCase()));
  const ready=chat?files.hasConversation:options.some(d=>d.id===source) &&
    (!pair || (source!==example && options.some(d=>d.id===example)));
  function prepare(){
    const spec:WritingSpec=kind==="conversation"?{draft:kind}:kind==="pair"?{template:source,example}:{draft:kind,source};
    const ids=chat?[]:pair?[source,example]:[source];
    const text=(chat?"현재 대화에서":pair?"첨부한 서식과 완성 문서를 비교해":"첨부한 "+draftSources[kind]+"에서")+
      " 다른 업무에도 쓸 수 있는 작성 스킬 초안을 만들어 줘.";
    if(files.prepareDraft(ids,text))pick({spec,files:ids,title:"스킬 초안 · "+draftSources[kind],
      hint:"전송한 뒤 답변에서 지침을 검토하고 내 스킬로 저장하세요."});
  }
  return <>
    <div className="writing-files">
      <label>초안 자료
        <select value={kind} onChange={e=>choose(e.target.value as keyof typeof draftSources)}>
          {Object.entries(draftSources).map(([key,label])=><option key={key} value={key}
            disabled={key==="conversation"&&!files.hasConversation}>{label}</option>)}
        </select>
      </label>
      {!chat && <label>{pair?"출력 서식":"자료 선택"}
        <select value={source} onChange={e=>first(e.target.value)}>
          <option value="">업무공간에서 선택</option><FileChoices files={files} options={options}/>
        </select>
      </label>}
      {pair && <label>완성 문서
        <select value={example} onChange={e=>second(e.target.value)}>
          <option value="">업무공간에서 선택</option><FileChoices files={files} options={options.filter(d=>d.id!==source)}/>
        </select>
      </label>}
    </div>
    <p className="writing-aside">{chat?"이 대화의 요청과 답변을 참고합니다. ":
      "새 파일은 먼저 대화 입력창에 첨부하세요. "+(pair?"두 파일 모두 HWP 또는 HWPX여야 합니다. ":"")}
      요청을 확인하고 전송하면 선택한 모델이 초안을 만듭니다. 검토 후 저장하는 지침에 원본 파일과 대화는 연결되지 않습니다.</p>
    <button className="primary" disabled={!ready || files.pending} onClick={prepare}>요청 준비<Icon name="arrow" size={16}/></button>
  </>;
}
