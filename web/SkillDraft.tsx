import {useState} from "react";
import {createPortal} from "react-dom";
import type {Turn} from "./chatTypes";
import {explain, hostApi, type HostAccess} from "./onedit";
import {blockedFiles, roles, saveSkill, SkillFields, SkillMaterials, skillChoice, validFields,
  type Attachment, type Fields, type MaterialFiles, type PersonalSummary} from "./PersonalSkills";
import {Icon, Modal} from "./ui";
import type {WritingChoice} from "./WritingSkills";

// Split only a recognizable draft. Free-form replies must remain editable in full.
function draftFields(answer:string):Fields {
  const lines=answer.trim().split(/\r?\n/);
  const title=lines[0].replace(/^#+\s*/,"").trim();
  if(/^#\s+/.test(lines[0])) {
    const rest=lines.slice(1).join("\n").trim();
    const usage=rest.match(/^(?:\*\*)?사용\s*시점(?:\*\*)?\s*[:：](?:\*\*)?[ \t]*(.*)\n/);
    const body=usage ? rest.slice(usage[0].length).trim() : rest;
    const prompt=body.replace(/^##\s+지침[ \t]*\n/,"").trim();
    if(prompt && (!usage || usage[1].trim()))return {title,description:usage?.[1].trim() || "",prompt};
  }
  return {title:title.slice(0,80),description:"",prompt:answer};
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

export function SkillDraft({turn,download,disabled,auth,home,refresh,files,pick}:{
  turn:Turn; download:(b:Blob,name:string)=>void; disabled:boolean;
  auth:HostAccess; home:string; refresh:()=>Promise<void>; files:MaterialFiles; pick?:(choice:WritingChoice)=>void;
}) {
  const [open,show]=useState(false);
  const [fields,change]=useState(()=>draftFields(turn.answer));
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
    if(!personal && files.loadLibrary)void run(files.loadLibrary);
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
  const sources=open && !personal ? sourceMaterials(turn,files).filter(a=>!attachments.some(b=>a.source===b.source)) : [];
  const canExport=!!fields.prompt.trim() && !!fields.title.trim() && !saving;
  return <>
    <button className="doc-card" disabled={disabled} onClick={review}>
      <span className="doc-icon"><Icon name="book"/></span>
      <span><b>작성 스킬 검토</b><small>이름·사용 시점·지침과 참고 자료를 확인하고 저장</small></span>
      <Icon name="arrow" size={16}/>
    </button>
    {open && createPortal(<Modal title="작성 스킬 검토" variant="writing-panel" close={()=>!saving && show(false)}>
      <div className="panel-body">
        <p>다른 업무에도 적용할 수 있도록 일회성 조건과 실명·연락처·실적을 지워 주세요. 원래 답변과 첨부는 유지됩니다.</p>
        <fieldset className="skill-form skill-review" disabled={saving || !!personal}>
          <SkillFields fields={fields} review change={patch=>{issue("");change(f=>({...f,...patch}));}}/>
          {!!sources.length && <div className="skill-source-options">
            <b>초안에 쓴 자료</b>
            <small>저장 후에도 계속 참고할 자료만 연결하세요.</small>
            {sources.map(a=><button key={a.source} className="secondary" disabled={attachments.length>=6}
              onClick={()=>attach([...attachments,a])}>
              <Icon name="plus" size={15}/>{a.name} · {roles[a.role]} 연결
            </button>)}
          </div>}
          <SkillMaterials files={files} run={run} attachments={attachments} update={attach}/>
        </fieldset>
        <p className="writing-aside" role="status">{personal ? "나만 사용하는 스킬로 저장했습니다. 스킬 메뉴에서 수정하거나 공유할 수 있습니다." :
          saved===markdown ? home+"에 지침 사본을 저장했습니다." :
          "내 스킬은 나만 사용으로 저장됩니다. 선택한 참고 자료만 연결하며, 대화와 메모리는 포함하지 않습니다. 다운로드와 업무공간 저장에는 지침 문서만 포함됩니다."}</p>
        {blocked && <p role="alert">연결할 자료의 모델 전송을 허용하거나 목록에서 제외해 주세요.</p>}
        {notice && <div role="alert">{notice}</div>}
      </div>
      <div className="doc-foot skill-actions">
        <button className="secondary" disabled={!canExport} onClick={getFile}><Icon name="download" size={16}/>다운로드</button>
        <button className="secondary" disabled={!canExport || markdown===saved} onClick={saveCopy}>
          {markdown===saved ? "저장 완료" : "업무공간에 저장"}</button>
        {personal ? <>
          <button className="secondary" onClick={()=>show(false)}>확인</button>
          {pick && <button className="primary" disabled={disabled} onClick={()=>{show(false);pick(skillChoice(personal));}}>이번 요청에 사용</button>}
        </> : <button className="primary" disabled={!validFields(fields) || saving || blocked || files.pending}
          onClick={()=>void run(async()=>created(await saveSkill(auth,fields,attachments)))}>내 스킬로 저장</button>}
      </div>
    </Modal>,document.body)}
  </>;
}
