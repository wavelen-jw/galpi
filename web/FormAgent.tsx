import {useEffect,useRef,useState} from "react";
import type {TeamClient} from "./Teams";
import type {Invitation,Launch} from "../scripts/form_lab/member";
import "./formAgent.css";

export type FormStart={cases?:boolean;guest?:boolean;trial?:boolean;manage?:boolean;account:string;invitation?:Invitation;file?:File;refs?:File[];author?:boolean;accept?:(file:File)=>void};
const manifests=new WeakMap<File,string>();
export function manifest(file:File){return manifests.get(file);}
export function useAgentPins(client?:TeamClient){
  const [pins,set]=useState(["form-fill","collection","weekly-report"]);
  useEffect(()=>{
    if(!client)return;
    let current=0;
    function refresh(){
      if(!client)return;
      const n=++current;
      fetch(client.apiRoot+"/teams/forms/pins",{headers:client.headers,cache:"no-store"})
        .then(r=>r.ok?r.json():null).then(p=>{if(n===current&&Array.isArray(p))set(p);}).catch(()=>{});
    }
    refresh();window.addEventListener("agent-pins",refresh);
    return ()=>{current++;window.removeEventListener("agent-pins",refresh);};
  },[client?.apiRoot,client?.headers["X-Galpi-Workspace"]]);
  return pins;
}

export function FormAgent({initial,client,model,close,editor,collect}:{
  initial:FormStart;client:TeamClient;model:string;close:()=>void;
  editor:(file:File)=>Promise<void>;collect:(file:File)=>void
}){
  const [editing,setEditing]=useState(false);
  const picker=!!initial.accept&&!initial.file;
  const dialog=useRef<HTMLDialogElement>(null);
  const frame=useRef<HTMLIFrameElement>(null);
  const current=useRef<Launch|null>(null);
  useEffect(()=>{const d=dialog.current!;d.showModal();return ()=>d.close();},[]);
  function leave(){
    if(current.current?.requestLeave){current.current.requestLeave();return;}
    if(!frame.current?.contentDocument?.querySelector(".work")||confirm("저장하지 않은 작성 내용을 닫을까요?"))close();
  }
  function loaded(){
    const w=frame.current?.contentWindow;
    if(!w||w.location.pathname!=="/work/forms/index.html")return;
    const launch:Launch={...initial,picker,model,close,editing:setEditing,
      api:(path,init)=>fetch((initial.trial?"/work/guest/forms/trial":initial.guest?"/work/guest/forms":client.apiRoot+"/teams/forms")+path,{...init,credentials:"same-origin",
        headers:{...client.headers,...init?.headers},redirect:"error",cache:"no-store"}),
      collect:(data,layout)=>{
        if(current.current!==launch||!dialog.current?.open)return;
        // Recreate in the host realm so existing File checks remain effective.
        const file=new File([data],data.name);
        manifests.set(file,layout);
        (initial.accept??collect)(file);
      },
      editor:async file=>{
        if(!confirm("작성 사본을 내 문서함에 추가하고 온편집에서 열까요? 작성 초안을 이어가려면 먼저 저장하세요."))return;
        await editor(new File([file],"서식 작성본.hwpx"));
      }
    };
    current.current=launch;
    w.dispatchEvent(new CustomEvent("galpi-form-open",{detail:launch}));
  }
  return <dialog className={"form-agent"+(picker?" pick-template":"")} ref={dialog} aria-label={picker?"취합 서식 선택":"서식 채우기"} onCancel={e=>{e.preventDefault();if(!editing)leave();}}>
    <button hidden={editing} className="secondary" onClick={leave}>닫기</button>
    <iframe ref={frame} title={picker?"취합 서식 선택":"서식 채우기"} src="/work/forms/index.html" onLoad={loaded}/>
  </dialog>;
}
