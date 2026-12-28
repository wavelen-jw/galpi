import {useEffect, useRef, useState} from "react";
import type {Doc} from "./chatTypes";
import {workspaceTitle} from "./workspace";
import {explain, hostApi, type HostAccess} from "./onedit";
import {Icon, Modal} from "./ui";
import {MarketEditor, normalizedMarket, useMarketSources, validMarket, type MarketFields} from "./MarketFields";
import type {WritingChoice, WritingFiles} from "./WritingSkills";

export const audiences = {private:"나만 사용", people:"특정인", workspace:"업무공간", all:"전체 공유"};
export const roles = {example:"모범 사례", knowledge:"지식 자료", template:"출력 서식"};
export const MAX_MATERIALS = 16;
type Audience = keyof typeof audiences;
export type Attachment = {id?:string; source?:string; original?:string; available?:boolean; name:string; role:keyof typeof roles; share:boolean};
export type Fields = {title:string; description:string; prompt:string};
export type PersonalSummary = MarketFields & {
  viaMarket?:boolean; automatic?:boolean; updatedEdition?:boolean; attached?:boolean;
  key:string; sha256:string; available?:boolean; title:string; description:string; owned:boolean; added:boolean; audience:Audience;
};
export type PersonalCatalog = {
  items:PersonalSummary[]; teams:{id:string;title:string}[]; canShare:boolean; directPolicy?:"open"|"org"|"market"; canShareAll?:boolean;
};
export type Skill = PersonalSummary & Fields & {attachments:Attachment[]; emails:string[]; team:string; sharingPaused?:boolean};
const version = ({key,sha256}:PersonalSummary)=>({key,sha256});

export function skillChoice(item:PersonalSummary):WritingChoice {
  return {spec:version(item),title:(item.owned?"내 스킬 · ":"공유 스킬 · ")+item.title,files:[],
    connection:item.connection, hint:item.description || "이번 요청에 이 스킬을 사용합니다."};
}

export type MaterialFiles = Pick<WritingFiles,"library"|"spaces"|"pending"|"permit"|"keep"|"loadLibrary">;

export function saveSkill(auth:HostAccess, fields:Fields & MarketFields, attachments:Attachment[], existing?:Skill, emails:string[]=[], studioRevision?:string) {
  const audience=existing?.audience ?? "private";
  const payload={
    studioRevision, ...normalizedMarket(fields), ...(existing?.key?version(existing):{}), title:fields.title, description:fields.description, prompt:fields.prompt, audience,
    team:audience==="workspace"?existing?.team:"", emails:audience==="people"?emails:[],
    attachments:attachments.map(({id,source,role,share})=>({id,source,role,share:audience!=="private" && share})),
  };
  if(new TextEncoder().encode(JSON.stringify(payload)).length>65_536)
    throw Error("저장할 내용이 64 KiB를 넘습니다. 공유할 이메일 수를 줄이거나 업무공간 공유를 선택하세요.");
  return hostApi<Skill>(auth,"personal-save",payload);
}
export const blockedFiles=(files:MaterialFiles, selected:Attachment[])=>selected.some(a=>
  a.source && !files.library.some(d=>d.id===a.source && d.approved));

export const validFields = (f:Fields & MarketFields)=>validMarket(f) && !!f.title.trim() && f.title.length<=80 && f.description.length<=240 && !!f.prompt.trim() && f.prompt.length<=4000;

function SkillFields({fields,change}:{fields:Fields;change:(f:Partial<Fields>)=>void}) {
  return <>
    <label>스킬 이름
      <input data-initial-focus maxLength={80} value={fields.title} placeholder="예) 주간 민원 동향"
        onChange={e=>change({title:e.target.value})}/>
    </label>
    <label>사용 시점
      <input maxLength={240} value={fields.description} placeholder="자동 선택에 쓰일 업무나 요청을 간단히 적으세요"
        onChange={e=>change({description:e.target.value})}/>
    </label>
    <label>지침
      <textarea aria-label="지침" maxLength={4000} value={fields.prompt} placeholder="어떤 자료로 무엇을 어떻게 작성할지 알려주세요."
        onChange={e=>change({prompt:e.target.value})}/>
    </label>
    {(fields.title.length>80 || fields.description.length>240) && <small role="alert">이름은 80자, 사용 시점은 240자 이내로 줄여 주세요.</small>}
    <small className="skill-count">{fields.prompt.length>4000?"4,000자 이내로 줄여 주세요. ":""}{fields.prompt.length.toLocaleString()} / 4,000</small>
  </>;
}

