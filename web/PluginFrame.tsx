import {useState,useRef,type RefObject} from "react";
import {ServiceGateway,type PluginTicket} from "./PluginService";


type FrameProps=PluginTicket & {account:string;title:string;frame?:RefObject<HTMLIFrameElement|null>;
  preview?:boolean;blocked?:boolean;onReady?:()=>void};
export function PluginFrame({src,title,frame,account,run,service,preview,blocked,onReady}:FrameProps) {
  const [loaded,ready]=useState("");
  const local=useRef<HTMLIFrameElement>(null);
  const target=frame??local;
  return <>
    {loaded!==src && <small role="status">앱을 불러오고 있습니다…</small>}
    {service&&<ServiceGateway key={run} account={account} run={run} service={service} frame={target}
      preview={preview} blocked={blocked}/>}
    <iframe ref={target} className={"plugin-frame"+(loaded===src?"":" plugin-loading")} onLoad={()=>{ready(src);onReady?.();}}
      sandbox="allow-scripts" referrerPolicy="no-referrer" title={title} src={src}/>
  </>;
}
