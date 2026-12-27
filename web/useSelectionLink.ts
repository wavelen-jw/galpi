import {useEffect,useState} from "react";
import type {Pin} from "./onedit";
import type {SelectionGate} from "./selectionStatus";

type Preview = Awaited<ReturnType<SelectionGate["preview"]>>;
type Link = {key:string;preview?:Preview;failed?:boolean};

// Browser memory only. A later selection, new document or different editor
// must never inherit the previous preview or its dismissal.
export function useSelectionLink(gate:SelectionGate|undefined, enabled:boolean) {
  const [ignored,ignore]=useState<string>();
  const [resolved,resolve]=useState<Link>();
  const key=gate?.key;
  const status=gate?.status;
  const active=enabled && !!gate && !!key && !!status?.canAsk && ignored!==key;
  useEffect(()=>{
    if(!active){resolve(undefined);return;}
    let disposed=false;
    // Avoid taking a snapshot for every intermediate mouse/keyboard movement.
    const timer=setTimeout(()=>{
      if(gate.key!==key||gate.status!==status)return;
      void gate.preview().then(preview=>{
        if(!disposed && gate.matches(preview))resolve({key,preview});
      },()=>{
        if(!disposed && gate.status===status)resolve({key,failed:true});
      });
    },120);
    return ()=>{disposed=true;clearTimeout(timer);};
  },[active,gate,key,status]);
  const dismiss=()=>{ignore(key);resolve(undefined);};
  if(!active)return {dismiss};
  const result=resolved?.key===key ? resolved : undefined;
  const preview=result?.preview && gate.matches(result.preview) ? result.preview : undefined;
  return {dismiss, automatic:{
    preview, failed:result?.failed, canEdit:status.canEdit,
    matches(pin:Pin){
      const snap=pin.snapshot;
      return !!preview && gate.matches(preview) && gate.matches(snap) &&
        preview.start===snap.start && preview.end===snap.end &&
        preview.sourceSha256===snap.sourceSha256 && preview.text===pin.read.text;
    },
  }};
}
