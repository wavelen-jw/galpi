import {useLayoutEffect, type RefObject} from "react";

// A frame requests the ordinary Galpi save action. It cannot supply a filename,
// document, target version or proof of success.
export function useHostSave(frame:RefObject<HTMLIFrameElement|null>, origin:string,
  sessionId:string, save:(()=>void)|undefined) {
  useLayoutEffect(()=>{
    const el=frame.current;
    if(!el||!sessionId||!save)return;
    const receive=(event:MessageEvent)=>{
      if(!el.contentWindow||event.source!==el.contentWindow||event.origin!==origin||
         event.data?.type!=="onedit-save-request-v1"||event.data.sessionId!==sessionId)return;
      save();
    };
    window.addEventListener("message",receive);
    return ()=>window.removeEventListener("message",receive);
  },[frame,origin,sessionId,save]);
}
