// Per-tab text only. Never replay a file grant, editor selection or send action.
export function composerDrafts(account?:string|null) {
  const prefix = "galpi:unsent:" + account + ":";
  return {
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
