import type {SourceGroup} from "./AutoSources";

// Per-tab hints only. Never store a grant, document body, editor selection or send action.
export type DraftFile={id:string; name:string; version:number};
export type DraftSkill="off"|"reselect"|{key:string;sha256:string};
export type DraftGap={name:string;at:number};
export type NeedsReview="selection"|"source"|"invalid";
export type DraftContext={
  model?:string;review?:NeedsReview;files:DraftFile[];gaps?:DraftGap[];skill?:DraftSkill;workspace:string;
  autoSources?:SourceGroup[];searchMode?:"conversation"|"web";
};

export type ComposerDraft={text:string;context?:DraftContext;correction?:boolean};

export function draftFiles(ids:string[],restored:ReadonlyMap<string,DraftFile>,catalog:ReadonlyMap<string,DraftFile>) {
  return ids.map(id=>{
    const file=restored.get(id) ?? catalog.get(id);
    return {id,name:file?.name ?? "첨부 자료",version:file?.version ?? 0};
  });
}

export function draftFileIssue<T extends DraftFile & {approved:number;pending?:boolean}>(
  file:T|undefined, prior:DraftFile|undefined, direct:boolean, scopeIssue:(file:T)=>string,
) {
  if(!file)return "파일에 접근할 수 없습니다. 업무공간에서 권한을 확인하거나 첨부에서 제외하세요.";
  if(prior && (prior.id!==file.id || prior.version!==file.version))
    return "선택한 버전을 확인할 수 없습니다. 원하는 버전을 다시 첨부하거나 제외하세요.";
  const scope=scopeIssue(file);
  if(scope)return scope;
  if(!file.approved && !(direct && file.pending))
    return direct ? "AI 사용이 차단됐습니다. 업무공간에서 차단을 해제하거나 첨부에서 제외하세요." :
      "첨부한 자료의 전송을 먼저 허용해 주세요.";
  return "";
}

export function unavailableFile<T extends DraftFile & {approved:number;pending?:boolean}>(
  file:T|undefined, prior:DraftFile|undefined, direct:boolean, scopeIssue:(file:T)=>string,
) {
  return !!draftFileIssue(file,prior,direct,scopeIssue);
}

function hasContents(text:string,context:DraftContext) {
  return !!(text || context.files.length || context.gaps?.length || context.skill || context.review);
}

export function encodeDraft(text:string, context:DraftContext) {
  return hasContents(text,context)
    ? JSON.stringify({...context,text}) : "";
}

// When sending a new question the submitted choices belong to that question.
// During regeneration the existing draft is unrelated to the turn being retried.
export function outgoingDraft(text:string,context:DraftContext,correction:boolean,submitted:boolean):ComposerDraft {
  if(submitted)return {text,context:{model:context.model,files:[],workspace:""}};
  return {text,context,correction};
}

export function draftMode(direct:boolean,studio:boolean,submitted:boolean,keep:boolean) {
  if(studio)return "clear";
  if(keep)return "keep";
  if(!direct)return "clear";
  return submitted ? "submitted" : "restore";
}

export async function resolveDraftSkill<T>(skill:DraftSkill|undefined,
  resolve?: (key:string,sha256:string)=>Promise<T|undefined>) {
  if(!skill || skill==="off")return {choice:skill,lost:false};
  if(typeof skill==="object" && resolve){
    try {
      const choice=await resolve(skill.key,skill.sha256);
      if(choice)return {choice,lost:false};
    }catch{ /* Unavailable or changed. Don't silently send with a different skill. */ }
  }
  return {choice:undefined,lost:true};
}

export function decodeDraft(raw:string,text=""):ComposerDraft {
  if(!raw)return {text};
  try{
    const data=JSON.parse(raw);
    const {files,gaps,skill,workspace,review,model,autoSources,searchMode}=data;
    if(typeof data.text==="string")text=data.text;
    if(Array.isArray(files) && files.every(f=>typeof f?.id==="string" && /^D[a-f0-9]{16}$/.test(f.id)
      && typeof f.name==="string" && Number.isSafeInteger(f.version) && f.version>0) &&
      new Set(files.map(f=>f.id)).size===files.length && typeof workspace==="string" &&
      (gaps===undefined || (Array.isArray(gaps) && gaps.every(g=>typeof g?.name==="string" && Number.isSafeInteger(g.at) && g.at>=0))) &&
      (model===undefined || (typeof model==="string" && /^[a-z][a-z0-9_]*$/.test(model))) &&
      (searchMode===undefined || searchMode==="conversation" || (searchMode==="web" && !!model)) &&
      (autoSources===undefined || (Array.isArray(autoSources) &&
        autoSources.every(g=>g==="law"||g==="data"||g==="kosis") && new Set(autoSources).size===autoSources.length)) &&
      (review===undefined || review==="selection" || review==="source" || review==="invalid") &&
      (skill===undefined || skill==="off" || skill==="reselect" ||
        (typeof skill?.key==="string" && typeof skill.sha256==="string" && /^[a-f0-9]{64}$/.test(skill.sha256))))
      return {text,context:{
        files:files.map(({name,version,id}:DraftFile)=>({name,version,id})),
        gaps:gaps?.map(({name,at}:DraftGap)=>({name,at})),
        skill:typeof skill==="object"?{key:skill.key,sha256:skill.sha256}:skill,
        review,workspace,model,...(autoSources===undefined?{}:{autoSources}),
        ...(searchMode===undefined?{}:{searchMode}),
      }};
  }catch{ /* Never silently drop an unreadable selection. */ }
  return {text,context:{files:[],review:"invalid",workspace:""}};
}

