import { useEffect, useState } from "react";

// Cache only the code module. Rows share a single import and can still
// display plain text while the chunk is coming over the network.
export function deferredModule<T extends object>(load:()=>Promise<T>) {
  let loaded:T | undefined;
  let pending:Promise<T|null> | undefined;
  function preload() {
    return pending ??= load().then(module => loaded=module, () => {
      pending=undefined;
      return null;
    });
  }
  function useModule() {
    const [value,setValue] = useState<T|null|undefined>(()=>loaded);
    useEffect(()=>{
      if (value !== undefined) return;
      let active=true;
      void preload().then(module=>{ if(active) setValue(module); });
      return ()=>{ active=false; };
    },[value]);
    return value;
  }
  return {preload, useModule};
}
