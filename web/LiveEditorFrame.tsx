import {useEffect,useLayoutEffect,useRef,type RefObject} from "react";
import {trackLiveFrame} from "./liveFrame";
import {prepared,createLiveFrame,prepareLiveFrame} from "./inviteStartup";
import {canIdleLive} from "./editorResources";

// The personal standby already warms the engine. Only after it is ready
// can the desktop briefly pre-assemble one blank live UI, once per login.
// Keep this optional on constrained devices and never contact a room here.
export function useLiveStandby(origin:string|undefined,account:string|null|undefined,enabled:boolean){
  const warmed=useRef<string|undefined>(undefined);
  useEffect(()=>{
    if(!account||!origin){warmed.current=undefined;return;}
    if(!enabled||warmed.current===account||!window.requestIdleCallback)return;
    if(!canIdleLive())return;
    let idle:number|undefined,release:(()=>void)|undefined;
    const schedule=()=>{
      if(idle!==undefined)cancelIdleCallback(idle);
      if(document.hidden){release?.();return;}
      if(warmed.current===account)return;
      idle=requestIdleCallback(()=>{
        release=prepareLiveFrame(origin,true,true);
        if(release)warmed.current=account;
      });
    };
    schedule();
    document.addEventListener("visibilitychange",schedule);
    return ()=>{
      document.removeEventListener("visibilitychange",schedule);
      if(idle!==undefined)cancelIdleCallback(idle);
      release?.();
    };
  },[origin,account,enabled]);
}

export function LiveEditorFrame({frame,origin,sandbox,retry}:{
  frame:RefObject<HTMLIFrameElement|null>;origin:string;sandbox:string;retry:boolean;
}){
  const host=useRef<HTMLDivElement>(null);
  useLayoutEffect(()=>{
    const mount=host.current!;
    const slot=prepared;
    let stop:()=>void;
    let el:HTMLIFrameElement|undefined;
    if(!retry&&slot?.el.isConnected&&slot.el.src===origin+"/ai/live/"&&
       slot.el.getAttribute("sandbox")===sandbox&&"moveBefore" in mount&&typeof mount.moveBefore==="function"){
      slot.claim();
      try{
        mount.moveBefore(slot.el,null);
        stop=slot.stop;
        el=slot.el;
        el.hidden=false;
        el.inert=false;
      }catch{slot.stop();slot.el.remove();}
    }
    if(!el){
      el=createLiveFrame(origin,sandbox);
      stop=trackLiveFrame(el,origin);
      mount.append(el);
    }
    frame.current=el;
    return ()=>{frame.current=null;stop();el.remove();};
  },[origin,frame,sandbox,retry]);
  return <div ref={host} style={{display:"contents"}}/>;
}
