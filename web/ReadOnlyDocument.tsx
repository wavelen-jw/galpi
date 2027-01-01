import {useEffect,useRef,useState} from "react";
import {Editor,explain,type HostAccess} from "./onedit";
import {Modal,useAction} from "./ui";

export function useReadOnlyDocument(client:HostAccess,chat:(signal:AbortSignal)=>Promise<string>,
  source:string,name:string,attempt:number,frame:React.RefObject<HTMLIFrameElement|null>){
  const [ready,show]=useState(false);
  const [error,fail]=useState("");
  useEffect(()=>{
    show(false);
    fail("");
    const started=performance.now();
    const request=new AbortController();
    const {signal}=request;
    let editor:Editor|undefined,timer:number;
    function stop(){
      window.clearTimeout(timer);
      request.abort();
      void editor?.close();
    }
    function reject(reason:string){
      if(signal.aborted)return;
      stop();
      show(false);
      fail(reason);
    }
    // Editor.connect bounds the handshake only. Also bound the work before
    // and after it. Never replay an authorization or an open automatically.
    function watch(stage:string){
      window.clearTimeout(timer);
      // One deadline for the entire preview; a slow stage cannot reset it.
      const remaining=Math.max(0,45000-(performance.now()-started));
      timer=window.setTimeout(()=>reject(stage+" 응답이 지연되고 있습니다."),remaining);
    }
    async function load(){
      watch("열람 준비");
      const key=await chat(signal);
      signal.throwIfAborted();
      watch("온편집 세션");
      const e=await Editor.start(client,key,()=>{
        if(editor?.invalid&&!editor.connected)reject(editor.invalid);
      },signal);
      editor=e;
      if(signal.aborted){void e.close();return;}
      watch("온편집 연결");
      await e.connect(frame.current!);
      signal.throwIfAborted();
      watch("문서 열기");
      await e.prepare({id:source,name,readonly:true,openDirect:true});
      signal.throwIfAborted();
      if(e.source!==source||!e.state?.readonly)throw Error("선택한 버전을 확인할 수 없습니다.");
      window.clearTimeout(timer);
      frame.current?.contentWindow?.postMessage({type:"galpi-reader-ready"},e.session.editorOrigin);
      show(true);
    }
    void load().catch(e=>reject(explain(e)));
    return stop;
  },[chat,client,source,name,attempt,frame]);
  return {ready,error,fail};
}

// A separate read-only session never takes ownership of the pending draft slot.
export function SavedReader({auth,chat,source,name,close}:{
  auth:HostAccess;chat:string;source:string;name:string;close:()=>void;
}){
  const frame=useRef<HTMLIFrameElement>(null);
  const bind=useAction(async()=>chat);
  const [attempt,retry]=useState(0);
  const [client]=useState(auth);
  const {ready,error,fail}=useReadOnlyDocument(client,bind,source,name,attempt,frame);
  return <Modal title="저장본 · 읽기 전용" close={close} variant="saved-reader" closeLabel="저장본 닫기">
    <p>임시본은 그대로 유지됩니다. 저장본을 닫으면 복원 확인 화면으로 돌아갑니다.</p>
    {error?<div role="alert">{error} <button className="secondary" onClick={()=>{fail("");retry(n=>n+1);}}>다시 열기</button></div>:
      <>
        {!ready&&<div role="status">온편집에서 저장본을 여는 중…</div>}
        <iframe key={attempt} ref={frame} title="온편집 저장본" data-ready={ready} tabIndex={ready?0:-1} aria-hidden={!ready} referrerPolicy="no-referrer"
          sandbox="allow-scripts allow-same-origin" allow="clipboard-read 'none'; clipboard-write 'none'"/>
      </>}
  </Modal>;
}
