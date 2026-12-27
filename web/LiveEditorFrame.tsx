import {useEffect,useLayoutEffect,useRef,type RefObject} from "react";
import {editorFeatures,editorSandbox} from "./editorFrame";
import {trackLiveFrame} from "./liveFrame";

// This frame has no document or ticket. Its browser-enforced permissions must
// match the destination exactly. Never pool an admitted frame or move it back.
function create(origin:string,sandbox:string){
  const el=document.createElement("iframe");
  el.title="온편집 공동편집";
  el.setAttribute("sandbox",sandbox);
  el.referrerPolicy="no-referrer";
  el.allow=editorFeatures;
  el.src=origin+"/ai/live/";
  return el;
}

type Prepared={el:HTMLIFrameElement;dispose:()=>void;claim:()=>void;stop:()=>void;hold:(idle:boolean)=>()=>void};
let prepared:Prepared|undefined;
type Resources=Navigator & {connection?:{saveData?:boolean;effectiveType?:string};deviceMemory?:number};
export function prepareLiveFrame(origin:string,member:boolean,idle=false){
  if(!("moveBefore" in Element.prototype)||!origin||!URL.canParse?.(origin)||
    new URL(origin).origin!==origin||!origin.startsWith("https://")||
    origin===location.origin||document.hidden||
    (navigator as Resources).connection?.saveData)return;
  if(idle && prepared)return;
  const sandbox=editorSandbox(member,true);
  if(prepared?.el.isConnected && prepared.el.src===origin+"/ai/live/" &&
    prepared.el.getAttribute("sandbox")===sandbox)return prepared.hold(idle);
  prepared?.dispose();
  const el=create(origin,sandbox);
  el.hidden=true;
  el.inert=true;
  const stop=trackLiveFrame(el,origin);
  let timer:number;
  function claim(){
    clearTimeout(timer);
    if(prepared?.el===el)prepared=undefined;
  }
  function dispose(){
    if(prepared?.el!==el)return;
    claim();stop();el.remove();
  }
  let holder=0;
  function hold(background:boolean){
    const current=++holder;
    clearTimeout(timer);
    timer=window.setTimeout(dispose,background?45000:60000);
    return ()=>{
      if(prepared?.el!==el||holder!==current)return;
      // Changing from GuestPage or the invitation dialog to App takes
      // another render. An idle owner must not discard a renewed lease.
      clearTimeout(timer);
      timer=window.setTimeout(dispose,background?0:5000);
    };
  }
  prepared={el,claim,dispose,stop,hold};
  document.body.append(el);
  return hold(idle);
}

// The personal standby already warms the engine. Only after it is ready
// can the desktop briefly pre-assemble one blank live UI, once per login.
// Keep this optional on constrained devices and never contact a room here.
export function useLiveStandby(origin:string|undefined,account:string|null|undefined,enabled:boolean){
  const warmed=useRef<string|undefined>(undefined);
  useEffect(()=>{
    if(!account||!origin){warmed.current=undefined;return;}
    if(!enabled||warmed.current===account||!window.requestIdleCallback)return;
    const nav=navigator as Resources;
    if((nav.deviceMemory??4)<4 || (nav.hardwareConcurrency||4)<4 ||
       /2g|3g/.test(nav.connection?.effectiveType??"") || !matchMedia("(min-width:961px)").matches)return;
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
      el=create(origin,sandbox);
      stop=trackLiveFrame(el,origin);
      mount.append(el);
    }
    frame.current=el;
    return ()=>{frame.current=null;stop();el.remove();};
  },[origin,frame,sandbox,retry]);
  return <div ref={host} style={{display:"contents"}}/>;
}
