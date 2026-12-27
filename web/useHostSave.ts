import {useLayoutEffect, useRef, type RefObject} from "react";
import {openEditorReference} from "./editorFrame";

// Focus a newly opened editor, never a preloaded or hidden one. If the user
// has already returned to the composer while it loaded, leave them there.
export function useEditorFocus(frame:RefObject<HTMLIFrameElement|null>, origin:string, ready:boolean) {
  useLayoutEffect(()=>{
    if(!ready)return;
    function focus(){
      const el=frame.current;
      if(!el?.getClientRects().length || el.closest("[inert]") || document.activeElement!==document.body ||
         document.querySelector("dialog[open]") || !document.hasFocus())return;
      el.focus({preventScroll:true});
      if(document.activeElement===el)el.contentWindow?.postMessage({type:"galpi-editor-focus"},origin);
    }
    focus();
    if(document.activeElement!==frame.current){
      const tick=requestAnimationFrame(focus);
      return ()=>cancelAnimationFrame(tick);
    }
  },[frame,origin,ready]);
}

// A frame requests the ordinary Galpi save or open dialog. It cannot supply a filename,
// document, target version or proof of success.
export function useHostSave(frame:RefObject<HTMLIFrameElement|null>, origin:string,
  sessionId:string, save:(()=>void)|undefined, open?:()=>void, copyDialog?:()=>void) {
  const commands=useRef({save,open,copyDialog});
  useLayoutEffect(()=>{commands.current={save,open,copyDialog};});
  useLayoutEffect(()=>{
    if(!sessionId)return;
    let active=true;
    const receive=async(event:MessageEvent)=>{
      const el=frame.current;
      if(!el?.contentWindow||event.source!==el.contentWindow||event.origin!==origin||
         !el.getClientRects().length||el.closest("[inert]"))return;
      if(event.data?.type==="galpi-editor-reference"){
        openEditorReference(event.data.url);
        return;
      }
      const copy=event.data?.type==="galpi-editor-copy-dialog";
      if(copy){
        if(!navigator.userActivation?.isActive||document.activeElement!==el)return;
      }else if(event.data?.sessionId!==sessionId)return;
      const key=copy?"copyDialog":event.data.type==="onedit-save-request-v1"?"save":
        event.data.type==="onedit-open-request-v1"?"open":undefined;
      if(!key||!commands.current[key])return;
      // Host dialogs are outside the child's fullscreen top layer.
      if(document.fullscreenElement===el){
        try{await document.exitFullscreen();}catch{if(document.fullscreenElement===el)return;}
        await new Promise(requestAnimationFrame);
      }
      if(active&&el===frame.current)commands.current[key]?.();
    };
    window.addEventListener("message",receive);
    return ()=>{active=false;window.removeEventListener("message",receive);};
  },[frame,origin,sessionId]);
}