function edition(d:Doc,files:MaterialFiles) {
  return d.name+" · "+workspaceTitle(files.spaces,d.workspace)+" · v"+d.version+(d.status==="partial"?" · 일부 추출":"");
}
function FileChoices({options,files}:{options:Doc[];files:MaterialFiles}) {
  return <>{options.map(d=><option key={d.id} value={d.id}>{edition(d,files)}</option>)}</>;
}

export function SkillMaterials({attachments,files,update,run,sharing=false,draft=false}:{
  attachments:Attachment[]; files:MaterialFiles; update:(attachments:Attachment[])=>void;
  run:(work:()=>Promise<void>)=>void; sharing?:boolean; draft?:boolean;
}) {
  const picker=useRef<HTMLInputElement>(null);
  const upload=(file:File)=>run(async()=>{
    const source=await files.keep(file);
    if(attachments.some(a=>(a.source||a.original)===source))throw Error("이미 선택한 자료입니다.");
    update([...attachments,{name:file.name,source,role:"knowledge",share:false}]);
  });
  const choices=files.library.filter(d=>(d.approved || d.pending) && !attachments.some(a=>(a.source||a.original)===d.id));
  const change=(index:number,patch:Partial<Attachment>)=>update(attachments.map((a,i)=>i===index?{...a,...patch}:a));
  return <div className="skill-materials">
    <div className="skill-subheading"><b>{draft?"초안에 쓸 자료":"참고 자료"} · {attachments.length}/{MAX_MATERIALS}</b>
      <input type="file" hidden ref={picker} onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";if(file)upload(file);
      }}/>
      <button className="secondary" disabled={attachments.length>=MAX_MATERIALS} onClick={()=>picker.current?.click()}>
        <Icon name="clip" size={16}/>파일 올리기
      </button>
    </div>
    {attachments.length<MAX_MATERIALS && <select aria-label="자료 선택" value="" onChange={e=>{
      const file=choices.find(d=>d.id===e.target.value);
      if(file)update([...attachments,{source:file.id,name:file.name,role:"knowledge",share:false}]);
    }}><option value="">업무공간에서 자료 선택</option><FileChoices files={files} options={choices}/></select>}
    {attachments.map((a,i)=>{
      const source=files.library.find(d=>d.id===(a.source||a.original));
      return <div className="skill-material" key={a.id||a.source}>
      <span>{source?edition(source,files):a.name}{a.available===false && <small role="alert"> · 사용 불가</small>}</span>
      <select aria-label={a.name+" 용도"} value={a.role} onChange={e=>change(i,{role:e.target.value as Attachment["role"]})}>
        {Object.entries(roles).map(([k,v])=><option key={k} value={k}>{draft && k==="example"?"완성 문서 · 모범 사례":v}</option>)}
      </select>
      <button className="icon-btn" aria-label={a.name+" 제외"} onClick={()=>update(attachments.filter((_,n)=>n!==i))}><Icon name="cross" size={16}/></button>
      {source && source.pending && <button type="button" className="secondary" disabled={files.pending}
        onClick={()=>void files.permit(source.id,true)}>이 파일 모델 전송 허용</button>}
      {sharing && <label><input type="checkbox" aria-label={a.name+" 공유"} checked={a.share}
        onChange={e=>change(i,{share:e.target.checked})}/>이 자료도 공유</label>}
    </div>;})}
    <small>올린 파일은 업무공간에 남습니다. {draft?"초안 자료는 시험이나 저장할 스킬에 자동으로 포함되지 않습니다.":"연결한 자료는 다른 업무공간과 모델에서도 스킬 사용 시 필요한 부분만 참조합니다."}</small>
  </div>;
}

export function skillUseLabel(key:string,activeSkill?:string) {
  return activeSkill===key?"적용 중":activeSkill?"이 스킬로 교체":"이번 요청에 사용";
}

