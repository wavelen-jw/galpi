import {useEffect,useRef,useState} from "react";
import type {TeamClient} from "./Teams";
import type {Invitation,Launch} from "../scripts/form_lab/member";
import {Modal} from "./ui";
import "./formAgent.css";

export type FormStart={cases?:boolean;guest?:boolean;trial?:boolean;manage?:boolean;account:string;invitation?:Invitation;file?:File;refs?:File[];author?:boolean;accept?:(file:File)=>void};
const manifests=new WeakMap<File,string>();
export function manifest(file:File){return manifests.get(file);}
export function useAgentPins(client?:TeamClient){
  const [pins,set]=useState(["form-fill","collection"]);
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
  const [decision,ask]=useState<File|"close">();
  const [opening,wait]=useState(false);
  const [problem,fail]=useState("");
  async function handoff(file:File){
    if(opening)return;
    wait(true);fail("");
    try{await editor(file);}
    catch{fail("온편집에 연결하지 못했습니다. 입력은 유지됩니다. 문서함과 로그인 상태를 확인한 뒤 다시 시도하세요.");}
    finally{wait(false);}
  }
  const picker=!!initial.accept&&!initial.file;
  const dialog=useRef<HTMLDialogElement>(null);
  const frame=useRef<HTMLIFrameElement>(null);
  const current=useRef<Launch|null>(null);
  useEffect(()=>{const d=dialog.current!;d.showModal();return ()=>d.close();},[]);
  function leave(){
    if(opening||decision)return;
    if(frame.current?.contentDocument?.querySelector("dialog[open]"))return;
    if(current.current?.requestLeave){current.current.requestLeave();return;}
    if(frame.current?.contentDocument?.querySelector(".work")){fail("");ask("close");}else close();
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
        if(current.current!==launch||!dialog.current?.open)return;
        fail("");ask(new File([file],"서식 작성본.hwpx"));
      }
    };
    current.current=launch;
    w.dispatchEvent(new CustomEvent("galpi-form-open",{detail:launch}));
  }
  return <><dialog className={"form-agent"+(picker?" pick-template":"")} ref={dialog} aria-label={picker?"취합 서식 선택":"서식 채우기"} onCancel={e=>{e.preventDefault();if(!editing)leave();}}>
    <button hidden={editing} className="secondary" onClick={leave}>닫기</button>
    <iframe ref={frame} title={picker?"취합 서식 선택":"서식 채우기"} src="/work/forms/index.html" onLoad={loaded}/>
  </dialog>
  {decision&&<Modal variant="organize form-decision" close={()=>{if(!opening)ask(undefined);}}
    title={decision==="close"?"작성 화면을 닫을까요?":"온편집에서 다듬을까요?"}>
    <div className="panel-body">
      <p>{decision==="close"?"저장하지 않은 입력과 위치 변경 사항은 사라집니다.":"작성 사본을 내 문서함에 추가하고 온편집에서 엽니다. 입력 화면으로 다시 돌아오려면 초안을 먼저 저장하세요."}</p>
      {opening&&<p role="status">작성 사본을 온편집에서 여는 중입니다…</p>}
      {problem&&<p role="alert">{problem}</p>}
      <div className="organize-actions">
        <button type="button" data-initial-focus disabled={opening} onClick={()=>ask(undefined)}>취소</button>
        <button type="button" className="primary" disabled={opening} onClick={()=>decision==="close"?close():void handoff(decision)}>
          {decision==="close"?"저장하지 않고 닫기":"온편집에서 열기"}
        </button>
      </div>
    </div>
  </Modal>}</>;
}
