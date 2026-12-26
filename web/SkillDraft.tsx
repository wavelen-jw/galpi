import {useImperativeHandle, useState, type Ref} from "react";
import {createPortal} from "react-dom";
import type {Turn} from "./chatTypes";
import {explain, hostApi, type HostAccess} from "./onedit";
import {audiences, blockedFiles, MAX_MATERIALS, roles, saveSkill, SkillFields, SkillMaterials, skillChoice, validFields,
  type Attachment, type Fields, type MaterialFiles, type PersonalSummary, type Skill} from "./PersonalSkills";
import {Icon, Modal} from "./ui";
import type {WritingChoice} from "./WritingSkills";

// Split only a recognizable draft. Free-form replies must remain editable in full.
function draftFields(answer:string,original?:Skill):Fields {
  const lines=answer.trim().split(/\r?\n/);
  const title=lines[0].replace(/^#+\s*/,"").trim();
  if(/^#\s+/.test(lines[0])) {
    const rest=lines.slice(1).join("\n").trim();
    const usage=rest.match(/^(?:\*\*)?사용\s*시점(?:\*\*)?\s*[:：](?:\*\*)?[ \t]*(.*)\n/);
    const body=usage ? rest.slice(usage[0].length).trim() : rest;
    const prompt=body.replace(/^##\s+지침[ \t]*\n/,"").trim();
    if(prompt && (!usage || usage[1].trim()))return {title,description:usage?.[1].trim() || original?.description || "",prompt};
  }
  return {title:original?.title || title.slice(0,80),description:original?.description || "",prompt:answer};
}

const labels={title:"이름",description:"사용 시점",prompt:"지침"};
const fieldNames=Object.keys(labels) as (keyof Fields)[];

// Keep unchanged lines as anchors so an unintended rewording can be
// rejected independently of a requested addition. Fall back to one block
// on very fragmented text rather than allocating an unbounded matrix.
function differences(before:string,after:string) {
  const a=before.split("\n"), b=after.split("\n");
  const parts:{before:string; after:string; restore:()=>string}[]=[];
  const add=(i:number,j:number,endA:number,endB:number)=>{
    if(i===endA && j===endB)return;
    const original=a.slice(i,endA);
    parts.push({before:original.join("\n"),after:b.slice(j,endB).join("\n"),
      restore:()=>[...b.slice(0,j),...original,...b.slice(endB)].join("\n")});
  };
  if(a.length*b.length>100_000){
    add(0,0,a.length,b.length);
    return parts;
  }
  const same=Array.from({length:a.length+1},()=>new Uint16Array(b.length+1));
  for(let i=a.length-1;i>=0;i--)for(let j=b.length-1;j>=0;j--)
    same[i][j]=a[i]===b[j] ? 1+same[i+1][j+1] : Math.max(same[i+1][j],same[i][j+1]);
  let i=0,j=0,x=0,y=0;
  while(i<a.length && j<b.length) {
    if(a[i]===b[j]){
      add(x,y,i,j);
      x=++i;
      y=++j;
    }else if(same[i+1][j]>=same[i][j+1])i++;
    else j++;
  }
  add(x,y,a.length,b.length);
  return parts;
}

function sourceMaterials(turn:Turn,files:MaterialFiles):Attachment[] {
  const draft=turn.receipts?.find(r=>r.writingSkill?.kind==="draft")?.writingSkill;
  if(!draft || draft.draft==="conversation")return [];
  const assigned=draft.roles?.split(",");
  return turn.attachments.flatMap((source,i)=>{
    const file=files.library.find(d=>d.id===source && (d.approved || d.pending));
    if(!file)return [];
    const role=draft.template===source || draft.draft==="template" ? "template" :
      draft.example===source || draft.draft==="example" ? "example" : assigned?.[i];
    return [{source,name:file.name,share:false,role:role==="example" || role==="template" ? role : "knowledge"}];
  });
}

export function SkillDraft({turn,download,disabled,auth,home,refresh,files,pick,onSaved,reviewRef}:{
  turn:Turn; download:(b:Blob,name:string)=>void; disabled:boolean;
  auth:HostAccess; home:string; refresh:()=>Promise<void>; files:MaterialFiles; pick?:(choice:WritingChoice)=>void;
  onSaved?:()=>void; reviewRef?:Ref<()=>void>;
}) {
  const proof=turn.receipts?.find(r=>r.writingSkill?.kind==="draft")?.writingSkill;
  const editing=proof?.draft==="edit" || (proof?.draft==="revise" && !!proof.key);
  const label=editing?"스킬 변경 내용 검토":"작성 스킬 검토";
  const [open,show]=useState(false);
  const [original,load]=useState<Skill>();
  const [edits,change]=useState<Partial<Fields>>({});
  const fields={...draftFields(turn.answer,original),...edits};
  const changed=original ? fieldNames.filter(k=>original[k]!==fields[k].trim()) : [];
  const [attachments,attach]=useState<Attachment[]>([]);
  const [personal,created]=useState<PersonalSummary>();
  const [saving,busy]=useState(false);
  const [saved,mark]=useState("");
  const [notice,issue]=useState("");
  const blocked=blockedFiles(files,attachments);
  const markdown=["# "+fields.title.trim(),fields.description.trim() && "사용 시점: "+fields.description.trim(),
    "\n## 지침",fields.prompt.trim()].filter(Boolean).join("\n");
  async function run(work:()=>Promise<void>){
    if(saving)return;
    busy(true);issue("");
    try {await work();}catch(err){issue(explain(err));}finally{busy(false);}
  }
  function review(){
    show(true);
    if(personal)return;
    if(editing){
      load(undefined);
      void run(async()=>{
        if(!proof.key || !proof.sha256)throw Error("editor_writing_changed");
        const current=await hostApi<Skill>(auth,"personal-get",{key:proof.key});
        if(!current.owned || current.key!==proof.key)throw Error("editor_skill_access");
        if(current.sha256!==proof.sha256)throw Error("editor_writing_changed");
        if(current.attachments.some(a=>a.available===false))throw Error("스킬 메뉴에서 사용할 수 없는 자료를 교체한 뒤 다시 수정하세요.");
        load(current);
      });
    } else if(files.loadLibrary)void run(files.loadLibrary);
  }
  useImperativeHandle(reviewRef,()=>review);
  function save(){
    if(editing && !original)return;
    void run(async()=>{
      created(await saveSkill(auth,fields,original?.attachments ?? attachments,original,original?.emails));
      onSaved?.();
    });
  }
  function saveCopy(){
    void run(async()=>{
      await hostApi(auth,"writing-save",{turn:turn.id,markdown});
      mark(markdown);
      try {await refresh();}
      catch {issue("저장은 완료됐습니다. 업무공간을 다시 열어 목록을 확인하세요.");}
    });
  }
  function getFile(){
    const stem=fields.title.replace(/[^가-힣A-Za-z0-9 _-]/g,"").trim().slice(0,48);
    download(new Blob([markdown+"\n"],{type:"text/markdown;charset=utf-8"}),(stem || "갈피")+"-작성스킬.md");
  }
  const sources=open && !personal && !editing ? sourceMaterials(turn,files).filter(a=>!attachments.some(b=>a.source===b.source)) : [];
  const canExport=!!fields.prompt.trim() && !!fields.title.trim() && !saving;
  return <>
    <button className="doc-card" disabled={disabled} onClick={review}>
      <span className="doc-icon"><Icon name="book"/></span>
      <span><b>{label}</b><small>{personal?"저장 완료 · "+personal.title:editing?
        "기존 스킬과 수정안을 비교하고 저장":"이름·사용 시점·지침과 참고 자료를 확인하고 저장"}</small></span>
      <Icon name="arrow" size={16}/>
    </button>
    {pick && !personal && <button className="skill-refine" disabled={disabled} onClick={()=>pick({
      spec:{draft:"revise",turn:turn.id},files:[],title:"스킬 다듬기 · "+fields.title,
      hint:"이 답변의 초안에서 바꿀 내용을 입력하세요. 저장 전까지 원본은 유지됩니다."
    })}><Icon name="chat" size={16}/>대화로 다듬기</button>}
    {open && createPortal(<Modal title={label} variant="writing-panel" close={()=>!saving && show(false)}>
      <div className="panel-body">
        {editing && !original && saving && <p role="status">기존 스킬을 확인하고 있습니다.</p>}
        {original && <>
          <div className="writing-need"><b>{original.title} · {audiences[original.audience]}{original.audience==="people" && " "+original.emails.length+"명"}</b>
            기존 공유 범위와 참고 자료 {original.attachments.length}개를 유지합니다.
            {original.audience!=="private" && " 저장한 이름·사용 시점·지침은 공유 대상에게 바로 보입니다. 개인 대화와 메모리는 전달되지 않습니다."}
          </div>
          {changed.map(key=><div key={key}><h4>{labels[key]}</h4>
            {differences(original[key],fields[key].trim()).map((part,i)=><div key={i}>
              <div className="skill-compare">
                <div><small>변경 전</small>{part.before || "없음"}</div>
                <div><small>변경 후</small>{part.after || "없음"}</div>
              </div>
              {!personal && <button className="writing-back" disabled={saving}
                onClick={()=>change(prev=>({...prev,[key]:part.restore()}))}>이 변경 취소</button>}
            </div>)}
          </div>)}
          {!changed.length && <p>저장된 스킬과 같은 내용입니다.</p>}
        </>}
        {(!editing || original) && <>
        <p>다른 업무에도 적용할 수 있도록 일회성 조건과 실명·연락처·실적을 지워 주세요. 원래 답변과 첨부는 유지됩니다.</p>
        <fieldset className="skill-form skill-review" disabled={saving || !!personal}>
          <SkillFields fields={fields} review change={patch=>{issue("");change(f=>({...f,...patch}));}}/>
          {!!sources.length && <div className="skill-source-options">
            <b>초안에 쓴 자료</b>
            <small>저장 후에도 계속 참고할 자료만 연결하세요.</small>
            {sources.map(a=><button key={a.source} className="secondary" disabled={attachments.length>=MAX_MATERIALS}
              onClick={()=>attach([...attachments,a])}>
              <Icon name="plus" size={15}/>{a.name} · {roles[a.role]} 연결
            </button>)}
          </div>}
          {!editing && <SkillMaterials files={files} run={run} attachments={attachments} update={attach}/>}
        </fieldset>
        {!editing && <p className="writing-aside" role="status">{personal ? "나만 사용하는 스킬로 저장했습니다. 스킬 메뉴에서 수정하거나 공유할 수 있습니다." :
          saved===markdown ? home+"에 지침 사본을 저장했습니다." :
          "내 스킬은 나만 사용으로 저장됩니다. 선택한 참고 자료만 연결하며, 대화와 메모리는 포함하지 않습니다. 다운로드와 업무공간 저장에는 지침 문서만 포함됩니다."}</p>}
        {blocked && <p role="alert">연결할 자료의 모델 전송을 허용하거나 목록에서 제외해 주세요.</p>}
        </>}
      </div>
      <div className="doc-foot skill-actions">
        {notice && <div role="alert">{notice}</div>}
        {editing && personal && <div role="status">변경 사항을 저장했습니다.</div>}
        {!editing && <>
          <button className="secondary" disabled={!canExport} onClick={getFile}><Icon name="download" size={16}/>다운로드</button>
          <button className="secondary" disabled={!canExport || markdown===saved} onClick={saveCopy}>
            {markdown===saved ? "저장 완료" : "업무공간에 저장"}</button>
        </>}
        {personal ? <>
          <button className="secondary" onClick={()=>show(false)}>확인</button>
          {pick && <button className="primary" disabled={disabled} onClick={()=>{show(false);pick(skillChoice(personal));}}>이번 요청에 사용</button>}
        </> : <button className="primary" disabled={!validFields(fields) || saving || blocked ||
          (editing ? !changed.length : files.pending)} onClick={save}>{editing?"변경 사항 저장":"내 스킬로 저장"}</button>}
      </div>
    </Modal>,document.body)}
  </>;
}
