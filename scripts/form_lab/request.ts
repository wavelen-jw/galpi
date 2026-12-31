import type {LocalForms} from "./browser/client";
import {useCallback,useState} from "react";

// Document processing has no HTTP fallback. Only explicit member actions use member.api.
export function useLabRequest(local:LocalForms){
  const [waiting,setWaiting]=useState(0);
  const request=useCallback<typeof fetch>(async (url,init)=>{
    let shown=false;
    const timer=setTimeout(()=>{shown=true;setWaiting(n=>n+1);},2500);
    try{return await local.request(url,init);}
    finally{clearTimeout(timer);if(shown)setWaiting(n=>n-1);}
  },[local]);
  return {request,waiting:waiting>0};
}
