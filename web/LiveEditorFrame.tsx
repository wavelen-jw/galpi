import {useEffect,useLayoutEffect,useRef,type RefObject} from "react";
import {trackLiveFrame} from "./liveFrame";
import {prepared,createLiveFrame,prepareLiveFrame} from "./inviteStartup";
import {canIdleLive,canWarmInParallel,networkHint} from "./editorResources";

// A link can replace the chat tab before private editor admission finishes.
// Start the public, blank UI at idle so that the common engine and the
// versioned live assets survive that navigation. No room or document here.
export function useLiveStandby(origin:string|undefined,account:string|null|undefined,enabled:boolean,personalReady:boolean){
  const warmed=useRef<string|undefined>(undefined);
  const eligible=enabled && (personalReady || canWarmInParallel());
  useEffect(()=>{
    if(!account||!origin){warmed.current=undefined;return;}
    if(!eligible||warmed.current===account||!window.requestIdleCallback)return;
    const connection=networkHint();
    let idle:number|undefined,release:(()=>void)|undefined;
    const schedule=()=>{
      if(idle!==undefined)cancelIdleCallback(idle);
      if(document.hidden){release?.();return;}
      if(warmed.current===account)return;
      idle=requestIdleCallback(()=>{
        if(!canIdleLive())return;
        release=prepareLiveFrame(origin,true,true);
        if(release)warmed.current=account;
      });
    };
    schedule();
    document.addEventListener("visibilitychange",schedule);
    connection?.addEventListener?.("change",schedule);
    return ()=>{
      document.removeEventListener("visibilitychange",schedule);
      connection?.removeEventListener?.("change",schedule);
      if(idle!==undefined)cancelIdleCallback(idle);
      release?.();
    };
  },[origin,account,eligible]);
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
