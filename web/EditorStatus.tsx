import {useState, type ReactNode} from "react";
import {Icon} from "./ui";

// Keep alerts and recovery instructions readable even in a narrow pane.
export function EditorStatus({children,urgent,alert,summary}:{
  children:ReactNode; summary?:string; urgent?:boolean; alert?:boolean;
}){
  const [expanded,setExpanded]=useState(false);
  if(alert||urgent)return <span className="editor-alert" role={alert?"alert":"status"}>{children}</span>;
  return <button type="button" className="editor-info" aria-expanded={expanded}
    title={expanded?"상태 접기":"저장 상태 자세히 보기"} onClick={()=>setExpanded(!expanded)}>
    <span role="status">
      {summary&&!expanded&&<span className="save-summary">{summary}</span>}
      <span hidden={!!summary&&!expanded}>{children}</span>
    </span><Icon name="down" size={13}/>
  </button>;
}