export function fileScopeIssue(file:{workspace?:string|null}, scope:string,
  spaces?:{name:string;title?:string;discoverable:boolean}[], discover=false){
  if(file.workspace===null)return "처음 첨부한 대화에서만 사용할 수 있습니다.";
  if(!file.workspace || file.workspace===scope)return "";
  const target=spaces?.find(s=>s.name===file.workspace);
  if(!scope && discover && target?.discoverable)return "";
  return "이 대화의 업무 범위와 다릅니다. ‘"+(target?.title||file.workspace)+"’에서 새 대화를 시작하세요.";
}

export function composerDrafts(account?:string|null) {
  const pending=new Map<string,ComposerDraft>();
  const prefix = "galpi:unsent:" + account + ":";
  const last = prefix+"active/chat";
  function read(id:string){
    try { return account ? sessionStorage.getItem(prefix+id) ?? "" : ""; }
    catch { return ""; }
  }
  function write(id:string, text:string) {
    if (!account) return true;
    try {
      if (text) sessionStorage.setItem(prefix+id,text);
      else sessionStorage.removeItem(prefix+id);
      return true;
    } catch { return false; }
  }
  // Preserve the last complete record on a quota error, including the legacy
  // text key. In-memory corrections never become reusable approvals on reload.
  function save(id:string,record:string) {
    if(!write("context/"+id,record))return false;
    return write(id,"");
  }
  function discard(id:string){
    pending.delete(id);
    return save(id,"");
  }
  return {
    read,write,save,discard,
    stash(id:string,draft:ComposerDraft) {
      // A cleared composer must not fall back to an older non-empty disk copy.
      if (draft.context && hasContents(draft.text,draft.context)) pending.set(id,draft);
      else discard(id);
    },
    restore(id:string):ComposerDraft {
      return pending.get(id) ?? decodeDraft(read("context/"+id),read(id));
    },
    consumed(id:string,draft:ComposerDraft) {
      if(pending.get(id)===draft)pending.delete(id);
    },
    bindDocument(id:string,record:string) {
      // Copy first. Failure must leave the original unbound question recoverable.
      return save(id,record) && discard("");
    },
    remember(id:string|undefined, home:string) {
      if (!account) return;
      try {
        if (id) sessionStorage.setItem(last,JSON.stringify({id,home}));
        else sessionStorage.removeItem(last);
      } catch { /* The live conversation remains available. */ }
    },
    resume(models:string[]):{id:string;home:string}|undefined {
      if (!account) return;
      try {
        const value=JSON.parse(sessionStorage.getItem(last)??"null");
        if(typeof value?.id==="string" && /^C[a-f0-9]{16}$/.test(value.id) && models.includes(value.home))
          return {id:value.id,home:value.home};
      } catch { /* Ignore unavailable or malformed tab state. */ }
    },
    clear() {
      pending.clear();
      if (!account) return;
      try {
        for (const key of Object.keys(sessionStorage))
          if (key.startsWith(prefix)) sessionStorage.removeItem(key);
      } catch { /* Storage disabled. */ }
    }
  };
}

// Local display only. Never rename a server conversation with unsent content.
export function draftPreview(text:string, context?:DraftContext) {
  const line=text.trim().split(/\r?\n/,1)[0].trim();
  const file=context?.files[0];
  const label=line || (file ? file.name+" · v"+file.version : context?.gaps?.[0]?.name)
    || (context?.skill && context.skill!=="off" ? "작성 스킬 선택" : "");
  const chars=Array.from(label);
  return chars.length>40 ? chars.slice(0,40).join("")+"…" : label;
}
