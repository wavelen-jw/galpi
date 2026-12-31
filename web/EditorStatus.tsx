import {useEffect, useRef, useState, type ReactNode} from "react";
import {Icon} from "./ui";

// Keep alerts inline. Ordinary details float below the trigger without reflowing the toolbar.
export function EditorStatus({children,urgent,alert,summary,details,filename}:{
  children:ReactNode; filename?:string; summary?:string; details?:string; urgent?:boolean; alert?:boolean;
}){
  const [expanded,setExpanded]=useState(false);
  const button=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    if(!expanded)return;
    const close=()=>setExpanded(false);
    if(urgent||alert){close();return;}
    const outside=(event:Event)=>{if(!button.current?.contains(event.target as Node))close();};
    document.addEventListener("pointerdown",outside);
    window.addEventListener("resize",close);
    return ()=>{
      document.removeEventListener("pointerdown",outside);
      window.removeEventListener("resize",close);
    };
  },[expanded,urgent,alert]);
  if(alert||urgent)return <span className="editor-alert" role={alert?"alert":"status"}>{children}</span>;
  return <button ref={button} type="button" className="editor-info" aria-expanded={expanded}
    onBlur={()=>setExpanded(false)} onKeyDown={e=>{if(expanded&&e.key==="Escape"){e.stopPropagation();setExpanded(false);}}}
    title={expanded?"상태 접기":details||"저장 상태 자세히 보기"} onClick={()=>setExpanded(!expanded)}>
    <span role="status" className={filename?"editor-document-label":undefined}>
      {filename&&<strong title={filename}>{filename}</strong>}
      {summary?<span className="save-summary">{summary}</span>:<span className="status-brief">{expanded?"상태 접기":children}</span>}
      {(summary||expanded)&&<span className="save-detail" hidden={!expanded}>{children}</span>}
    </span><Icon name="down" size={13}/>
  </button>;
}
