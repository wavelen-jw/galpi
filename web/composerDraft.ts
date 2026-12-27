// Per-tab hints only. Never store a grant, document body, editor selection or send action.
export type DraftFile={id:string; name:string; version:number};
export type DraftSkill="off"|"reselect"|{key:string;sha256:string};
export type DraftGap={name:string;at:number};
export type DraftContext={files:DraftFile[];gaps?:DraftGap[];skill?:DraftSkill;workspace:string};

export function parseDraft(raw:string):DraftContext|undefined {
  if(!raw)return;
  try{
    const {files,gaps,skill,workspace}=JSON.parse(raw);
    if(Array.isArray(files) && files.every(f=>typeof f?.id==="string" && /^D[a-f0-9]{16}$/.test(f.id)
      && typeof f.name==="string" && Number.isSafeInteger(f.version) && f.version>0) &&
      new Set(files.map(f=>f.id)).size===files.length && typeof workspace==="string" &&
      (gaps===undefined || (Array.isArray(gaps) && gaps.every(g=>typeof g?.name==="string" && Number.isSafeInteger(g.at) && g.at>=0))) &&
      (!skill || skill==="off" || skill==="reselect" ||
        (typeof skill.key==="string" && typeof skill.sha256==="string" && /^[a-f0-9]{64}$/.test(skill.sha256))))
      return {files,...(gaps?{gaps}:{}),skill,workspace};
  }catch{ /* Never silently drop an unreadable selection. */ }
  return {files:[],skill:"reselect",workspace:""};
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
  return {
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
    read(id:string) {
      try { return account ? sessionStorage.getItem(prefix+id) ?? "" : ""; }
      catch { return ""; }
    },
    write(id:string, text:string) {
      if (!account) return;
      try {
        if (text) sessionStorage.setItem(prefix+id,text);
        else sessionStorage.removeItem(prefix+id);
      } catch { /* Storage may be disabled or full. Keep the live composer. */ }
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
