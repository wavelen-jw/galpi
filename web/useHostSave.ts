import {useLayoutEffect, type RefObject} from "react";

// A frame requests the ordinary Galpi save or open dialog. It cannot supply a filename,
// document, target version or proof of success.
export function useHostSave(frame:RefObject<HTMLIFrameElement|null>, origin:string,
  sessionId:string, save:(()=>void)|undefined, open?:()=>void) {
  useLayoutEffect(()=>{
    const el=frame.current;
    if(!el||!sessionId||(!save&&!open))return;
    const receive=(event:MessageEvent)=>{
      if(!el.contentWindow||event.source!==el.contentWindow||event.origin!==origin||
         event.data?.sessionId!==sessionId)return;
      if(event.data.type==="onedit-save-request-v1")save?.();
      if(event.data.type==="onedit-open-request-v1")open?.();
    };
    window.addEventListener("message",receive);
    return ()=>window.removeEventListener("message",receive);
  },[frame,origin,sessionId,save,open]);
}
