// Per-tab text only. Never replay a file grant, editor selection or send action.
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
