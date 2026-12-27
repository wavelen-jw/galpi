import {useState, type RefObject} from "react";

export async function pluginRequest<T>(account:string, data: Record<string,unknown>|FormData): Promise<T> {
  const form=data instanceof FormData;
  const response=await fetch("/work/plugins",{
    method:"POST", credentials:"same-origin", cache:"no-store", redirect:"error",
    headers:{"X-Galpi-Workspace":account,...(form?{}:{"Content-Type":"application/json"})},
    body:form ? data : JSON.stringify(data),
  });
  const body=await response.json();
  if (!response.ok) throw new Error(body.error || "플러그인을 사용할 수 없습니다. 로그인과 공유 상태를 확인하세요.");
  return body;
}

export function PluginFrame({src,title,frame}:{src:string;title:string;frame?:RefObject<HTMLIFrameElement|null>}) {
  const [loaded,ready]=useState("");
  return <>
    {loaded!==src && <small role="status">앱을 불러오고 있습니다…</small>}
    <iframe ref={frame} className={"plugin-frame"+(loaded===src?"":" plugin-loading")} onLoad={()=>ready(src)}
      sandbox="allow-scripts" referrerPolicy="no-referrer" title={title} src={src}/>
  </>;
}