export function PersonalSkill({auth,library,activeSkill,selected,files,back,close,pick,studio}:{
  activeSkill?:string;
  auth:HostAccess; library:PersonalCatalog; selected:PersonalSummary; studio?:(s:Skill)=>void; files:WritingFiles;
  back:()=>void; close:()=>void; pick:(choice:WritingChoice)=>void;
}) {
  const [skill,set]=useState<Skill>();
  const [edit,editing]=useState(false);
  const catalog=useMarketSources(auth,files.studio?.model,files.workspace,!!skill?.connection && !edit);
  const source=catalog.items.find(s=>s.id===skill?.connection?.id);
  const [emails,addresses]=useState("");
  const [busy,working]=useState(false);
  const [error,issue]=useState("");
  const [notice,notify]=useState("");
  const [dirty,touched]=useState(false);
  const load=(next:Skill)=>{
    set(next);addresses(next.emails.join(", "));editing(false);touched(false);
  };
  useEffect(()=>{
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
  function manage(item:Skill, action:"add"|"remove"|"auto"){
    void run(async()=>{
      const pin=version(item);
      if(action==="auto")await hostApi(auth,"personal-automatic",{...pin,enabled:!item.automatic});
      else await hostApi(auth,"personal-add",{...pin,added:action==="add"});
      load(await hostApi<Skill>(auth,"personal-get",{key:item.key}));
      notify(action==="remove"?"내 도구에서 제거했습니다.":action==="add"?"내 도구에 추가했습니다.":"자동 선택 설정을 저장했습니다.");
    });
  }
  const recipients=[...new Set(emails.toLowerCase().split(/[\s,;]+/).filter(Boolean))];
  function save(item:Skill) {
    void run(async()=>{
      const next=await saveSkill(auth,item,item.attachments,item,recipients);
      load(next);notify("저장했습니다.");
    });
  }
  const allowAll=library.canShareAll;
  const paused=skill?.owned && skill.audience!=="private" && (library.directPolicy==="market" ||
    (skill.audience==="all" && !allowAll));
  const sharing=skill && skill.audience!=="private" && !paused;
  const sharedFiles=skill?.attachments.filter(a=>a.share)??[];
  const team=library.teams.find(t=>t.id===skill?.team);
  const target=skill?.audience==="people"?`특정인 ${recipients.length}명`:
    skill?.audience==="workspace"?(team?`${team.title} 구성원`:"업무공간 미선택"):"갈피 전체 회원";
  const unavailable=skill?.attachments.some(a=>a.available===false);
  const blocked=skill && blockedFiles(files,skill.attachments);
  const ready=skill && !paused && !blocked && !unavailable && validFields(skill) && (skill.audience!=="people" || recipients.length>0)
    && (skill.audience!=="workspace" || !!team);
  return <Modal title={edit?"스킬 수정":skill?.owned?"내 스킬":"공유 스킬"}
      variant="writing-panel" close={()=>leave(close)}>
    <div className="panel-body" key={String(edit)}>
      <button className="writing-back" disabled={busy} onClick={()=>leave(back)}><Icon name="arrow" size={15}/>스킬 목록</button>
      {!skill && !error && <p role="status">스킬을 불러오는 중…</p>}
      {skill && (edit ? <fieldset className="skill-form" disabled={busy}>
        <SkillFields fields={skill} change={update}/>
        <MarketEditor auth={auth} value={skill} model={files.studio?.model} workspace={files.workspace} onChange={update}/>
        {library.canShare && <>
          {library.directPolicy==="org" && <small>같은 기관의 사용자만 직접 공유받을 수 있습니다. 업무공간에도 이 제한이 적용됩니다.</small>}
          {library.directPolicy==="market" && <small>직접 공유가 중지됐습니다. 나만 사용으로 저장한 뒤 마켓에 게시를 신청하세요.</small>}
          <label>공유 범위
            <select value={skill.audience} onChange={e=>update({audience:e.target.value as Audience,
              attachments:skill.attachments.map(a=>({...a,share:false}))})}>
              {paused && skill.audience==="all" && <option value="all" disabled>전체 공유 중지됨</option>}
              {Object.entries(audiences).filter(([k])=>k!=="all" || allowAll).map(([k,v])=>
                <option key={k} value={k} disabled={library.directPolicy==="market" && k!=="private"}>{v}</option>)}
            </select>
          </label>
          {paused && <p className="writing-need" role="alert">직접 공유가 중지되었습니다. 다른 범위를 선택하면 저장할 수 있습니다.</p>}
          <small>수정한 지침과 자료는 직접 공유 대상에게 적용됩니다. 마켓에는 기존 게시본이 유지됩니다. 변경본은 업무도구에서 별도로 게시하세요.</small>
          {skill.audience==="people" && skill.sharingPaused && !paused &&
            <small>기존 대상 중 직접 공유가 제한된 계정이 있습니다. 받는 사람을 확인하세요.</small>}
          {skill.audience==="people" && <label>공유할 이메일
            <textarea aria-label="공유할 이메일" value={emails} onChange={e=>{addresses(e.target.value);touched(true);issue("");}}
              placeholder="갈피에 가입한 이메일을 쉼표나 줄바꿈으로 구분해 입력하세요"/>
            <small>중복을 제외한 공유 대상 {recipients.length}명</small>
          </label>}
          {skill.audience==="workspace" && <label>공유할 업무공간
            <select value={skill.team} onChange={e=>update({team:e.target.value})}>
              <option value="">{library.teams.length?"참여 중인 업무공간 선택":"공유 업무공간이 없습니다"}</option>
              {library.teams.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}
            </select>
          </label>}
        </>}
        <SkillMaterials files={files} attachments={skill.attachments} sharing={sharing}
          run={run} update={attachments=>update({attachments})}/>
        {sharing && <div className="writing-need" aria-live="polite" style={{overflowWrap:"anywhere"}}>
          <b>직접 공유 · {target}</b>
          이름·사용 시점·지침·업무 분류{skill.connection?"·자료원 참조":""}를 전달합니다.<br/>
          {sharedFiles.length?`함께 공유할 자료 ${sharedFiles.length}개 · ${sharedFiles.map(a=>a.name).join(", ")}`:"함께 공유할 자료 없음"}<br/>
          개인 대화와 메모리는 제외됩니다. 수신자가 복제한 사본은 회수할 수 없습니다.
        </div>}
      </fieldset> : <div className="skill-details">
        <h3>{skill.title}</h3><p>{skill.description}</p>
        <div className="market-meta">
          <span>{skill.viaMarket?"업무도구 마켓":paused?"직접 공유 중지됨":audiences[skill.audience]}</span>
          {skill.outputType && <span>{skill.outputType}</span>}
          {skill.tags?.map(t=><span key={t}>#{t}</span>)}
        </div>
        {paused && <p className="writing-need">관리자 설정으로 직접 공유가 중지되었습니다. 수정에서 공유 범위를 변경할 수 있습니다. 기존 마켓 게시는 별도로 유지됩니다.</p>}
        {skill.updatedEdition && <p className="writing-need">추가한 스킬이 변경되어 자동 선택을 중지했습니다. 새 내용을 검토한 뒤 다시 추가하세요.</p>}
        {skill.connection && <section className="market-source">
          <h4>자료원 · {skill.connection.required?"필수":"선택"}</h4>
          <p>{skill.connection.purpose}</p>
          {source ? <small>{source.name} · {source.host}<br/>검색어와 선택한 결과의 식별자만 보냅니다. 스킬을 추가해도 자동 조회하지 않습니다.</small> :
            catalog.loading ? <small role="status">이용 권한 확인 중…</small> :
            catalog.error ? <small role="alert">자료원 목록을 불러올 수 없습니다. <button className="market-retry"
              onClick={catalog.retry}>다시 확인</button></small> :
            <small>현재 계정과 모델에서는 이 자료원을 이용할 수 없습니다.{!skill.connection.required && " 조회 없이 사용할 수 있습니다."}</small>}
        </section>}
        <h4>지침</h4><p className="skill-text">{skill.prompt}</p>
        {!!skill.attachments.length && <><h4>참고 자료</h4>{skill.attachments.map(a=>
          <p key={a.id}>{a.name} · {roles[a.role]}{a.available===false && " · 사용 불가"}{skill.owned&&sharing && (a.share?" · 공유":" · 나만 사용")}</p>)}</>}
        <div className="market-tools">
          <b>{skill.owned || skill.added ? "내 도구" : "공유받은 스킬"}</b>
          {skill.owned || skill.added ? <>
            <small>{skill.automatic ? "관련 요청에서 자동 선택할 수 있습니다." : "직접 선택할 때만 사용합니다."}</small>
            <button className="secondary" disabled={busy} onClick={()=>manage(skill,"auto")}>
              {skill.automatic?"자동 선택에서 제외":"자동 선택에 추가"}</button>
          </> : <>
            <small>이 판본을 추가하면 관련 요청에서 자동 선택할 수 있습니다. 원본이 바뀌면 다시 확인해야 합니다.</small>
            <button className="secondary" disabled={busy} onClick={()=>manage(skill,"add")}>
              {skill.updatedEdition?"새 판본으로 다시 추가":"내 도구에 추가"}</button>
          </>}
          {!skill.owned && (skill.added || skill.updatedEdition) && <button className="secondary"
            disabled={busy} onClick={()=>manage(skill,"remove")}>내 도구에서 제거</button>}
        </div>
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
          {studio && <button className="secondary" disabled={busy || unavailable} onClick={()=>studio(skill)}>만들기에서 편집</button>}
        </>:<>
          <button className="secondary" disabled={busy} onClick={()=>void run(async()=>{
            load(await hostApi<Skill>(auth,"personal-copy",version(skill)));
            notify("나만 사용하는 사본을 만들었습니다.");editing(true);
          })}>내 스킬로 복제</button>
        </>}
        <button className="primary" disabled={busy || unavailable || !!skill.connection?.required && !source} onClick={()=>pick(skillChoice(skill))}>{skillUseLabel(skill.key,activeSkill)}</button>
      </>)}
    </div>
  </Modal>;
}
