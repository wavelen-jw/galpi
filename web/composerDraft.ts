// Per-tab hints only. Never store a grant, document body, editor selection or send action.
export type DraftFile={id:string; name:string; version:number};
export type DraftSkill="off"|"reselect"|{key:string;sha256:string};
export type DraftGap={name:string;at:number};
export type NeedsReview="selection"|"source"|"invalid";
export type DraftContext={model?:string;review?:NeedsReview;files:DraftFile[];gaps?:DraftGap[];skill?:DraftSkill;workspace:string};

export function decodeDraft(raw:string,text=""):{text:string;context?:DraftContext} {
  if(!raw)return {text};
  try{
    const data=JSON.parse(raw);
    const {files,gaps,skill,workspace,review,model}=data;
    if(typeof data.text==="string")text=data.text;
    if(Array.isArray(files) && files.every(f=>typeof f?.id==="string" && /^D[a-f0-9]{16}$/.test(f.id)
      && typeof f.name==="string" && Number.isSafeInteger(f.version) && f.version>0) &&
      new Set(files.map(f=>f.id)).size===files.length && typeof workspace==="string" &&
      (gaps===undefined || (Array.isArray(gaps) && gaps.every(g=>typeof g?.name==="string" && Number.isSafeInteger(g.at) && g.at>=0))) &&
      (model===undefined || (typeof model==="string" && /^[a-z][a-z0-9_]*$/.test(model))) &&
      (review===undefined || review==="selection" || review==="source" || review==="invalid") &&
      (skill===undefined || skill==="off" || skill==="reselect" ||
        (typeof skill?.key==="string" && typeof skill.sha256==="string" && /^[a-f0-9]{64}$/.test(skill.sha256))))
      return {text,context:{
        files:files.map(({name,version,id}:DraftFile)=>({name,version,id})),
        gaps:gaps?.map(({name,at}:DraftGap)=>({name,at})),
        skill:typeof skill==="object"?{key:skill.key,sha256:skill.sha256}:skill,
        review,workspace,model,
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
  return {
    read,write,
    // A single storage write keeps the last complete question with its own
    // references even on a quota error. Read the earlier split format once.
    restore(id:string) {
      return decodeDraft(read("context/"+id),read(id));
    },
    save(id:string,record:string) {
      if(!write("context/"+id,record))return false;
      return write(id,"");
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
